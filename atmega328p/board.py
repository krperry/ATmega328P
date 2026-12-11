"""A whole chip: the CPU with its peripherals attached."""

from __future__ import annotations

from .cpu import ATmega328P
from .peripherals import EEPROM, GPIO, USART
from .registers import CLOCK_HZ


class Board:
    """An ATmega328P with its peripherals, as on an Arduino Uno."""

    def __init__(self, clock_hz: int = CLOCK_HZ):
        self.cpu = ATmega328P(clock_hz)
        self.gpio = GPIO()
        self.usart = USART()
        self.eeprom = EEPROM()
        for dev in (self.gpio, self.usart, self.eeprom):
            self.cpu.attach(dev)

    def load_hex(self, text: str) -> None:
        from . import intelhex
        for addr, b in intelhex.parse(text).items():
            self.cpu.load(bytes([b]), addr)
