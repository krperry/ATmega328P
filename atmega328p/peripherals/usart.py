"""USART0, the serial port wired to the Uno's USB chip.

Transmit has the real two-stage pipeline: a byte written to UDR0 moves
into the shift register, which takes one frame time to send.  UDRE0
says the data register is free, TXC0 that the line has gone idle.  A
frame takes (start + data + parity + stop bits) x 16 x (UBRR0 + 1)
cycles, or x 8 with U2X0, so programs that poll UDRE0 run at real speed.

Receive takes bytes queued with ``feed()``, one per frame time, while
RXEN0 is set.  A byte waits in UDR0 with RXC0 set until it is read; the
next byte does not arrive until then, so input is never lost.
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Optional

from ..registers import REGISTERS
from .base import IrqSource, Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
UCSR0A, UCSR0B, UCSR0C = R["UCSR0A"], R["UCSR0B"], R["UCSR0C"]
UBRR0L, UBRR0H, UDR0 = R["UBRR0L"], R["UBRR0H"], R["UDR0"]
RXC0, TXC0, UDRE0, U2X0, MPCM0 = 0x80, 0x40, 0x20, 0x02, 0x01
RXCIE0, TXCIE0, UDRIE0, RXEN0, TXEN0, UCSZ02 = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04


class USART(Peripheral):
    sources = (
        IrqSource(18, UCSR0A, RXC0, UCSR0B, RXCIE0, auto_clear=False),
        IrqSource(19, UCSR0A, UDRE0, UCSR0B, UDRIE0, auto_clear=False),
        IrqSource(20, UCSR0A, TXC0, UCSR0B, TXCIE0),
    )

    def __init__(self):
        self.on_transmit: Optional[Callable[[int], None]] = None
        self.rx_queue: deque[int] = deque()
        self.sent = bytearray()

    def attach(self, cpu) -> None:
        super().attach(cpu)
        self.hook(UCSR0A, read=self._read_a, write=self._write_a, peek=lambda: self.data[UCSR0A])
        self.hook(UCSR0B, write=self._write_b)
        self.hook(UDR0, read=self._read_udr, write=self._write_udr,
                  peek=lambda: self.data[UDR0])

    def reset(self) -> None:
        self.data[UCSR0A] = UDRE0
        self.data[UCSR0C] = 0x06              # 8 data bits, no parity, 1 stop
        self.tx_shift: Optional[int] = None
        self.tx_buffer: Optional[int] = None
        self.tx_done_at = 0
        self.rx_at: Optional[int] = None
        self.baud_used: Optional[float] = None

    # --------------------------------------------------------------- timing
    def frame_cycles(self) -> int:
        d = self.data
        ubrr = d[UBRR0L] | (d[UBRR0H] & 0x0F) << 8
        per_bit = (8 if d[UCSR0A] & U2X0 else 16) * (ubrr + 1)
        c = d[UCSR0C]
        size = ((c >> 1) & 3) | (4 if d[UCSR0B] & UCSZ02 else 0)
        data_bits = {0: 5, 1: 6, 2: 7, 3: 8, 7: 9}.get(size, 8)
        parity = 1 if c & 0x20 else 0
        stop = 2 if c & 0x08 else 1
        return (1 + data_bits + parity + stop) * per_bit

    def baud(self) -> float:
        d = self.data
        ubrr = d[UBRR0L] | (d[UBRR0H] & 0x0F) << 8
        return self.cpu.clock_hz / ((8 if d[UCSR0A] & U2X0 else 16) * (ubrr + 1))

    def next_event(self):
        t = self.tx_done_at if self.tx_shift is not None else None
        if self.rx_at is not None and (t is None or self.rx_at < t):
            t = self.rx_at
        return t

    def sync(self) -> None:
        now = self.cpu.cycles
        d = self.data
        changed = False
        while self.tx_shift is not None and now >= self.tx_done_at:
            self.sent.append(self.tx_shift)
            if self.on_transmit:
                self.on_transmit(self.tx_shift)
            changed = True
            if self.tx_buffer is not None:
                self.tx_shift, self.tx_buffer = self.tx_buffer, None
                d[UCSR0A] |= UDRE0
                self.tx_done_at += self.frame_cycles()
            else:
                self.tx_shift = None
                d[UCSR0A] |= TXC0
        if self.rx_at is not None and now >= self.rx_at and not d[UCSR0A] & RXC0:
            self.rx_at = None
            if self.rx_queue and d[UCSR0B] & RXEN0:
                d[UDR0] = self.rx_queue.popleft()
                d[UCSR0A] |= RXC0
                changed = True
        if changed:
            self.cpu.update_irq()

    def _schedule_rx(self) -> None:
        if self.rx_at is None and self.rx_queue and self.data[UCSR0B] & RXEN0 \
                and not self.data[UCSR0A] & RXC0:
            self.rx_at = self.cpu.cycles + self.frame_cycles()
            self.cpu.reschedule()

    def feed(self, data: bytes) -> None:
        """Queue bytes to arrive on the RX pin."""
        self.rx_queue.extend(data)
        self._schedule_rx()
        if data:
            self.cpu.wake()

    # ------------------------------------------------------------ registers
    def _read_a(self) -> int:
        self.sync()
        return self.data[UCSR0A]

    def _write_a(self, value: int, mask: int) -> None:
        self.sync()
        d = self.data
        d[UCSR0A] &= ~(value & mask & TXC0) & 0xFF        # TXC0: write 1 to clear
        writable = (U2X0 | MPCM0) & mask
        d[UCSR0A] = (d[UCSR0A] & ~writable) | (value & writable)
        self.cpu.update_irq()

    def _write_b(self, value: int, mask: int) -> None:
        self.sync()
        self.store(UCSR0B, value, mask)
        self._schedule_rx()
        self.cpu.update_irq()

    def _read_udr(self) -> int:
        self.sync()
        d = self.data
        if d[UCSR0A] & RXC0:
            d[UCSR0A] &= ~RXC0 & 0xFF
            self.cpu.update_irq()
            self._schedule_rx()
        return d[UDR0]

    def _write_udr(self, value: int, mask: int) -> None:
        self.sync()
        d = self.data
        if not d[UCSR0B] & TXEN0:
            return                                  # transmitter off: lost
        if self.baud_used is None:
            self.baud_used = self.baud()
        if self.tx_shift is None:
            self.tx_shift = value
            self.tx_done_at = self.cpu.cycles + self.frame_cycles()
            self.cpu.reschedule()
        elif self.tx_buffer is None:
            self.tx_buffer = value
            d[UCSR0A] &= ~UDRE0 & 0xFF
        # else: written while UDRE0 was clear, which the chip ignores
        self.cpu.update_irq()

    def busy(self) -> bool:
        return self.tx_shift is not None

    # ----------------------------------------------------------- interrupts
    def can_raise(self, source: IrqSource) -> bool:
        if source.vector == 18:
            return bool(self.rx_queue) and bool(self.data[UCSR0B] & RXEN0)
        if source.vector == 20:
            return self.tx_shift is not None
        return False
