"""Instruction decoding for the ATmega328P (AVRe+ core).

Every instruction is described once, by its 16-bit bit pattern from the
AVR Instruction Set Manual.  The same table drives the CPU and the
disassembler, so they cannot disagree.

Patterns use ``0``/``1`` for fixed bits and letters for fields; a
field's bits are collected from left to right, which matches the
manual's layout for every AVR instruction (for example the ``q`` bits of
LDD, or the ``A`` bits of IN/OUT).

All code addresses are *word* addresses, as the PC counts words.
"""

from __future__ import annotations

from dataclasses import dataclass

from .registers import IO_OFFSET, NAME_AT


@dataclass(frozen=True)
class Spec:
    name: str        # mnemonic as shown by the disassembler
    pattern: str     # 16 characters
    kind: str        # operand layout, see _args()
    mask: int = 0
    value: int = 0

    @property
    def words(self) -> int:
        return 2 if self.kind in ("jmp", "lds", "sts") else 1


# Specific encodings come before the general ones that contain them,
# so the first match wins (for example LD r,Y before LDD r,Y+q).
_RAW = [
    ("nop", "0000000000000000", "none"),
    ("movw", "00000001ddddrrrr", "movw"),
    ("muls", "00000010ddddrrrr", "r16"),
    ("mulsu", "000000110ddd0rrr", "r3"),
    ("fmul", "000000110ddd1rrr", "r3"),
    ("fmuls", "000000111ddd0rrr", "r3"),
    ("fmulsu", "000000111ddd1rrr", "r3"),
    ("cpc", "000001rdddddrrrr", "rr"),
    ("sbc", "000010rdddddrrrr", "rr"),
    ("add", "000011rdddddrrrr", "rr"),
    ("cpse", "000100rdddddrrrr", "rr"),
    ("cp", "000101rdddddrrrr", "rr"),
    ("sub", "000110rdddddrrrr", "rr"),
    ("adc", "000111rdddddrrrr", "rr"),
    ("and", "001000rdddddrrrr", "rr"),
    ("eor", "001001rdddddrrrr", "rr"),
    ("or", "001010rdddddrrrr", "rr"),
    ("mov", "001011rdddddrrrr", "rr"),
    ("cpi", "0011KKKKddddKKKK", "rk"),
    ("sbci", "0100KKKKddddKKKK", "rk"),
    ("subi", "0101KKKKddddKKKK", "rk"),
    ("ori", "0110KKKKddddKKKK", "rk"),
    ("andi", "0111KKKKddddKKKK", "rk"),
    # loads and stores through Y and Z, plain and with displacement
    ("ld_z", "1000000ddddd0000", "ldz"),
    ("ld_y", "1000000ddddd1000", "ldy"),
    ("st_z", "1000001rrrrr0000", "stz"),
    ("st_y", "1000001rrrrr1000", "sty"),
    ("ldd_z", "10q0qq0ddddd0qqq", "lddz"),
    ("ldd_y", "10q0qq0ddddd1qqq", "lddy"),
    ("std_z", "10q0qq1rrrrr0qqq", "stdz"),
    ("std_y", "10q0qq1rrrrr1qqq", "stdy"),
    ("lds", "1001000ddddd0000", "lds"),
    ("ld_z+", "1001000ddddd0001", "ld"),
    ("ld_-z", "1001000ddddd0010", "ld"),
    ("lpm_z", "1001000ddddd0100", "ld"),
    ("lpm_z+", "1001000ddddd0101", "ld"),
    ("ld_y+", "1001000ddddd1001", "ld"),
    ("ld_-y", "1001000ddddd1010", "ld"),
    ("ld_x", "1001000ddddd1100", "ld"),
    ("ld_x+", "1001000ddddd1101", "ld"),
    ("ld_-x", "1001000ddddd1110", "ld"),
    ("pop", "1001000ddddd1111", "d"),
    ("sts", "1001001rrrrr0000", "sts"),
    ("st_z+", "1001001rrrrr0001", "st"),
    ("st_-z", "1001001rrrrr0010", "st"),
    ("st_y+", "1001001rrrrr1001", "st"),
    ("st_-y", "1001001rrrrr1010", "st"),
    ("st_x", "1001001rrrrr1100", "st"),
    ("st_x+", "1001001rrrrr1101", "st"),
    ("st_-x", "1001001rrrrr1110", "st"),
    ("push", "1001001rrrrr1111", "r"),
    ("com", "1001010ddddd0000", "d"),
    ("neg", "1001010ddddd0001", "d"),
    ("swap", "1001010ddddd0010", "d"),
    ("inc", "1001010ddddd0011", "d"),
    ("asr", "1001010ddddd0101", "d"),
    ("lsr", "1001010ddddd0110", "d"),
    ("ror", "1001010ddddd0111", "d"),
    ("bset", "100101000sss1000", "s"),
    ("bclr", "100101001sss1000", "s"),
    ("ijmp", "1001010000001001", "none"),
    ("ret", "1001010100001000", "none"),
    ("reti", "1001010100011000", "none"),
    ("icall", "1001010100001001", "none"),
    ("sleep", "1001010110001000", "none"),
    ("break", "1001010110011000", "none"),
    ("wdr", "1001010110101000", "none"),
    ("lpm", "1001010111001000", "none"),
    ("spm", "1001010111101000", "none"),
    ("dec", "1001010ddddd1010", "d"),
    ("jmp", "1001010kkkkk110k", "jmp"),
    ("call", "1001010kkkkk111k", "jmp"),
    ("adiw", "10010110KKddKKKK", "w"),
    ("sbiw", "10010111KKddKKKK", "w"),
    ("cbi", "10011000AAAAAbbb", "ab"),
    ("sbic", "10011001AAAAAbbb", "ab"),
    ("sbi", "10011010AAAAAbbb", "ab"),
    ("sbis", "10011011AAAAAbbb", "ab"),
    ("mul", "100111rdddddrrrr", "rr"),
    ("in", "10110AAdddddAAAA", "in"),
    ("out", "10111AArrrrrAAAA", "out"),
    ("rjmp", "1100kkkkkkkkkkkk", "rel12"),
    ("rcall", "1101kkkkkkkkkkkk", "rel12"),
    ("ldi", "1110KKKKddddKKKK", "rk"),
    ("brbs", "111100kkkkkkksss", "br"),
    ("brbc", "111101kkkkkkksss", "br"),
    ("bld", "1111100ddddd0bbb", "db"),
    ("bst", "1111101ddddd0bbb", "db"),
    ("sbrc", "1111110rrrrr0bbb", "rb"),
    ("sbrs", "1111111rrrrr0bbb", "rb"),
]


