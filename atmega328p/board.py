"""A whole chip: the CPU with its peripherals attached."""

from __future__ import annotations

from .cpu import ATmega328P
from .peripherals import ADC, EEPROM, GPIO, USART, Timers, Watchdog
from .registers import CLOCK_HZ, VECTORS


class Board:
    """An ATmega328P with its peripherals, as on an Arduino Uno."""

    def __init__(self, clock_hz: int = CLOCK_HZ):
        self.cpu = ATmega328P(clock_hz)
        self.gpio = GPIO()
        self.usart = USART()
        self.eeprom = EEPROM()
        self.timers = Timers()
        self.timers.set_gpio(self.gpio)
        self.watchdog = Watchdog()
        self.adc = ADC()
        for dev in (self.gpio, self.usart, self.eeprom, self.timers,
                    self.watchdog, self.adc):
            self.cpu.attach(dev)

    def load_hex(self, text: str) -> None:
        from . import intelhex
        for addr, b in intelhex.parse(text).items():
            self.cpu.load(bytes([b]), addr)

    # ----------------------------------------------------------- reporting
    def interrupts(self) -> list[tuple[int, str, bool, bool]]:
        """(vector, name, enabled, flag set) for every interrupt source."""
        d = self.cpu.data
        out = []
        devices = [self.gpio, self.usart, *self.timers.all, self.watchdog, self.adc]
        for dev in devices:
            for src in dev.sources:
                out.append((src.vector, VECTORS[src.vector][0],
                            bool(d[src.enable_addr] & src.enable_mask),
                            bool(d[src.flag_addr] & src.flag_mask)))
        eecr = d[0x3F]
        out.append((22, "EE_READY", bool(eecr & 0x08), not eecr & 0x02))
        return sorted(out)

    def timer_lines(self, accessible: bool) -> list[str]:
        lines = []
        for t in self.timers.all:
            n = t.prescale()
            kind, top = t.mode()
            if not n:
                continue
            count = t.counter()
            freq = t.frequency()
            if accessible:
                lines.append(
                    f"{t.name} is running in {kind} mode at clock divided by {n}. "
                    f"Count {count}, top {top}, compare A {t.ocr['A']}, "
                    f"compare B {t.ocr['B']}. Its cycle repeats {freq:g} times a second.")
            else:
                lines.append(f"{t.name}: {kind}, clk/{n}, TCNT={count} TOP={top} "
                             f"OCRA={t.ocr['A']} OCRB={t.ocr['B']}, {freq:g} Hz")
        return lines or (["No timers are running."] if accessible else ["(no timers running)"])

    def pwm_lines(self, accessible: bool) -> list[str]:
        lines = []
        for t in self.timers.all:
            for name, (port, bit), duty, freq in t.pwm_report():
                if accessible:
                    lines.append(f"Pin P{port}{bit} carries PWM from {name}: high "
                                 f"{duty * 100:.1f} percent of the time at {freq:g} hertz.")
                else:
                    lines.append(f"pwm: P{port}{bit} ({name}) {duty * 100:.1f}% at {freq:g} Hz")
        return lines

    def watchdog_lines(self, accessible: bool) -> list[str]:
        w = self.watchdog
        if not w.running():
            return ["The watchdog is stopped."] if accessible else ["watchdog: stopped"]
        ms = w.period_seconds() * 1000
        if accessible:
            return [f"The watchdog is in {w.mode()} mode, timing out every {ms:g} "
                    "milliseconds unless the program runs wdr."]
        return [f"watchdog: {w.mode()}, {ms:g} ms"]

    def adc_lines(self, accessible: bool) -> list[str]:
        a = self.adc
        d = self.cpu.data
        on = bool(d[0x7A] & 0x80)
        ch = d[0x7C] & 0x0F
        name = {8: "the temperature sensor", 14: "the 1.1 volt bandgap",
                15: "ground"}.get(ch, f"channel {ch}")
        inputs = [f"A{i} {v:g} V" for i, v in enumerate(a.volts) if v]
        if accessible:
            lines = [f"The ADC is {'on' if on else 'off'}, reading {name} against "
                     f"{a.reference():g} volts. It has made {a.conversions} conversions."]
            lines.append("Inputs: " + ", ".join(inputs) + "." if inputs
                         else "All ADC inputs are at 0 volts.")
            return lines
        return [f"adc: {'on' if on else 'off'}, mux {ch}, ref {a.reference():g} V, "
                f"{a.conversions} conversions; inputs: {' '.join(inputs) or 'all 0 V'}"]
