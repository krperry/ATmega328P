"""On-chip peripherals of the ATmega328P."""

from .adc import ADC
from .eeprom import EEPROM
from .gpio import GPIO
from .timers import Timers
from .usart import USART
from .watchdog import Watchdog

__all__ = ["ADC", "EEPROM", "GPIO", "Timers", "USART", "Watchdog"]