def _compile(name: str, pattern: str, kind: str) -> Spec:
    assert len(pattern) == 16, name
    mask = value = 0
    for ch in pattern:
        mask <<= 1
        value <<= 1
        if ch in "01":
            mask |= 1
            value |= int(ch)
    return Spec(name, pattern, kind, mask, value)


SPECS = [_compile(*row) for row in _RAW]
SPEC_BY_NAME = {s.name: s for s in SPECS}


def _fields(spec: Spec, word: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for i, ch in enumerate(spec.pattern):
        if ch not in "01":
            out[ch] = (out.get(ch, 0) << 1) | ((word >> (15 - i)) & 1)
    return out


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


# Pointer register (low byte) and mode: 0 plain, 1 post-increment, 2 pre-decrement.
PTR = {"x": 26, "y": 28, "z": 30}


def _args(spec: Spec, f: dict[str, int]) -> tuple:
    """Turn raw fields into the operands the CPU uses."""
    k = spec.kind
    if k == "none":
        return ()
    if k == "rr":
        return f["d"], f["r"]
    if k == "rk":                       # LDI, CPI, ... use R16-R31
        return 16 + f["d"], f["K"]
    if k == "r16":                      # MULS
        return 16 + f["d"], 16 + f["r"]
    if k == "r3":                       # MULSU, FMUL*: R16-R23
        return 16 + f["d"], 16 + f["r"]
    if k == "movw":
        return 2 * f["d"], 2 * f["r"]
    if k == "w":                        # ADIW/SBIW: R24, R26, R28, R30
        return 24 + 2 * f["d"], f["K"]
    if k == "d":
        return (f["d"],)
    if k == "r":
        return (f["r"],)
    if k == "s":
        return (f["s"],)
    if k == "br":
        return f["s"], _signed(f["k"], 7)
    if k == "rel12":
        return (_signed(f["k"], 12),)
    if k == "jmp":
        return (f["k"],)                # high 6 bits; low 16 in the next word
    if k == "ab":
        return f["A"], f["b"]
    if k in ("db", "rb"):
        return f.get("d", f.get("r")), f["b"]
    if k == "in":
        return f["d"], f["A"]
    if k == "out":
        return f["A"], f["r"]
    if k == "lds":
        return (f["d"],)
    if k == "sts":
        return (f["r"],)
    if k in ("ldz", "ldy"):
        return f["d"], PTR[k[-1]], 0
    if k in ("stz", "sty"):
        return f["r"], PTR[k[-1]], 0
    if k in ("lddz", "lddy"):
        return f["d"], PTR[k[-1]], f["q"]
    if k in ("stdz", "stdy"):
        return f["r"], PTR[k[-1]], f["q"]
    if k in ("ld", "st"):
        reg = f.get("d", f.get("r"))
        if spec.name.startswith("lpm"):
            return reg, int(spec.name.endswith("+"))
        mode_ptr = spec.name.split("_")[1]
        mode = 1 if mode_ptr.endswith("+") else 2 if mode_ptr.startswith("-") else 0
        return reg, PTR[mode_ptr.strip("+-")], mode
    raise ValueError(k)


_cache: dict[int, tuple[Spec, tuple] | None] = {}


def decode(word: int) -> tuple[Spec, tuple] | None:
    """Return (spec, operands) for a 16-bit word, or None if undefined."""
    try:
        return _cache[word]
    except KeyError:
        pass
    result = None
    for spec in SPECS:
        if word & spec.mask == spec.value:
            result = (spec, _args(spec, _fields(spec, word)))
            break
    _cache[word] = result
    return result


def instruction_words(word: int) -> int:
    d = decode(word)
    return d[0].words if d else 1


# ------------------------------------------------------------- disassembler
SREG_FLAGS = "CZNVSHTI"
BRANCH_SET = ["brcs", "breq", "brmi", "brvs", "brlt", "brhs", "brts", "brie"]
BRANCH_CLEAR = ["brcc", "brne", "brpl", "brvc", "brge", "brhc", "brtc", "brid"]


def io_text(io_addr: int) -> str:
    """Name an I/O address (as used by IN/OUT/SBI/CBI)."""
    return NAME_AT.get(io_addr + IO_OFFSET, f"0x{io_addr:02X}")


def data_text(addr: int) -> str:
    name = NAME_AT.get(addr)
    return name if name else f"0x{addr:04X}"


def _ptr_text(ptr: int, mode: int) -> str:
    p = "XYZ"[(ptr - 26) // 2]
    return p + "+" if mode == 1 else "-" + p if mode == 2 else p


def mnemonic(word: int) -> str:
    """The display mnemonic, with aliases such as SEC, BREQ, CLR, LSL."""
    d = decode(word)
    if d is None:
        return ".dw"
    spec, a = d
    name = spec.name
    if name == "bset":
        return "se" + SREG_FLAGS[a[0]].lower()
    if name == "bclr":
        return "cl" + SREG_FLAGS[a[0]].lower()
    if name == "brbs":
        return BRANCH_SET[a[0]]
    if name == "brbc":
        return BRANCH_CLEAR[a[0]]
    if spec.kind == "rr" and a[0] == a[1]:
        alias = {"add": "lsl", "adc": "rol", "and": "tst", "eor": "clr"}.get(name)
        if alias:
            return alias
    return name.split("_")[0]


def disassemble(flash, addr: int, symbols: dict[int, str] | None = None
                ) -> tuple[str, int]:
    """Return (text, size in words) for the instruction at word ``addr``.

    ``flash`` is a sequence of 16-bit words.  ``symbols`` optionally maps
    word addresses to labels for jump targets.
    """
    n = len(flash)
    word = flash[addr % n]
    d = decode(word)
    if d is None:
        return f".dw 0x{word:04X}", 1
    spec, a = d
    m = mnemonic(word)
    k = spec.kind

    def target(t: int) -> str:
        t %= n
        if symbols and t in symbols:
            return f"{symbols[t]} (0x{t:04X})"
        return f"0x{t:04X}"

    if k == "none":
        return m, 1
    if k == "rr":
        if m in ("lsl", "rol", "tst", "clr"):
            return f"{m} r{a[0]}", 1
        return f"{m} r{a[0]}, r{a[1]}", 1
    if k == "rk":
        return f"{m} r{a[0]}, 0x{a[1]:02X}", 1
    if k in ("r16", "r3"):
        return f"{m} r{a[0]}, r{a[1]}", 1
    if k == "movw":
        return f"movw r{a[0] + 1}:r{a[0]}, r{a[1] + 1}:r{a[1]}", 1
    if k == "w":
        return f"{m} r{a[0] + 1}:r{a[0]}, {a[1]}", 1
    if k in ("d", "r"):
        return f"{m} r{a[0]}", 1
    if k == "s":
        return m, 1
    if k == "br":
        return f"{m} {target(addr + 1 + a[1])}", 1
    if k == "rel12":
        return f"{m} {target(addr + 1 + a[0])}", 1
    if k == "jmp":
        full = (a[0] << 16) | flash[(addr + 1) % n]
        return f"{m} {target(full)}", 2
    if k == "ab":
        return f"{m} {io_text(a[0])}, {a[1]}", 1
    if k in ("db", "rb"):
        return f"{m} r{a[0]}, {a[1]}", 1
    if k == "in":
        return f"in r{a[0]}, {io_text(a[1])}", 1
    if k == "out":
        return f"out {io_text(a[0])}, r{a[1]}", 1
    if k == "lds":
        return f"lds r{a[0]}, {data_text(flash[(addr + 1) % n])}", 2
    if k == "sts":
        return f"sts {data_text(flash[(addr + 1) % n])}, r{a[0]}", 2
    if k in ("ldz", "ldy"):
        return f"ld r{a[0]}, {_ptr_text(a[1], 0)}", 1
    if k in ("stz", "sty"):
        return f"st {_ptr_text(a[1], 0)}, r{a[0]}", 1
    if k in ("lddz", "lddy"):
        return f"ldd r{a[0]}, {_ptr_text(a[1], 0)}+{a[2]}", 1
    if k in ("stdz", "stdy"):
        return f"std {_ptr_text(a[1], 0)}+{a[2]}, r{a[0]}", 1
    if spec.name.startswith("lpm"):
        return f"lpm r{a[0]}, Z{'+' if a[1] else ''}", 1
    if k == "ld":
        return f"ld r{a[0]}, {_ptr_text(a[1], a[2])}", 1
    if k == "st":
        return f"st {_ptr_text(a[1], a[2])}, r{a[0]}", 1
    raise ValueError(k)
