"""Timer/Counter 0 and 2 (8-bit) and Timer/Counter 1 (16-bit).

The timers are computed lazily from the CPU's cycle count rather than
ticked: ``sync()`` works out how many timer clocks have passed since it
last ran and which flags those clocks set, in a few arithmetic steps
however long the gap.  ``next_event()`` says when an enabled interrupt
or an output-compare pin change is next due, so the CPU only calls in
at those moments.

Modelled:

* the prescaler (shared by Timers 0 and 1, separate for Timer 2), with
  GTCCR's PSRSYNC/PSRASY resets;
* every waveform mode: normal, CTC, fast PWM and phase-correct PWM,
  with TOP at the maximum, OCRnA or (Timer 1) ICR1 and the 8/9/10-bit
  fixed tops; phase-and-frequency-correct counts like phase-correct;
* overflow and compare-match flags and their interrupts;
* output-compare pins (OC0A on PD6 and so on) in normal and CTC modes:
  toggle, clear or set on a match, reported as pin changes; in PWM
  modes the pin is driven high or low at the level it would have, and
  ``pwm_report()`` gives the duty cycle;
* Timer 1's 16-bit registers through the shared TEMP byte.

Not modelled: external clock inputs (CS = 6 or 7 on Timers 0 and 1
stop the timer), input capture events, Timer 2's asynchronous 32 kHz
crystal mode, and the double-buffering of OCRnx in PWM modes (writes
take effect at once).
"""

from __future__ import annotations

from typing import Optional

from ..registers import REGISTERS
from .base import IrqSource, Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
GTCCR = R["GTCCR"]
PSRSYNC, PSRASY, TSM = 0x01, 0x02, 0x80

PRESCALE_01 = {0: 0, 1: 1, 2: 8, 3: 64, 4: 256, 5: 1024, 6: 0, 7: 0}
PRESCALE_2 = {0: 0, 1: 1, 2: 8, 3: 32, 4: 64, 5: 128, 6: 256, 7: 1024}

NORMAL, CTC, FAST, PHASE = "normal", "CTC", "fast PWM", "phase-correct PWM"


