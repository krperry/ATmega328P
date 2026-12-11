"""Programs compiled with avr-gcc (see tools/build_c_tests.py).

They run real compiler and avr-libc output (printf, qsort, 64-bit and
floating-point helpers, the EEPROM routines), so they catch mistakes
that hand-written assembly tests miss.
"""

import unittest
from pathlib import Path

from atmega328p.board import Board

C_DIR = Path(__file__).resolve().parent / "data" / "c"


def run_hex(name: str, serial_in: bytes = b"", eeprom: bytes | None = None) -> Board:
    b = Board()
    b.load_hex((C_DIR / name).read_text())
    if eeprom is not None:
        b.cpu.eeprom[:] = eeprom
    b.usart.feed(serial_in)
    reason = b.cpu.run(max_cycles=50_000_000)
    assert reason == "halted", reason
    return b


class CompiledPrograms(unittest.TestCase):
    def test_math(self):
        b = run_hex("math.hex")
        self.assertEqual(b.usart.sent.decode(), (C_DIR / "math.expected").read_text())

    def test_hello_reads_input(self):
        b = run_hex("hello.hex", b"Ada\n")
        self.assertEqual(b.usart.sent.decode(),
                         "Hello from C!\nName? Hi, Ada. Your name has 3 letters.\n")

    def test_eeprom_survives_runs(self):
        first = run_hex("eeprom.hex")
        self.assertEqual(first.usart.sent.decode(), "run 1, word ''\n")
        second = run_hex("eeprom.hex", eeprom=bytes(first.cpu.eeprom))
        self.assertEqual(second.usart.sent.decode(), "run 2, word 'avr'\n")


if __name__ == "__main__":
    unittest.main()
