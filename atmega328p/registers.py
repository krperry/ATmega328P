"""ATmega328P register map, bit names and interrupt vectors.

One table feeds the assembler's built-in ``m328Pdef.inc`` names, the
debugger's ``io`` command and the plain-language descriptions.

Addresses here are *data-space* addresses.  Following Atmel's include
file, the assembler defines registers below data address 0x60 by their
I/O address (data address - 0x20), for use with IN/OUT/SBI/CBI, and the
extended I/O registers (0x60 and up) by their data address, for use with
LDS/STS.
"""

from __future__ import annotations

FLASH_BYTES = 32 * 1024
FLASH_WORDS = FLASH_BYTES // 2
FLASHEND = FLASH_WORDS - 1          # last word address, 0x3FFF
SRAM_START = 0x100
SRAM_SIZE = 2048
RAMEND = SRAM_START + SRAM_SIZE - 1  # 0x8FF
DATA_SIZE = RAMEND + 1
EEPROM_SIZE = 1024
E2END = EEPROM_SIZE - 1
IO_OFFSET = 0x20
EXT_IO_END = 0xFF
CLOCK_HZ = 16_000_000                # Arduino Uno crystal
UNO_BOOTLOADER_BYTE = 0x7E00         # Optiboot takes the top 512 bytes