class Timer(Peripheral):
    """One timer/counter.  Subclasses fill in the register layout."""

    name = "Timer"
    bits = 8
    prescale_table = PRESCALE_01
    psr_bit = PSRSYNC
    oc_pins: dict[str, tuple[str, int]] = {}

    def __init__(self, n: int):
        self.n = n
        a = lambda s: R[s.format(n=n)]  # noqa: E731
        self.tccra, self.tccrb = a("TCCR{n}A"), a("TCCR{n}B")
        self.timsk, self.tifr = a("TIMSK{n}"), a("TIFR{n}")
        self.max = (1 << self.bits) - 1
        self.gpio = None

    # ------------------------------------------------------------- set-up
    def attach(self, cpu) -> None:
        super().attach(cpu)
        self.hook(self.tccra, write=lambda v, m: self._write_ctrl(self.tccra, v, m))
        self.hook(self.tccrb, write=lambda v, m: self._write_ctrl(self.tccrb, v, m))
        self.hook(self.timsk, write=self._write_timsk)
        self.hook(self.tifr, read=self._read_tifr, write=self._write_tifr,
                  peek=self._read_tifr)
        self.attach_counter()

    def reset(self) -> None:
        self.value = 0              # counter value (up-counting modes)
        self.pos = 0                # position in the up-down cycle (phase-correct)
        self.ocr = {"A": 0, "B": 0}
        self.icr = 0
        self.last = self.cpu.cycles if hasattr(self, "cpu") else 0
        self.psr_base = 0
        self.oc_level = {"A": 0, "B": 0}

    def set_gpio(self, gpio) -> None:
        self.gpio = gpio

    # ------------------------------------------------------------- config
    def wgm(self) -> int:
        d = self.data
        low = d[self.tccra] & 3
        high = (d[self.tccrb] >> 3) & (3 if self.bits == 16 else 1)
        return low | high << 2

    def mode(self) -> tuple[str, int]:
        """(kind, TOP) for the current waveform mode."""
        w = self.wgm()
        if self.bits == 8:
            return {0: (NORMAL, 0xFF), 1: (PHASE, 0xFF), 2: (CTC, self.ocr["A"]),
                    3: (FAST, 0xFF), 5: (PHASE, self.ocr["A"]),
                    7: (FAST, self.ocr["A"])}.get(w, (NORMAL, 0xFF))
        table = {0: (NORMAL, 0xFFFF), 1: (PHASE, 0xFF), 2: (PHASE, 0x1FF),
                 3: (PHASE, 0x3FF), 4: (CTC, self.ocr["A"]), 5: (FAST, 0xFF),
                 6: (FAST, 0x1FF), 7: (FAST, 0x3FF), 8: (PHASE, self.icr),
                 9: (PHASE, self.ocr["A"]), 10: (PHASE, self.icr),
                 11: (PHASE, self.ocr["A"]), 12: (CTC, self.icr),
                 14: (FAST, self.icr), 15: (FAST, self.ocr["A"])}
        return table.get(w, (NORMAL, 0xFFFF))

    def prescale(self) -> int:
        if self.data[GTCCR] & TSM and self.data[GTCCR] & self.psr_bit:
            return 0                # held in reset for synchronisation
        return self.prescale_table[self.data[self.tccrb] & 7]

    def com(self, ch: str) -> int:
        shift = 6 if ch == "A" else 4
        return (self.data[self.tccra] >> shift) & 3

    # -------------------------------------------------------------- ticks
    def _ticks_between(self, a: int, b: int, n: int) -> int:
        """Timer clocks in the cycle interval (a, b]."""
        base = self.psr_base
        return (b - base) // n - (a - base) // n

    def _tick_cycle(self, k: int, n: int) -> int:
        """The cycle of the k-th timer clock after ``self.last`` (k >= 1)."""
        base = self.psr_base
        first = (self.last - base) // n + 1
        return base + (first + k - 1) * n

    # The counting sequence.  For up-counting modes the state is
    # ``value``; one clock processes the current value and moves on.  A
    # match on value v is flagged by the clock that leaves v, so in CTC
    # mode with OCR = 9 the period is 10 clocks, as in the data sheet.
    def _up_targets(self, kind: str, top: int) -> dict[str, int]:
        t = {"A": self.ocr["A"], "B": self.ocr["B"]}
        t["OV"] = self.max if kind in (NORMAL, CTC) else top
        return t

    def _steps_up(self, v: int, target: int, top: int) -> Optional[int]:
        """Clocks before the counter processes ``target``, starting at v."""
        end = top if v <= top else self.max      # above TOP it runs to MAX first
        if v <= target <= end:
            return target - v
        if target <= top:
            return (end - v + 1) + target
        return None

    def _advance_up(self, n: int, kind: str, top: int) -> set[str]:
        hit: set[str] = set()
        targets = self._up_targets(kind, top)
        v = self.value
        while n > 0:
            end = top if v <= top else self.max
            span = end - v + 1                    # clocks until it wraps to 0
            take = min(n, span)
            for name, t in targets.items():
                if v <= t <= v + take - 1:
                    hit.add(name)
            n -= take
            v = 0 if take == span else v + take
            if v == 0 and n >= top + 1:
                hit.update(name for name, t in targets.items() if t <= top)
                n %= top + 1
        self.value = v
        return hit

    # Phase-correct: position p runs 0 .. 2*TOP-1; the counter value is p
    # on the way up and 2*TOP - p on the way down.  TOV is set at BOTTOM.
    def _down_targets(self, top: int) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {"OV": [2 * top - 1]}
        for ch in "AB":
            o = self.ocr[ch]
            if 0 < o < top:
                out[ch] = [o, 2 * top - o]
            elif o == 0:
                out[ch] = [0]
            elif o >= top:
                out[ch] = [top] if o == top else []
        return out

    def _advance_phase(self, n: int, top: int) -> set[str]:
        hit: set[str] = set()
        if top == 0:
            return hit
        period = 2 * top
        p = self.pos % period
        for name, positions in self._down_targets(top).items():
            if any((q - p) % period < n for q in positions):
                hit.add(name)
        self.pos = (p + n) % period
        self.value = self.pos if self.pos <= top else period - self.pos
        return hit

    # --------------------------------------------------------------- sync
    def sync(self) -> None:
        now = self.cpu.cycles
        n = self.prescale()
        if n and now > self.last:
            ticks = self._ticks_between(self.last, now, n)
            if ticks:
                kind, top = self.mode()
                if kind == PHASE:
                    hit = self._advance_phase(ticks, top)
                else:
                    hit = self._advance_up(ticks, kind, top)
                if hit:
                    self._raise(hit, kind)
        self.last = now

    def _raise(self, hit: set[str], kind: str) -> None:
        flags = 0
        if "OV" in hit:
            flags |= 1
        if "A" in hit:
            flags |= 2
        if "B" in hit:
            flags |= 4
        before = self.data[self.tifr]
        self.data[self.tifr] |= flags
        if kind in (NORMAL, CTC):
            for ch in "AB":
                if ch in hit:
                    self._compare_output(ch)
        else:
            self._pwm_pins(kind)
        if self.data[self.tifr] != before:
            self.cpu.update_irq()

    def _compare_output(self, ch: str) -> None:
        c = self.com(ch)
        if not c or ch not in self.oc_pins:
            return
        level = self.oc_level[ch]
        level = level ^ 1 if c == 1 else (0 if c == 2 else 1)
        self._set_oc(ch, level)

    def _set_oc(self, ch: str, level: int) -> None:
        self.oc_level[ch] = level
        if self.gpio:
            port, bit = self.oc_pins[ch]
            self.gpio.set_override(port, bit, level if self.com(ch) else None)

    def _pwm_pins(self, kind: str) -> None:
        """In PWM modes, drive each enabled OC pin at its current level."""
        for ch in "AB":
            if self.com(ch) >= 2 and ch in self.oc_pins:
                duty = self.duty(ch)
                self._set_oc(ch, 1 if duty is not None and duty >= 0.5 else 0)

    # ------------------------------------------------------------- events
    def next_event(self):
        n = self.prescale()
        if not n:
            return None
        mask = self.data[self.timsk]
        names = []
        if mask & 1 and not self.data[self.tifr] & 1:
            names.append("OV")
        if mask & 2 and not self.data[self.tifr] & 2:
            names.append("A")
        if mask & 4 and not self.data[self.tifr] & 4:
            names.append("B")
        kind, top = self.mode()
        if kind in (NORMAL, CTC):
            names += [ch for ch in "AB" if self.com(ch) and ch in self.oc_pins
                      and self._pin_is_output(ch) and ch not in names]
        if not names:
            return None
        best = None
        for name in names:
            k = self._clocks_until(name, kind, top)
            if k is not None and (best is None or k < best):
                best = k
        return None if best is None else self._tick_cycle(best, n)

    def _pin_is_output(self, ch: str) -> bool:
        if not self.gpio:
            return False
        port, bit = self.oc_pins[ch]
        return self.gpio.is_output(port, bit)

    def _clocks_until(self, name: str, kind: str, top: int) -> Optional[int]:
        """Clocks (>= 1) until the clock that sets ``name``'s flag."""
        if kind == PHASE:
            if top == 0:
                return None
            period = 2 * top
            positions = self._down_targets(top).get(name, [])
            if not positions:
                return None
            return min((q - self.pos) % period for q in positions) + 1
        target = self._up_targets(kind, top)[name]
        steps = self._steps_up(self.value, target, top)
        return None if steps is None else steps + 1

    # -------------------------------------------------------- registers
    def _write_ctrl(self, addr: int, value: int, mask: int) -> None:
        self.sync()
        # FOCnA/FOCnB (bits 7 and 6 of TCCRnB) are strobes that read as 0
        strobe = 0xC0 if addr == self.tccrb and self.bits == 8 else 0
        self.store(addr, value & ~strobe, mask)
        self._after_config()

    def _after_config(self) -> None:
        kind, top = self.mode()
        for ch in "AB":
            if not self.com(ch) and self.gpio and ch in self.oc_pins:
                port, bit = self.oc_pins[ch]
                self.gpio.set_override(port, bit, None)
        if kind != PHASE:
            self.pos = self.value
        self.cpu.reschedule()

    def _write_timsk(self, value: int, mask: int) -> None:
        self.sync()
        self.store(self.timsk, value, mask)
        self.cpu.update_irq()
        self.cpu.reschedule()

    def _read_tifr(self) -> int:
        self.sync()
        return self.data[self.tifr]

    def _write_tifr(self, value: int, mask: int) -> None:
        self.sync()
        self.clear_flags(self.tifr, value, mask)
        self.cpu.reschedule()

    def counter(self) -> int:
        self.sync()
        return self.value

    def set_counter(self, v: int) -> None:
        self.sync()
        self.value = v & self.max
        self.pos = self.value
        self.cpu.reschedule()

    def set_ocr(self, ch: str, v: int) -> None:
        self.sync()
        self.ocr[ch] = v & self.max
        self.cpu.reschedule()

    def prescaler_reset(self) -> None:
        self.sync()
        self.psr_base = self.cpu.cycles
        self.last = self.cpu.cycles
        self.cpu.reschedule()

    # -------------------------------------------------------- reporting
    def duty(self, ch: str) -> Optional[float]:
        """Fraction of the time the OC pin is high in a PWM mode."""
        kind, top = self.mode()
        c = self.com(ch)
        if kind not in (FAST, PHASE) or c < 2 or top == 0:
            return None
        o = min(self.ocr[ch], top)
        if kind == FAST:
            high = (o + 1) / (top + 1) if o < top else 1.0
        else:
            high = o / top
        return high if c == 2 else 1.0 - high

    def frequency(self) -> Optional[float]:
        n = self.prescale()
        if not n:
            return None
        kind, top = self.mode()
        clk = self.cpu.clock_hz / n
        if kind == PHASE:
            return clk / (2 * top) if top else None
        if kind == CTC:
            return clk / (top + 1)
        return clk / (top + 1)

    def pwm_report(self) -> list[tuple[str, tuple[str, int], float, float]]:
        out = []
        for ch in "AB":
            d = self.duty(ch)
            if d is not None and ch in self.oc_pins and self._pin_is_output(ch):
                out.append((f"OC{self.n}{ch}", self.oc_pins[ch], d, self.frequency()))
        return out

    def can_raise(self, source) -> bool:
        return bool(self.prescale())

    def busy(self) -> bool:
        return False


