"""The instruction reference (docs/opcodes.html) must agree with the emulator."""

import unittest

from atmega328p import ATmega328P, assemble
from atmega328p.decoder import decode
from atmega328p.reference import ENTRIES

# Point X, Y and Z at SRAM so loads and stores in the examples are safe.
SETUP = ("ldi XL, 0\nldi XH, 1\nldi YL, 0\nldi YH, 1\nldi ZL, 0\nldi ZH, 1\n"
         "ldi r16, 3\nldi r17, 5\npush r16\n")    # so pop has a byte to take


def cycles_of(body: str) -> int:
    cpu = ATmega328P()
    cpu.load(assemble(SETUP + body + "\nbreak\n").binary())
    assert cpu.run(max_cycles=1000) == "break"
    return cpu.cycles


class Reference(unittest.TestCase):
    def test_cycle_counts(self):
        base = cycles_of("")
        checked = 0
        for e in ENTRIES:
            if not e.example or not e.cycles.isdigit():
                continue
            with self.subTest(e.syntax):
                self.assertEqual(cycles_of(e.example) - base, int(e.cycles))
            checked += 1
        self.assertGreater(checked, 80)

    def test_examples_use_the_named_encoding(self):
        for e in ENTRIES:
            if not e.example:
                continue
            word = assemble(e.example).flash[0]
            with self.subTest(e.syntax):
                self.assertEqual(decode(word)[0].name, e.spec)

    def test_every_instruction_is_documented(self):
        from atmega328p.decoder import SPECS
        documented = {e.spec for e in ENTRIES}
        # load/store pointer variants are documented by their X form
        variants = {s.name for s in SPECS if s.name.startswith(("ld_", "st_", "ldd_z",
                                                               "std_z"))}
        missing = {s.name for s in SPECS} - documented - variants
        self.assertEqual(missing, set())


if __name__ == "__main__":
    unittest.main()