# name -> (data address, bit names from bit 0 up; None = unnamed bit)
REGISTERS: dict[str, tuple[int, list[str | None]]] = {
    "PINB": (0x23, [f"PINB{i}" for i in range(8)]),
    "DDRB": (0x24, [f"DDB{i}" for i in range(8)]),
    "PORTB": (0x25, [f"PORTB{i}" for i in range(8)]),
    "PINC": (0x26, [f"PINC{i}" for i in range(7)]),
    "DDRC": (0x27, [f"DDC{i}" for i in range(7)]),
    "PORTC": (0x28, [f"PORTC{i}" for i in range(7)]),
    "PIND": (0x29, [f"PIND{i}" for i in range(8)]),
    "DDRD": (0x2A, [f"DDD{i}" for i in range(8)]),
    "PORTD": (0x2B, [f"PORTD{i}" for i in range(8)]),
    "TIFR0": (0x35, ["TOV0", "OCF0A", "OCF0B"]),
    "TIFR1": (0x36, ["TOV1", "OCF1A", "OCF1B", None, None, "ICF1"]),
    "TIFR2": (0x37, ["TOV2", "OCF2A", "OCF2B"]),
    "PCIFR": (0x3B, ["PCIF0", "PCIF1", "PCIF2"]),
    "EIFR": (0x3C, ["INTF0", "INTF1"]),
    "EIMSK": (0x3D, ["INT0", "INT1"]),
    "GPIOR0": (0x3E, []),
    "EECR": (0x3F, ["EERE", "EEPE", "EEMPE", "EERIE", "EEPM0", "EEPM1"]),
    "EEDR": (0x40, []),
    "EEARL": (0x41, []),
    "EEARH": (0x42, []),
    "GTCCR": (0x43, ["PSRSYNC", "PSRASY", None, None, None, None, None, "TSM"]),
    "TCCR0A": (0x44, ["WGM00", "WGM01", None, None, "COM0B0", "COM0B1",
                      "COM0A0", "COM0A1"]),
    "TCCR0B": (0x45, ["CS00", "CS01", "CS02", "WGM02", None, None,
                      "FOC0B", "FOC0A"]),
    "TCNT0": (0x46, []),
    "OCR0A": (0x47, []),
    "OCR0B": (0x48, []),
    "GPIOR1": (0x4A, []),
    "GPIOR2": (0x4B, []),
    "SPCR": (0x4C, ["SPR0", "SPR1", "CPHA", "CPOL", "MSTR", "DORD", "SPE", "SPIE"]),
    "SPSR": (0x4D, ["SPI2X", None, None, None, None, None, "WCOL", "SPIF"]),
    "SPDR": (0x4E, []),
    "ACSR": (0x50, ["ACIS0", "ACIS1", "ACIC", "ACIE", "ACI", "ACO", "ACBG", "ACD"]),
    "SMCR": (0x53, ["SE", "SM0", "SM1", "SM2"]),
    "MCUSR": (0x54, ["PORF", "EXTRF", "BORF", "WDRF"]),
    "MCUCR": (0x55, ["IVCE", "IVSEL", None, None, "PUD", "BODSE", "BODS"]),
    "SPMCSR": (0x57, ["SPMEN", "PGERS", "PGWRT", "BLBSET", "RWWSRE", "SIGRD",
                      "RWWSB", "SPMIE"]),
    "SPL": (0x5D, []),
    "SPH": (0x5E, []),
    "SREG": (0x5F, ["SREG_C", "SREG_Z", "SREG_N", "SREG_V", "SREG_S", "SREG_H",
                    "SREG_T", "SREG_I"]),
    "WDTCSR": (0x60, ["WDP0", "WDP1", "WDP2", "WDE", "WDCE", "WDP3", "WDIE", "WDIF"]),
    "CLKPR": (0x61, ["CLKPS0", "CLKPS1", "CLKPS2", "CLKPS3", None, None, None,
                     "CLKPCE"]),
    "PRR": (0x64, ["PRADC", "PRUSART0", "PRSPI", "PRTIM1", None, "PRTIM0",
                   "PRTIM2", "PRTWI"]),
    "OSCCAL": (0x66, []),
    "PCICR": (0x68, ["PCIE0", "PCIE1", "PCIE2"]),
    "EICRA": (0x69, ["ISC00", "ISC01", "ISC10", "ISC11"]),
    "PCMSK0": (0x6B, [f"PCINT{i}" for i in range(8)]),
    "PCMSK1": (0x6C, [f"PCINT{i}" for i in range(8, 15)]),
    "PCMSK2": (0x6D, [f"PCINT{i}" for i in range(16, 24)]),
    "TIMSK0": (0x6E, ["TOIE0", "OCIE0A", "OCIE0B"]),
    "TIMSK1": (0x6F, ["TOIE1", "OCIE1A", "OCIE1B", None, None, "ICIE1"]),
    "TIMSK2": (0x70, ["TOIE2", "OCIE2A", "OCIE2B"]),
    "ADCL": (0x78, []),
    "ADCH": (0x79, []),
    "ADCSRA": (0x7A, ["ADPS0", "ADPS1", "ADPS2", "ADIE", "ADIF", "ADATE", "ADSC",
                      "ADEN"]),
    "ADCSRB": (0x7B, ["ADTS0", "ADTS1", "ADTS2", None, None, None, "ACME"]),
    "ADMUX": (0x7C, ["MUX0", "MUX1", "MUX2", "MUX3", None, "ADLAR", "REFS0",
                     "REFS1"]),
    "DIDR0": (0x7E, ["ADC0D", "ADC1D", "ADC2D", "ADC3D", "ADC4D", "ADC5D"]),
    "DIDR1": (0x7F, ["AIN0D", "AIN1D"]),
    "TCCR1A": (0x80, ["WGM10", "WGM11", None, None, "COM1B0", "COM1B1",
                      "COM1A0", "COM1A1"]),
    "TCCR1B": (0x81, ["CS10", "CS11", "CS12", "WGM12", "WGM13", None,
                      "ICES1", "ICNC1"]),
    "TCCR1C": (0x82, [None, None, None, None, None, None, "FOC1B", "FOC1A"]),
    "TCNT1L": (0x84, []),
    "TCNT1H": (0x85, []),
    "ICR1L": (0x86, []),
    "ICR1H": (0x87, []),
    "OCR1AL": (0x88, []),
    "OCR1AH": (0x89, []),
    "OCR1BL": (0x8A, []),
    "OCR1BH": (0x8B, []),
    "TCCR2A": (0xB0, ["WGM20", "WGM21", None, None, "COM2B0", "COM2B1",
                      "COM2A0", "COM2A1"]),
    "TCCR2B": (0xB1, ["CS20", "CS21", "CS22", "WGM22", None, None,
                      "FOC2B", "FOC2A"]),
    "TCNT2": (0xB2, []),
    "OCR2A": (0xB3, []),
    "OCR2B": (0xB4, []),
    "ASSR": (0xB6, ["TCR2BUB", "TCR2AUB", "OCR2BUB", "OCR2AUB", "TCN2UB",
                    "AS2", "EXCLK"]),
    "TWBR": (0xB8, []),
    "TWSR": (0xB9, ["TWPS0", "TWPS1", None, "TWS3", "TWS4", "TWS5", "TWS6",
                    "TWS7"]),
    "TWAR": (0xBA, ["TWGCE", "TWA0", "TWA1", "TWA2", "TWA3", "TWA4", "TWA5",
                    "TWA6"]),
    "TWDR": (0xBB, []),
    "TWCR": (0xBC, ["TWIE", None, "TWEN", "TWWC", "TWSTO", "TWSTA", "TWEA",
                    "TWINT"]),
    "TWAMR": (0xBD, []),
    "UCSR0A": (0xC0, ["MPCM0", "U2X0", "UPE0", "DOR0", "FE0", "UDRE0", "TXC0",
                      "RXC0"]),
    "UCSR0B": (0xC1, ["TXB80", "RXB80", "UCSZ02", "TXEN0", "RXEN0", "UDRIE0",
                      "TXCIE0", "RXCIE0"]),
    "UCSR0C": (0xC2, ["UCPOL0", "UCSZ00", "UCSZ01", "USBS0", "UPM00", "UPM01",
                      "UMSEL00", "UMSEL01"]),
    "UBRR0L": (0xC4, []),
    "UBRR0H": (0xC5, []),
    "UDR0": (0xC6, []),
}