class Timer8(Timer):
    bits = 8

    def __init__(self, n: int):
        super().__init__(n)
        a = lambda s: R[s.format(n=n)]  # noqa: E731
        self.tcnt, self.ocra, self.ocrb = a("TCNT{n}"), a("OCR{n}A"), a("OCR{n}B")
        self.sources = (
            IrqSource(self.vector_base, self.tifr, 2, self.timsk, 2),      # COMPA
            IrqSource(self.vector_base + 1, self.tifr, 4, self.timsk, 4),  # COMPB
            IrqSource(self.vector_base + 2, self.tifr, 1, self.timsk, 1),  # OVF
        )

    def attach_counter(self) -> None:
        self.hook(self.tcnt, read=self.counter, write=lambda v, m: self.set_counter(
            (self.counter() & ~m) | (v & m)), peek=self.counter)
        for ch, addr in (("A", self.ocra), ("B", self.ocrb)):
            self.hook(addr, read=lambda c=ch: self.ocr[c],
                      write=lambda v, m, c=ch: self.set_ocr(c, (self.ocr[c] & ~m) | (v & m)),
                      peek=lambda c=ch: self.ocr[c])


class Timer0(Timer8):
    name = "Timer 0"
    vector_base = 14
    oc_pins = {"A": ("D", 6), "B": ("D", 5)}

    def __init__(self):
        super().__init__(0)


