import unittest

from atmega328p import ATmega328P, CPUError, assemble
from atmega328p.cpu import C, I, T, Z

HALT = "\nhalt: rjmp halt\n"


def run(src: str, max_cycles: int = 100_000) -> ATmega328P:
    cpu = ATmega328P()
    cpu.load(assemble(src).binary())
    reason = cpu.run(max_cycles=max_cycles)
    assert reason in ("halted", "break", "sleep"), reason
    return cpu


def cycles(src: str) -> int:
    """Cycles used by ``src``, not counting the final halt loop."""
    return run(src + HALT).cycles - 2


class Moves(unittest.TestCase):
    def test_ldi_mov_movw(self):
        cpu = run("ldi r16, 1\nldi r17, 2\nmovw r2, r16\nmov r4, r17" + HALT)
        self.assertEqual(list(cpu.r[2:5]), [1, 2, 2])

    def test_swap(self):
        self.assertEqual(run("ldi r16, 0x3C\nswap r16" + HALT).r[16], 0xC3)

    def test_bst_bld(self):
        cpu = run("ldi r16, 0x80\nbst r16, 7\nclr r17\nbld r17, 2" + HALT)
        self.assertEqual(cpu.r[17], 4)
        self.assertTrue(cpu.sreg & T)

    def test_in_out_sreg(self):
        cpu = run("ldi r16, 0x03\nout SREG, r16\nin r17, SREG" + HALT)
        self.assertEqual(cpu.r[17], 0x03)
        self.assertEqual(cpu.sreg & (C | Z), C | Z)

    def test_registers_are_memory_mapped(self):
        cpu = run("ldi r16, 42\nlds r17, 16\nldi r18, 7\nsts 3, r18" + HALT)
        self.assertEqual((cpu.r[17], cpu.r[3]), (42, 7))


class Memory(unittest.TestCase):
    def test_st_ld_modes(self):
        cpu = run("""
            ldi XL, low(0x100)
            ldi XH, high(0x100)
            ldi r16, 11
            st X+, r16          ; 0x100 = 11, X = 0x101
            ldi r16, 22
            st X, r16           ; 0x101 = 22
            ld r17, -X          ; X = 0x100, r17 = 11
            ldi YL, low(0x100)
            ldi YH, high(0x100)
            ldd r18, Y+1        ; 22
            ldi r16, 33
            std Y+5, r16
            ldi ZL, low(0x106)
            ldi ZH, high(0x106)
            ld r19, -Z          ; 33
            ld r20, Z+          ; 33, Z back to 0x106
        """ + HALT)
        self.assertEqual(list(cpu.data[0x100:0x102]), [11, 22])
        self.assertEqual((cpu.r[17], cpu.r[18], cpu.r[19], cpu.r[20]), (11, 22, 33, 33))
        self.assertEqual((cpu.x, cpu.y, cpu.z), (0x100, 0x100, 0x106))

    def test_lpm(self):
        cpu = run("""
            ldi ZL, low(2*table)
            ldi ZH, high(2*table)
            lpm
            lpm r16, Z+
            lpm r17, Z+
            lpm r18, Z
            rjmp halt
        table: .db 0x12, 0x34, 0x56, 0x78
        """ + HALT)
        self.assertEqual((cpu.r[0], cpu.r[16], cpu.r[17], cpu.r[18]),
                         (0x12, 0x12, 0x34, 0x56))

    def test_read_past_ram_is_an_error(self):
        with self.assertRaises(CPUError) as cm:
            run("ldi ZL, 0\nldi ZH, 9\nld r0, Z" + HALT)
        self.assertIn("past the end of SRAM", str(cm.exception))


class Stack(unittest.TestCase):
    def test_reset_sp_is_ramend(self):
        self.assertEqual(ATmega328P().sp, 0x8FF)

    def test_push_pop(self):
        cpu = run("ldi r16, 5\npush r16\nldi r16, 6\npush r16\npop r17\npop r18" + HALT)
        self.assertEqual((cpu.r[17], cpu.r[18], cpu.sp), (6, 5, 0x8FF))

    def test_call_pushes_low_byte_first(self):
        cpu = run("rjmp start\n.org 0x123\nstart: rcall sub" + HALT + "sub: break")
        # return address 0x124: low byte at 0x8FF, high byte at 0x8FE
        self.assertEqual((cpu.data[0x8FF], cpu.data[0x8FE]), (0x24, 0x01))
        self.assertEqual(cpu.sp, 0x8FD)

    def test_call_ret(self):
        cpu = run("""
            ldi r16, 0
            call add3
            rcall add3
            ldi ZL, low(add3)
            ldi ZH, high(add3)
            icall
            rjmp halt
        add3: subi r16, -3
            ret
        """ + HALT)
        self.assertEqual((cpu.r[16], cpu.sp), (9, 0x8FF))

    def test_ijmp(self):
        cpu = run("ldi ZL, low(t)\nldi ZH, high(t)\nijmp\nldi r16, 1\nt: ldi r17, 2" + HALT)
        self.assertEqual((cpu.r[16], cpu.r[17]), (0, 2))