# 16-bit register names that point at the low byte.
WIDE = {"SP": "SPL", "EEAR": "EEARL", "TCNT1": "TCNT1L", "ICR1": "ICR1L",
        "OCR1A": "OCR1AL", "OCR1B": "OCR1BL", "ADC": "ADCL", "ADCW": "ADCL",
        "UBRR0": "UBRR0L"}

# data address -> register name
NAME_AT = {addr: name for name, (addr, _) in REGISTERS.items()}

# Interrupt vectors in priority order (vector 0 = RESET, highest priority).
# Each vector is 2 words, so vector n lives at word address 2*n.
VECTORS = [
    ("RESET", None), ("INT0", "INT0addr"), ("INT1", "INT1addr"),
    ("PCINT0", "PCI0addr"), ("PCINT1", "PCI1addr"), ("PCINT2", "PCI2addr"),
    ("WDT", "WDTaddr"), ("TIMER2_COMPA", "OC2Aaddr"),
    ("TIMER2_COMPB", "OC2Baddr"), ("TIMER2_OVF", "OVF2addr"),
    ("TIMER1_CAPT", "ICP1addr"), ("TIMER1_COMPA", "OC1Aaddr"),
    ("TIMER1_COMPB", "OC1Baddr"), ("TIMER1_OVF", "OVF1addr"),
    ("TIMER0_COMPA", "OC0Aaddr"), ("TIMER0_COMPB", "OC0Baddr"),
    ("TIMER0_OVF", "OVF0addr"), ("SPI_STC", "SPIaddr"),
    ("USART_RX", "URXCaddr"), ("USART_UDRE", "UDREaddr"),
    ("USART_TX", "UTXCaddr"), ("ADC", "ADCCaddr"), ("EE_READY", "ERDYaddr"),
    ("ANALOG_COMP", "ACIaddr"), ("TWI", "TWIaddr"), ("SPM_READY", "SPMRaddr"),
]
VECTOR_NUMBER = {name: i for i, (name, _) in enumerate(VECTORS)}

# Pin descriptions for friendlier output.
# What each pin is on an Arduino Uno.
PIN_NOTES = {("D", n): f"Arduino pin {n}" for n in range(8)}
PIN_NOTES.update({("B", n): f"Arduino pin {n + 8}" for n in range(6)})
PIN_NOTES.update({("C", n): f"Arduino pin A{n}" for n in range(6)})
PIN_NOTES.update({("B", 5): "the Uno's LED, Arduino pin 13",
                  ("D", 0): "RXD, Arduino pin 0", ("D", 1): "TXD, Arduino pin 1"})


def io_name(data_addr: int) -> str | None:
    return NAME_AT.get(data_addr)


def assembler_symbols() -> dict[str, int]:
    """Names the built-in ``m328Pdef.inc`` provides to the assembler."""
    sym: dict[str, int] = {}
    for name, (addr, bits) in REGISTERS.items():
        sym[name] = addr - IO_OFFSET if addr < 0x60 else addr
        for i, bit in enumerate(bits):
            if bit:
                sym[bit] = i
    for wide, low in WIDE.items():
        sym[wide] = sym[low]
    for port, count in (("B", 8), ("C", 7), ("D", 8)):
        for i in range(count):
            sym[f"P{port}{i}"] = i
    for i, (_, sym_name) in enumerate(VECTORS):
        if sym_name:
            sym[sym_name] = 2 * i
    sym.update({
        "INT_VECTORS_SIZE": 2 * len(VECTORS), "RAMEND": RAMEND,
        "SRAM_START": SRAM_START, "SRAM_SIZE": SRAM_SIZE, "FLASHEND": FLASHEND,
        "E2END": E2END, "EEPROMEND": E2END, "XL": 26, "XH": 27, "YL": 28,
        "YH": 29, "ZL": 30, "ZH": 31,
        # Bit numbers of SREG flags, as in Atmel's include.
        "SREG_C": 0, "SREG_Z": 1, "SREG_N": 2, "SREG_V": 3, "SREG_S": 4,
        "SREG_H": 5, "SREG_T": 6, "SREG_I": 7,
    })
    return {k.upper(): v for k, v in sym.items()}
