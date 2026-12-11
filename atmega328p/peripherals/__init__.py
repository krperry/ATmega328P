"""On-chip peripherals of the ATmega328P."""

from .eeprom import EEPROM
from .gpio import GPIO
from .usart import USART

__all__ = ["EEPROM", "GPIO", "USART"]