class Timer2(Timer8):
    name = "Timer 2"
    vector_base = 7
    prescale_table = PRESCALE_2
    psr_bit = PSRASY
    oc_pins = {"A": ("B", 3), "B": ("D", 3)}

    def __init__(self):
        super().__init__(2)


class Timer1(Timer):
    name = "Timer 1"
    bits = 16
    oc_pins = {"A": ("B", 1), "B": ("B", 2)}

    def __init__(self):
        super().__init__(1)
        self.sources = (
            IrqSource(10, self.tifr, 0x20, self.timsk, 0x20),   # CAPT
            IrqSource(11, self.tifr, 0x02, self.timsk, 0x02),   # COMPA
            IrqSource(12, self.tifr, 0x04, self.timsk, 0x04),   # COMPB
            IrqSource(13, self.tifr, 0x01, self.timsk, 0x01),   # OVF
        )
        self.temp = 0

    def reset(self) -> None:
        super().reset()
        self.temp = 0

    def attach_counter(self) -> None:
        regs = {"TCNT1": (self.counter, self.set_counter),
                "OCR1A": (lambda: self.ocr["A"], lambda v: self.set_ocr("A", v)),
                "OCR1B": (lambda: self.ocr["B"], lambda v: self.set_ocr("B", v)),
                "ICR1": (lambda: self.icr, self._set_icr)}
        for name, (get, put) in regs.items():
            low, high = R[name + "L"], R[name + "H"]
            uses_temp_on_read = name in ("TCNT1", "ICR1")

            def read_low(get=get, temp=uses_temp_on_read):
                v = get()
                if temp:
                    self.temp = v >> 8
                return v & 0xFF

            def read_high(get=get, temp=uses_temp_on_read):
                return self.temp if temp else get() >> 8

            def write_low(v, m, put=put):
                put((self.temp << 8) | v)

            def write_high(v, m):
                self.temp = v

            self.hook(low, read=read_low, write=write_low, peek=lambda g=get: g() & 0xFF)
            self.hook(high, read=read_high, write=write_high, peek=lambda g=get: g() >> 8)

    def _set_icr(self, v: int) -> None:
        self.sync()
        self.icr = v & 0xFFFF
        self.cpu.reschedule()


