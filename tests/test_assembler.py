import unittest
from pathlib import Path

from atmega328p import AsmError, assemble
from atmega328p.decoder import decode, disassemble

DATA = Path(__file__).resolve().parent / "data"


def words(src: str) -> list[int]:
    prog = assemble(src)
    return [prog.flash[a] for a in sorted(prog.flash)]


class Encodings(unittest.TestCase):
    def test_reference_file(self):
        count = 0
        for n, line in enumerate((DATA / "encodings.txt").read_text().splitlines(), 1):
            if not line.strip() or line.startswith("#"):
                continue
            src, expected = (p.strip() for p in line.split("|"))
            want = [int(w, 16) for w in expected.split()]
            with self.subTest(line=n, src=src):
                self.assertEqual([f"{w:04X}" for w in words(src)],
                                 [f"{w:04X}" for w in want])
            count += 1
        self.assertGreater(count, 100)

    def test_round_trip_every_opcode(self):
        """Disassemble every defined word, reassemble it, get the same words."""
        at = 0x2000                      # mid-flash, so relative targets never wrap
        flash = [0] * 0x4000
        flash[at + 1] = 0x1234           # second word for JMP, CALL, LDS, STS
        for w in range(0x10000):
            d = decode(w)
            if d is None:
                continue
            spec, args = d
            if spec.kind in ("ld", "st") and len(args) == 3 and args[2] \
                    and args[0] in (args[1], args[1] + 1):
                continue                 # undefined: pointer changed through itself
            if spec.kind == "jmp" and args[0]:
                continue                 # address bits past 16K words; ignored by the chip
            flash[at] = w
            text, size = disassemble(flash, at)
            got = words(f".org {at}\n" + text)
            self.assertEqual(got, flash[at:at + size], f"{w:04X} -> {text}")


class Directives(unittest.TestCase):
    def test_db_packs_and_pads(self):
        self.assertEqual(words('.db "AB", 1'), [0x4241, 0x0001])

    def test_dw(self):
        self.assertEqual(words(".dw 0x1234, -1"), [0x1234, 0xFFFF])

    def test_labels_are_word_addresses(self):
        prog = assemble("nop\njmp x\nx: nop")
        self.assertEqual(prog.symbols["X"], 3)

    def test_equ_and_def(self):
        self.assertEqual(words(".equ V = 3 + 4\n.def acc = r20\nldi acc, V*2"),
                         [0xE04E])

    def test_set_can_change(self):
        self.assertEqual(words(".set A = 1\nldi r16, A\n.set A = 2\nldi r16, A"),
                         [0xE001, 0xE002])

    def test_forward_reference(self):
        self.assertEqual(words("rjmp end\nnop\nend: nop"), [0xC001, 0, 0])

    def test_dseg_and_eseg(self):
        prog = assemble(".dseg\nbuf: .byte 4\nflag: .byte 1\n"
                        ".eseg\nsaved: .db 7, 8\n.cseg\nlds r16, flag")
        self.assertEqual(prog.symbols["BUF"], 0x100)
        self.assertEqual(prog.symbols["FLAG"], 0x104)
        self.assertEqual(prog.eeprom, {0: 7, 1: 8})
        self.assertEqual(prog.flash, {0: 0x9100, 1: 0x0104})

    def test_functions(self):
        self.assertEqual(words("ldi r30, low(0x1234)\nldi r31, high(0x1234)"),
                         [0xE3E4, 0xE1F2])

    def test_builtin_names(self):
        self.assertEqual(words('.include "m328Pdef.inc"\nsbi DDRB, DDB5'), [0x9A25])

    def test_char_and_dollar_hex(self):
        self.assertEqual(words("ldi r16, 'A'\nldi r17, $41"), [0xE401, 0xE411])

    def test_comment_styles(self):
        self.assertEqual(words("nop ; one\nnop // two\nldi r16, ';'"),
                         [0, 0, 0xE30B])

    def test_conditionals(self):
        src = ".equ F = 1\n.if F == 1\nnop\n.else\nsleep\n.endif"
        self.assertEqual(words(src), [0])

    def test_include_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "defs.inc").write_text(".equ K = 9\n")
            from atmega328p.assembler import assemble as asm
            prog = asm('.include "defs.inc"\nldi r16, K', base=Path(tmp))
            self.assertEqual(prog.flash[0], 0xE009)

    def test_uno_target_limit(self):
        assemble(".org 0x3EFF\nnop", target="uno")
        with self.assertRaises(AsmError):
            assemble(".org 0x3F00\nnop", target="uno")


class Errors(unittest.TestCase):
    def check(self, src: str, fragment: str):
        with self.assertRaises(AsmError) as cm:
            assemble(src)
        self.assertIn(fragment, str(cm.exception))

    def test_ldi_low_register(self):
        self.check("ldi r15, 1", "r16 to r31")

    def test_branch_range(self):
        self.check("breq far\n.org 100\nfar: nop", "limit is -64 to 63")

    def test_rjmp_range(self):
        self.check("rjmp far\n.org 3000\nfar: nop", "limit is -2048 to 2047")

    def test_adiw_register(self):
        self.check("adiw r16, 1", "r24, r26, r28 or r30")

    def test_movw_odd(self):
        self.check("movw r1, r2", "even registers")

    def test_undefined_symbol(self):
        self.check("rjmp nowhere", "undefined symbol")

    def test_duplicate_label(self):
        self.check("a: nop\na: nop", "defined twice")

    def test_overlap(self):
        self.check("nop\n.org 0\nnop", "overlaps")

    def test_unknown(self):
        self.check("frob r1", "unknown instruction")

    def test_operand_count(self):
        self.check("add r1", "takes 2 operands")

    def test_not_register(self):
        self.check("mov 5, r1", "not a register")

    def test_pointer_through_itself(self):
        self.check("ld r26, X+", "undefined")
        self.check("st -Z, r31", "undefined")

    def test_line_number(self):
        self.check("nop\nnop\nldi r0, 1", "line 3")


if __name__ == "__main__":
    unittest.main()
