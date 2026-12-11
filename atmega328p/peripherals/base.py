"""Shared plumbing for on-chip peripherals."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IrqSource:
    """One interrupt: a flag bit, its enable bit, and its vector."""
    vector: int
    flag_addr: int
    flag_mask: int
    enable_addr: int
    enable_mask: int
    auto_clear: bool = True     # cleared by hardware when the vector runs


class Peripheral:
    """Base class.  Registers live in ``cpu.data`` wherever possible, so
    the debugger and the accessible trace see them without special cases.
    """

    sources: tuple[IrqSource, ...] = ()

    def attach(self, cpu) -> None:
        self.cpu = cpu
        self.data = cpu.data

    def reset(self) -> None:
        pass

    # ----------------------------------------------------------- interrupts
    def pending_irq(self):
        d = self.data
        for s in self.sources:
            if d[s.flag_addr] & s.flag_mask and d[s.enable_addr] & s.enable_mask:
                return s.vector
        return None

    def ack_irq(self, vector: int) -> None:
        for s in self.sources:
            if s.vector == vector and s.auto_clear:
                self.data[s.flag_addr] &= ~s.flag_mask & 0xFF

    def could_interrupt(self) -> bool:
        d = self.data
        return any(d[s.enable_addr] & s.enable_mask and
                   (d[s.flag_addr] & s.flag_mask or self.can_raise(s))
                   for s in self.sources)

    def can_raise(self, source: IrqSource) -> bool:
        """Could this source's flag still become set?  Override per device."""
        return False

    # -------------------------------------------------------------- helpers
    def hook(self, addr: int, read=None, write=None, peek=None) -> None:
        if read:
            self.cpu.io_read[addr] = read
        if write:
            self.cpu.io_write[addr] = write
        if peek:
            self.cpu.io_peek[addr] = peek

    def store(self, addr: int, value: int, mask: int) -> int:
        """Plain register write honouring the SBI/CBI mask; returns the new value."""
        v = (self.data[addr] & ~mask) | (value & mask)
        self.data[addr] = v & 0xFF
        return v & 0xFF

    def clear_flags(self, addr: int, value: int, mask: int) -> None:
        """Flag registers: writing 1 to a bit clears it."""
        self.data[addr] &= ~(value & mask) & 0xFF
        self.cpu.update_irq()

    def enable_write(self, addr: int):
        """A write hook for a register holding interrupt enable bits."""
        def write(value: int, mask: int) -> None:
            self.store(addr, value, mask)
            self.cpu.update_irq()
        return write
