"""The 1 KB EEPROM and its control registers.

Reading: put the address in EEAR, set EERE; the byte appears in EEDR
and the CPU pauses 4 cycles.

Writing: put the address in EEAR and the data in EEDR, set EEMPE, then
set EEPE within 4 cycles.  EEPE stays set while the cell is programmed
(3.4 ms) and then clears.  EEPM1:0 choose erase-and-write (00), erase
only (01) or write only (10, which can only clear bits).  The EE_READY
interrupt fires whenever EERIE is set and EEPE is clear.
"""

from __future__ import annotations

from ..registers import EEPROM_SIZE, REGISTERS
from .base import Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
EECR, EEDR, EEARL, EEARH = R["EECR"], R["EEDR"], R["EEARL"], R["EEARH"]
EERE, EEPE, EEMPE, EERIE = 0x01, 0x02, 0x04, 0x08
WRITE_SECONDS = 3.4e-3
EE_READY = 22


class EEPROM(Peripheral):
    def attach(self, cpu) -> None:
        super().attach(cpu)
        self.hook(EECR, read=self._read_cr, write=self._write_cr,
                  peek=lambda: self.data[EECR])

    def reset(self) -> None:
        self.mpe_until = -1
        self.write_done_at = None
        self.writes = 0

    def address(self) -> int:
        return (self.data[EEARL] | (self.data[EEARH] << 8)) % EEPROM_SIZE

    def next_event(self):
        return self.write_done_at

    def sync(self) -> None:
        if self.write_done_at is not None and self.cpu.cycles >= self.write_done_at:
            a, mode, value = self.pending_write
            mem = self.cpu.eeprom
            if mode == 0:
                mem[a] = value
            elif mode == 1:
                mem[a] = 0xFF
            elif mode == 2:
                mem[a] &= value
            self.writes += 1
            self.write_done_at = None
            self.data[EECR] &= ~EEPE & 0xFF
            self.cpu.update_irq()

    def busy(self) -> bool:
        return self.write_done_at is not None

    def _read_cr(self) -> int:
        self.sync()
        d = self.data[EECR]
        if self.cpu.cycles > self.mpe_until:
            d &= ~EEMPE & 0xFF                      # EEMPE clears after 4 cycles
        self.data[EECR] = d
        return d

    def _write_cr(self, value: int, mask: int) -> None:
        self.sync()
        cpu = self.cpu
        old = self._read_cr()
        new = (old & ~mask) | (value & mask)
        if new & EEMPE and not old & EEMPE:
            self.mpe_until = cpu.cycles + 4
        start = new & EEPE and not old & EEPE
        read = new & EERE
        # EEPM1:0 can only change while no write is in progress
        keep = EEPE if self.write_done_at is not None else 0
        self.data[EECR] = (new & ~(EERE | EEPE) & 0xFF) | (old & keep)
        if start and self.write_done_at is None and old & EEMPE \
                and cpu.cycles <= self.mpe_until:
            mode = (new >> 4) & 3
            self.pending_write = (self.address(), mode, self.data[EEDR])
            self.write_done_at = cpu.cycles + max(1, int(WRITE_SECONDS * cpu.clock_hz))
            self.data[EECR] |= EEPE
            self.data[EECR] &= ~EEMPE & 0xFF
            cpu.reschedule()
        elif read and self.write_done_at is None:
            self.data[EEDR] = cpu.eeprom[self.address()]
            cpu.cycles += 4                         # the CPU halts while reading
        cpu.update_irq()

    # ----------------------------------------------------------- interrupts
    def pending_irq(self):
        d = self.data[EECR]
        return EE_READY if d & EERIE and not d & EEPE else None

    def ack_irq(self, vector: int) -> None:
        pass

    def could_interrupt(self) -> bool:
        return bool(self.data[EECR] & EERIE)
