"""The watchdog timer.

It runs from its own 128 kHz oscillator, independent of the system
clock, and times out after 2048 << WDP oscillator cycles: from 16 ms
(WDP = 0) to 8 s (WDP = 9).  ``wdr`` starts the count again.

Modes, from WDE and WDIE in WDTCSR:

- neither: stopped;
- WDIE: interrupt on time-out (vector WDT);
- WDE: reset the chip on time-out;
- both: interrupt on the first time-out, which clears WDIE, then reset
  on the next.

Clearing WDE or changing WDP needs the timed sequence: write WDCE and
WDE together, then within 4 cycles write the new value with WDCE clear.
WDE cannot be cleared while WDRF in MCUSR is set, so after a watchdog
reset the watchdog keeps running with the shortest time-out until the
program clears WDRF and turns it off.
"""

from __future__ import annotations

from ..registers import REGISTERS
from .base import IrqSource, Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
WDTCSR, MCUSR = R["WDTCSR"], R["MCUSR"]
WDIF, WDIE, WDP3, WDCE, WDE = 0x80, 0x40, 0x20, 0x10, 0x08
WDRF = 0x08
OSC_HZ = 128_000
WDT_VECTOR = 6


class Watchdog(Peripheral):
    sources = (IrqSource(WDT_VECTOR, WDTCSR, WDIF, WDTCSR, WDIE),)

    def attach(self, cpu) -> None:
        super().attach(cpu)
        self.hook(WDTCSR, write=self._write)
        self.hook(MCUSR, write=self._write_mcusr)

    def reset(self) -> None:
        self.ce_until = -1
        self.timeouts = 0
        if self.data[MCUSR] & WDRF:          # after a watchdog reset
            self.data[WDTCSR] = WDE
        self._restart()

    # ------------------------------------------------------------ settings
    def prescale(self) -> int:
        v = self.data[WDTCSR]
        return min(9, (v & 7) | (8 if v & WDP3 else 0))

    def period_seconds(self) -> float:
        return (2048 << self.prescale()) / OSC_HZ

    def running(self) -> bool:
        return bool(self.data[WDTCSR] & (WDE | WDIE))

    def mode(self) -> str:
        v = self.data[WDTCSR]
        if v & WDE and v & WDIE:
            return "interrupt, then reset"
        if v & WDE:
            return "reset"
        if v & WDIE:
            return "interrupt"
        return "stopped"

    def _restart(self) -> None:
        cpu = self.cpu
        if self.running():
            self.timeout_at = cpu.cycles + max(1, round(self.period_seconds() * cpu.clock_hz))
        else:
            self.timeout_at = None
        cpu.reschedule()

    def watchdog_reset(self) -> None:          # the wdr instruction
        self._restart()

    # ------------------------------------------------------------- registers
    def _write(self, value: int, mask: int) -> None:
        cpu = self.cpu
        old = self.data[WDTCSR]
        new = (old & ~mask) | (value & mask)
        flags = old & WDIF & ~(new & WDIF)        # writing 1 to WDIF clears it
        if new & WDCE and new & WDE:              # start of the timed sequence
            self.ce_until = cpu.cycles + 4
            result = (old & ~WDIF) | WDCE | WDE | (new & WDIE)
        elif cpu.cycles <= self.ce_until:         # within it: anything goes
            result = new & ~WDCE & ~WDIF
            self.ce_until = -1
        else:                                     # outside it: WDE only goes up,
            keep = old & (WDE | WDP3 | 7)         # WDP is unchanged
            result = keep | (new & WDE) | (new & WDIE)
        if self.data[MCUSR] & WDRF:
            result |= WDE
        self.data[WDTCSR] = (result & ~WDIF & 0xFF) | flags
        if (old ^ self.data[WDTCSR]) & (WDE | WDIE | WDP3 | 7):
            self._restart()
        cpu.update_irq()

    def _write_mcusr(self, value: int, mask: int) -> None:
        # Status flags: the program can only clear them.
        self.data[MCUSR] &= (value | ~mask) & 0xFF

    # ---------------------------------------------------------------- events
    def next_event(self):
        return self.timeout_at

    def sync(self) -> None:
        cpu = self.cpu
        while self.timeout_at is not None and cpu.cycles >= self.timeout_at:
            self.timeouts += 1
            v = self.data[WDTCSR]
            if v & WDIE:
                if not v & WDIF:
                    self.data[WDTCSR] |= WDIF
                    cpu.update_irq()
                self.timeout_at += max(1, round(self.period_seconds() * cpu.clock_hz))
            elif v & WDE:
                cpu.request_reset(WDRF, "watchdog")
                self.timeout_at = None
            else:
                self.timeout_at = None

    def can_reset(self) -> bool:
        return bool(self.data[WDTCSR] & WDE)

    def can_raise(self, source) -> bool:
        return self.timeout_at is not None

    def ack_irq(self, vector: int) -> None:
        v = self.data[WDTCSR] & ~WDIF
        if v & WDE:
            v &= ~WDIE            # interrupt-then-reset mode: next time, reset
        self.data[WDTCSR] = v & 0xFF
