"""The 10-bit analog-to-digital converter.

Input voltages are set from outside with ``set_voltage(channel, volts)``
(the ``--adc`` option, or the debugger's ``adc`` command).  Channels 0 to
7 are the ADC pins (0 to 5 are A0 to A5 on the Uno), 8 is the
temperature sensor, 14 the 1.1 V bandgap and 15 ground.

A conversion takes 13 ADC clocks, or 25 for the first one after ADEN is
set; the ADC clock is the system clock divided by 2 to 128 (ADPS).  The
result is min(1023, volts * 1024 / reference), where the reference is
AREF (``aref`` volts, 5 V unless set), AVCC (5 V) or the internal
1.1 V, chosen by REFS1:0 in ADMUX.

Auto trigger (ADATE) supports free running mode only (ADTS = 0).
Reading ADCL locks the result registers until ADCH is read, as on the
chip, so a result cannot change between the two reads.
"""

from __future__ import annotations

from ..registers import REGISTERS
from .base import IrqSource, Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
ADMUX, ADCSRA, ADCSRB = R["ADMUX"], R["ADCSRA"], R["ADCSRB"]
ADCL, ADCH = R["ADCL"], R["ADCH"]
ADEN, ADSC, ADATE, ADIF, ADIE = 0x80, 0x40, 0x20, 0x10, 0x08
ADLAR = 0x20
ADC_VECTOR = 21
AVCC = 5.0
BANDGAP = 1.1
TEMPERATURE_VOLTS = 0.314           # about 25 degrees C, from the data sheet


class ADC(Peripheral):
    sources = (IrqSource(ADC_VECTOR, ADCSRA, ADIF, ADCSRA, ADIE),)

    def __init__(self):
        self.volts = [0.0] * 8
        self.aref = AVCC

    def attach(self, cpu) -> None:
        super().attach(cpu)
        self.hook(ADCSRA, read=self._read_csr, write=self._write_csr,
                  peek=lambda: self.data[ADCSRA])
        self.hook(ADCL, read=self._read_low)
        self.hook(ADCH, read=self._read_high)
        self.hook(ADMUX, write=self._write_mux)

    def reset(self) -> None:
        self.done_at = None
        self.first = True
        self.locked = False
        self.pending_result = None
        self.conversions = 0
        self._last = 0

    def set_voltage(self, channel: int, volts: float) -> None:
        if not 0 <= channel < 8:
            raise ValueError("ADC channel must be 0 to 7")
        self.volts[channel] = max(0.0, float(volts))

    # ------------------------------------------------------------ settings
    def prescale(self) -> int:
        return max(2, 1 << (self.data[ADCSRA] & 7))

    def reference(self) -> float:
        refs = self.data[ADMUX] >> 6
        return {0: self.aref, 1: AVCC, 3: BANDGAP}.get(refs, AVCC)

    def input_volts(self) -> float:
        ch = self.data[ADMUX] & 0x0F
        if ch < 8:
            return self.volts[ch]
        return {8: TEMPERATURE_VOLTS, 14: BANDGAP}.get(ch, 0.0)

    def sample(self) -> int:
        ref = self.reference()
        return min(1023, int(self.input_volts() * 1024 / ref)) if ref > 0 else 0

    # ------------------------------------------------------------- registers
    def _start(self) -> None:
        clocks = 25 if self.first else 13
        self.first = False
        self.done_at = self.cpu.cycles + clocks * self.prescale()
        self.data[ADCSRA] |= ADSC
        self.cpu.reschedule()

    def _write_csr(self, value: int, mask: int) -> None:
        self.sync()
        old = self.data[ADCSRA]
        new = (old & ~mask) | (value & mask)
        flag = old & ADIF & ~(value & mask & ADIF)    # write 1 to clear ADIF
        busy = old & ADSC
        v = (new & ~(ADIF | ADSC)) | flag | busy
        if not v & ADEN:                               # turning off aborts
            v &= ~ADSC
            self.done_at = None
            self.first = True
        self.data[ADCSRA] = v & 0xFF
        if v & ADEN and new & ADSC and not busy:
            self._start()
        self.cpu.update_irq()

    def _read_csr(self) -> int:
        self.sync()
        return self.data[ADCSRA]

    def _write_mux(self, value: int, mask: int) -> None:
        self.store(ADMUX, value, mask)
        if self.pending_result is None and not self.locked:
            self._place(self._last)          # ADLAR takes effect at once

    def _read_low(self) -> int:
        self.sync()
        self.locked = True
        return self.data[ADCL]

    def _read_high(self) -> int:
        self.sync()
        value = self.data[ADCH]
        self.locked = False
        if self.pending_result is not None:
            self._place(self.pending_result)
            self.pending_result = None
        return value

    def _place(self, result: int) -> None:
        self._last = result
        if self.data[ADMUX] & ADLAR:
            word = result << 6
        else:
            word = result
        self.data[ADCL] = word & 0xFF
        self.data[ADCH] = (word >> 8) & 0xFF

    # ---------------------------------------------------------------- events
    def next_event(self):
        return self.done_at

    def sync(self) -> None:
        cpu = self.cpu
        while self.done_at is not None and cpu.cycles >= self.done_at:
            result = self.sample()
            self.conversions += 1
            if self.locked:
                self.pending_result = result
            else:
                self._place(result)
            d = self.data[ADCSRA] | ADIF
            free_running = d & ADATE and (self.data[ADCSRB] & 7) == 0
            if free_running:
                self.done_at += 13 * self.prescale()
            else:
                d &= ~ADSC
                self.done_at = None
            self.data[ADCSRA] = d & 0xFF
            cpu.update_irq()

    def busy(self) -> bool:
        return self.done_at is not None and not self.data[ADCSRA] & ADATE

    def can_raise(self, source) -> bool:
        return self.done_at is not None