class Timers(Peripheral):
    """All three timers plus GTCCR, which they share."""

    def __init__(self):
        self.t0, self.t1, self.t2 = Timer0(), Timer1(), Timer2()
        self.all = (self.t0, self.t1, self.t2)

    def attach(self, cpu) -> None:
        super().attach(cpu)
        for t in self.all:
            t.attach(cpu)
        self.hook(GTCCR, write=self._write_gtccr)

    def set_gpio(self, gpio) -> None:
        for t in self.all:
            t.set_gpio(gpio)

    def reset(self) -> None:
        for t in self.all:
            t.reset()

    def _write_gtccr(self, value: int, mask: int) -> None:
        for t in self.all:
            t.sync()
        v = self.store(GTCCR, value, mask)
        if v & PSRSYNC:
            self.t0.prescaler_reset()
            self.t1.prescaler_reset()
        if v & PSRASY:
            self.t2.prescaler_reset()
        if not v & TSM:                     # the reset bits clear themselves
            self.data[GTCCR] = v & ~(PSRSYNC | PSRASY) & 0xFF
        for t in self.all:
            t.last = self.cpu.cycles
        self.cpu.reschedule()

    # The CPU sees one device; pass everything through to the three timers.
    def sync(self) -> None:
        for t in self.all:
            t.sync()

    def next_event(self):
        times = [t.next_event() for t in self.all]
        times = [x for x in times if x is not None]
        return min(times) if times else None

    def pending_irq(self):
        best = None
        for t in self.all:
            v = t.pending_irq()
            if v is not None and (best is None or v < best):
                best = v
        return best

    def ack_irq(self, vector: int) -> None:
        for t in self.all:
            t.ack_irq(vector)

    def could_interrupt(self) -> bool:
        return any(t.could_interrupt() for t in self.all)