class Flow(unittest.TestCase):
    def test_countdown_loop(self):
        cpu = run("ldi r16, 10\nclr r17\nloop: inc r17\ndec r16\nbrne loop" + HALT)
        self.assertEqual(cpu.r[17], 10)

    def test_signed_branches(self):
        cpu = run("""
            ldi r16, -5
            ldi r17, 3
            clr r20
            cp r16, r17
            brge no
            ori r20, 1          ; -5 < 3 signed
        no: cp r16, r17
            brlo no2
            ori r20, 2          ; 251 >= 3 unsigned
        no2:
        """ + HALT)
        self.assertEqual(cpu.r[20], 3)

    def test_skip_over_two_word_instruction(self):
        cpu = run("ldi r16, 1\nsbrc r16, 0\nsts 0x100, r16\nldi r17, 9" + HALT)
        self.assertEqual((cpu.data[0x100], cpu.r[17]), (1, 9))
        cpu = run("ldi r16, 1\nsbrs r16, 0\nsts 0x100, r16\nldi r17, 9" + HALT)
        self.assertEqual((cpu.data[0x100], cpu.r[17]), (0, 9))

    def test_cpse(self):
        cpu = run("ldi r16, 4\nldi r17, 4\ncpse r16, r17\nldi r18, 1" + HALT)
        self.assertEqual(cpu.r[18], 0)


class Cycles(unittest.TestCase):
    def test_counts(self):
        cases = {
            "nop": 1, "ldi r16, 1": 1, "adiw r24, 1": 2, "mul r1, r2": 2,
            "push r0": 2, "push r0\npop r0": 4, "lds r0, 0x100": 2,
            "sts 0x100, r0": 2, "ld r0, X": 2, "std Y+1, r0": 2,
            "lpm": 3, "sbi 0x05, 0": 2, "in r0, 0x3F": 1, "movw r0, r2": 1,
            "rjmp PC+1": 2, "jmp next\nnext:": 3, "rcall s\nrjmp e\ns: ret\ne:": 3 + 4 + 2,
            "call s\nrjmp e\ns: ret\ne:": 4 + 4 + 2, "clz\nbreq PC+1": 2,
            "sez\nbreq PC+1": 3, "clr r0\nsbrc r0, 0\nnop": 1 + 2,
            "clr r0\nsbrc r0, 0\njmp 0": 1 + 3, "clr r0\nsbrs r0, 0\nnop": 1 + 1 + 1,
        }
        for src, want in cases.items():
            with self.subTest(src=src):
                self.assertEqual(cycles(src), want)


class Stopping(unittest.TestCase):
    def test_jump_to_self_halts(self):
        cpu = ATmega328P()
        cpu.load(assemble("nop\nhere: rjmp here").binary())
        self.assertEqual(cpu.run(), "halted")
        self.assertEqual(cpu.pc, 1)

    def test_break(self):
        self.assertEqual(run("ldi r16, 1\nbreak\nldi r16, 2").stop_reason, "break")

    def test_sleep_with_interrupts_off(self):
        cpu = run("ldi r16, 1\nout SMCR, r16\nsleep")
        self.assertEqual(cpu.stop_reason, "sleep")

    def test_sleep_without_enable_is_nop(self):
        self.assertEqual(run("sleep\nldi r16, 7" + HALT).r[16], 7)

    def test_erased_flash(self):
        with self.assertRaises(CPUError) as cm:
            run("nop")
        self.assertIn("erased flash", str(cm.exception))

    def test_cycle_limit(self):
        cpu = ATmega328P()
        cpu.load(assemble("a: nop\nrjmp a").binary())
        self.assertEqual(cpu.run(max_cycles=100), "cycle limit")

    def test_breakpoint(self):
        cpu = ATmega328P()
        cpu.load(assemble("nop\nnop\nhere: nop" + HALT).binary())
        self.assertEqual(cpu.run(breakpoints={2}), "breakpoint")
        self.assertEqual(cpu.pc, 2)

    def test_watchpoint(self):
        cpu = ATmega328P()
        cpu.load(assemble("nop\nsts 0x120, r0\nnop" + HALT).binary())
        cpu.watchpoints.add(0x120)
        self.assertEqual(cpu.run(), "watchpoint")
        self.assertEqual(cpu.pc, 3)

    def test_sei_flag(self):
        self.assertTrue(run("sei" + HALT).sreg & I)


if __name__ == "__main__":
    unittest.main()
