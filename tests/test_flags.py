"""Exhaustive flag tests.

The expected flags come from plain integer arithmetic (does the unsigned
result fit? does the signed result fit?), not from the bit formulas in
the manual that the CPU uses, so the two methods check each other.
"""

import unittest

from atmega328p.cpu import ATmega328P, C, H, I, N, S, T, V, Z

VALUES = range(256)


def signed(v: int) -> int:
    return v - 256 if v & 0x80 else v


def flags(r: int, c: bool, v: bool, h: bool, z: bool | None = None) -> int:
    f = 0
    if c:
        f |= C
    if (r == 0) if z is None else z:
        f |= Z
    if r & 0x80:
        f |= N
    if v:
        f |= V
    if bool(r & 0x80) != v:
        f |= S
    if h:
        f |= H
    return f


class Exhaustive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cpu = ATmega328P()

    def run_op(self, op, a, b, sreg=0):
        cpu = self.cpu
        cpu.data[16], cpu.data[17] = a, b
        cpu.sreg = sreg
        getattr(cpu, "op_" + op)(16, 17)
        return cpu.data[16], cpu.sreg

    def test_add_adc(self):
        for carry in (0, 1):
            for a in VALUES:
                for b in VALUES:
                    total = a + b + carry
                    r = total & 0xFF
                    want = flags(r, total > 255,
                                 not -128 <= signed(a) + signed(b) + carry <= 127,
                                 (a & 15) + (b & 15) + carry > 15)
                    got = self.run_op("adc" if carry else "add", a, b, C if carry else 0)
                    if got != (r, want):
                        self.fail(f"add {a}+{b}+{carry}: got {got}, want {(r, want)}")

    def test_sub_sbc_cp_cpc(self):
        for op, carry, keep_z in (("sub", 0, False), ("sbc", 1, True),
                                  ("cp", 0, False), ("cpc", 1, True)):
            for old_z in (0, Z):
                for a in VALUES:
                    for b in VALUES:
                        diff = a - b - carry
                        r = diff & 0xFF
                        z = r == 0 and (not keep_z or bool(old_z))
                        want = flags(r, diff < 0,
                                     not -128 <= signed(a) - signed(b) - carry <= 127,
                                     (a & 15) - (b & 15) - carry < 0, z)
                        got_r, got_f = self.run_op(op, a, b, (C if carry else 0) | old_z)
                        want_r = a if op.startswith("cp") else r
                        if (got_r, got_f) != (want_r, want):
                            self.fail(f"{op} {a}-{b}-{carry} z={old_z}: got "
                                      f"{(got_r, got_f)}, want {(want_r, want)}")

    def test_single_operand(self):
        cpu = self.cpu
        for a in VALUES:
            cases = {
                "inc": ((a + 1) & 0xFF, None, a == 0x7F, None),
                "dec": ((a - 1) & 0xFF, None, a == 0x80, None),
                "neg": ((-a) & 0xFF, a != 0, a == 0x80, bool(((-a) & 0xFF | a) & 8)),
                "com": (~a & 0xFF, True, False, None),
                "lsr": (a >> 1, a & 1, False, None),
                "asr": ((a >> 1) | (a & 0x80), a & 1, None, None),
                "ror": (a >> 1, a & 1, None, None),     # with carry in = 0
            }
            for op, (r, c, v, h) in cases.items():
                # Unaffected flags start set to 1 so we see they stay put.
                start = I | T | H | C if op in ("inc", "dec") else I | T | H
                cpu.data[16] = a
                cpu.sreg = start
                getattr(cpu, "op_" + op)(16)
                if op in ("lsr", "asr", "ror"):
                    v = bool(r & 0x80) != bool(c)       # V = N xor C
                want = flags(r, bool(c) if c is not None else bool(start & C), v,
                             h if h is not None else bool(start & H)) | (I | T)
                self.assertEqual((cpu.data[16], cpu.sreg), (r, want), f"{op} {a}")

    def test_adiw_sbiw(self):
        cpu = self.cpu
        for a in range(0, 0x10000, 97):
            for k in (0, 1, 31, 63):
                for op, r in (("adiw", (a + k) & 0xFFFF), ("sbiw", (a - k) & 0xFFFF)):
                    cpu.set_reg16(24, a)
                    cpu.sreg = 0
                    getattr(cpu, "op_" + op)(24, k)
                    s16 = (a - 0x10000 if a & 0x8000 else a)
                    s16 = s16 + k if op == "adiw" else s16 - k
                    v = not -0x8000 <= s16 <= 0x7FFF
                    c = (a + k > 0xFFFF) if op == "adiw" else (a - k < 0)
                    want = 0
                    want |= C if c else 0
                    want |= Z if r == 0 else 0
                    want |= N if r & 0x8000 else 0
                    want |= V if v else 0
                    want |= S if bool(r & 0x8000) != v else 0
                    self.assertEqual((cpu.reg16(24), cpu.sreg), (r, want), f"{op} {a} {k}")

    def test_multiply(self):
        cpu = self.cpu
        for a in range(0, 256, 3):
            for b in range(0, 256, 5):
                for op, product in (("mul", a * b),
                                    ("muls", signed(a) * signed(b)),
                                    ("mulsu", signed(a) * b),
                                    ("fmul", a * b),
                                    ("fmuls", signed(a) * signed(b)),
                                    ("fmulsu", signed(a) * b)):
                    p = product & 0xFFFF
                    carry = p >> 15
                    if op.startswith("f"):
                        p = (p << 1) & 0xFFFF
                    cpu.data[16], cpu.data[17] = a, b
                    cpu.sreg = 0
                    getattr(cpu, "op_" + op)(16, 17)
                    want = (C if carry else 0) | (Z if p == 0 else 0)
                    self.assertEqual((cpu.data[0] | cpu.data[1] << 8, cpu.sreg),
                                     (p, want), f"{op} {a} {b}")


if __name__ == "__main__":
    unittest.main()
