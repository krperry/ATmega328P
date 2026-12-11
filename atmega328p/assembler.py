"""Two-pass assembler for ATmega328P assembly language.

The syntax follows Atmel's assembler (and avra), so examples from books
and data sheets work.  Case does not matter.

    ; comment                       (// also starts a comment)
    .include "m328Pdef.inc"         ; built in: register and bit names
    .equ  LED = 5                   ; constant (.set allows redefinition)
    .def  temp = r16                ; register alias
    .cseg                           ; flash (word addresses), the default
    .org  0x0000
            rjmp  reset
    reset:  ldi   temp, high(RAMEND)
            out   SPH, temp
    table:  .db   "Hi", 0           ; bytes, packed two to a word
            .dw   1234, label       ; words
    .dseg                           ; SRAM (data addresses from 0x100)
    buffer: .byte 16                ; reserve bytes
    .eseg                           ; EEPROM (byte addresses from 0)
    saved:  .db   1, 2, 3

Numbers: 42, 0x2A, $2A, 0b101010, 'A'.  ``PC`` is the current address.
Expressions use + - * / % & | ^ << >> ~ ( ), comparisons, and the
functions low() high() byte2() byte3() byte4() lwrd() hwrd() lo8() hi8()
exp2() log2() abs().

Code labels are word addresses, as the PC counts words.  LPM reads
bytes, so point Z at a table with ``ldi ZL, low(2*table)``.
"""

from __future__ import annotations

import ast
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import intelhex
from .decoder import SPEC_BY_NAME, Spec
from .registers import (EEPROM_SIZE, FLASH_WORDS, RAMEND, SRAM_START,
                        UNO_BOOTLOADER_BYTE, assembler_symbols)


class AsmError(Exception):
    pass


# ----------------------------------------------------------------- encoding
def encode(spec: Spec | str, **fields: int) -> int:
    """Fill a spec's bit pattern with field values; return the first word."""
    if isinstance(spec, str):
        spec = SPEC_BY_NAME[spec]
    word = spec.value
    for letter, value in fields.items():
        positions = [15 - i for i, ch in enumerate(spec.pattern) if ch == letter]
        if not positions:
            raise KeyError(f"{spec.name} has no field {letter}")
        for i, bit in enumerate(reversed(positions)):
            if value >> i & 1:
                word |= 1 << bit
    return word


RR = {"add", "adc", "sub", "sbc", "and", "or", "eor", "mov", "cp", "cpc",
      "cpse", "mul"}
RK = {"ldi", "cpi", "sbci", "subi", "ori", "andi"}
R3 = {"mulsu", "fmul", "fmuls", "fmulsu"}
SINGLE_D = {"com", "neg", "swap", "inc", "asr", "lsr", "ror", "dec", "pop"}
NO_OPERANDS = {"nop", "ijmp", "ret", "reti", "icall", "sleep", "break",
               "wdr", "spm"}
REG_ALIASES = {"lsl": "add", "rol": "adc", "tst": "and", "clr": "eor"}
FLAGS = "cznvshti"
SREG_ALIASES = {**{"se" + f: ("bset", i) for i, f in enumerate(FLAGS)},
                **{"cl" + f: ("bclr", i) for i, f in enumerate(FLAGS)}}
BRANCHES = {
    "brcs": ("brbs", 0), "brlo": ("brbs", 0), "brcc": ("brbc", 0),
    "brsh": ("brbc", 0), "breq": ("brbs", 1), "brne": ("brbc", 1),
    "brmi": ("brbs", 2), "brpl": ("brbc", 2), "brvs": ("brbs", 3),
    "brvc": ("brbc", 3), "brlt": ("brbs", 4), "brge": ("brbc", 4),
    "brhs": ("brbs", 5), "brhc": ("brbc", 5), "brts": ("brbs", 6),
    "brtc": ("brbc", 6), "brie": ("brbs", 7), "brid": ("brbc", 7),
}
AB = {"cbi", "sbic", "sbi", "sbis"}
TWO_WORD = {"jmp", "call", "lds", "sts"}
MNEMONICS = (RR | RK | R3 | SINGLE_D | NO_OPERANDS | set(REG_ALIASES)
             | set(SREG_ALIASES) | set(BRANCHES) | AB | TWO_WORD
             | {"muls", "movw", "adiw", "sbiw", "push", "bset", "bclr", "brbs",
                "brbc", "rjmp", "rcall", "bld", "bst", "sbrc", "sbrs", "in",
                "out", "ld", "st", "ldd", "std", "lpm", "ser", "sbr", "cbr"})

DIRECTIVES = {".equ", ".set", ".def", ".undef", ".org", ".db", ".dw", ".byte",
              ".cseg", ".dseg", ".eseg", ".include", ".device", ".exit",
              ".list", ".nolist", ".listmac", ".message", ".warning", ".error",
              ".macro", ".endm", ".endmacro", ".if", ".ifdef", ".ifndef",
              ".else", ".endif", ".elif", ".csegsize", ".overlap", ".nooverlap"}
BUILTIN_INCLUDES = {"m328pdef.inc", "m328def.inc"}

# ------------------------------------------------------------- expressions
_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.floordiv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.BitAnd: operator.and_, ast.BitOr: operator.or_,
    ast.BitXor: operator.xor, ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}
_UNOPS = {ast.USub: operator.neg, ast.UAdd: operator.pos,
          ast.Invert: operator.invert, ast.Not: lambda v: int(not v)}
_CMPOPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
           ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}
FUNCTIONS = {
    "LOW": lambda v: v & 0xFF, "LO8": lambda v: v & 0xFF,
    "HIGH": lambda v: (v >> 8) & 0xFF, "HI8": lambda v: (v >> 8) & 0xFF,
    "BYTE2": lambda v: (v >> 8) & 0xFF, "BYTE3": lambda v: (v >> 16) & 0xFF,
    "BYTE4": lambda v: (v >> 24) & 0xFF, "LWRD": lambda v: v & 0xFFFF,
    "HWRD": lambda v: (v >> 16) & 0xFFFF, "EXP2": lambda v: 1 << v,
    "LOG2": lambda v: max(v, 1).bit_length() - 1, "ABS": abs,
}

_TOKEN_RE = re.compile(
    r"'(\\.|[^'\\])'"                  # character literal
    r"|\$([0-9A-Fa-f]+)\b"             # $1F
    r"|(&&)|(\|\|)|(!(?!=))"           # C-style logic
)

_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "\\": "\\",
            "'": "'", '"': '"'}


@dataclass
class Line:
    number: int
    text: str
    file: str = ""
    label: str | None = None
    op: str | None = None
    operands: list[str] = field(default_factory=list)
    segment: str = "cseg"
    address: int = 0
    words: list[int] = field(default_factory=list)
    data: bytes = b""


@dataclass
class Program:
    flash: dict[int, int]              # word address -> word
    eeprom: dict[int, int]             # byte address -> byte
    symbols: dict[str, int]            # user-defined symbols only, keys upper case
    labels: dict[str, tuple[str, int]]  # label -> (segment, address)
    lines: list[Line]
    names: dict[str, str] = field(default_factory=dict)  # upper case -> as written

    def symbol_table(self) -> list[tuple[str, int]]:
        """(name as written, value), sorted by value."""
        return sorted(((self.names.get(k, k), v) for k, v in self.symbols.items()),
                      key=lambda kv: (kv[1], kv[0]))

    def code_labels(self) -> dict[int, str]:
        """Word address -> label, for the disassembler and debugger."""
        out: dict[int, str] = {}
        for name, (seg, addr) in self.labels.items():
            if seg == "cseg":
                out.setdefault(addr, name)
        return out

    def binary(self) -> bytes:
        """Flash image from address 0, little-endian, up to the last word."""
        if not self.flash:
            return b""
        out = bytearray(b"\xff\xff") * (max(self.flash) + 1)
        for a, w in self.flash.items():
            out[2 * a] = w & 0xFF
            out[2 * a + 1] = w >> 8
        return bytes(out)

    def flash_cells(self) -> dict[int, int]:
        cells = {}
        for a, w in self.flash.items():
            cells[2 * a] = w & 0xFF
            cells[2 * a + 1] = w >> 8
        return cells

    def hex(self) -> str:
        return intelhex.dump(self.flash_cells())

    def eeprom_hex(self) -> str:
        return intelhex.dump(self.eeprom)

    @property
    def end_byte(self) -> int:
        """One past the last flash byte used."""
        return 2 * (max(self.flash) + 1) if self.flash else 0

    def listing(self) -> str:
        out = []
        for ln in self.lines:
            if ln.words:
                code = " ".join(f"{w:04X}" for w in ln.words[:4])
                if len(ln.words) > 4:
                    code += " ..."
                addr = f"{ln.address:04X}"
            elif ln.data:
                code = " ".join(f"{b:02X}" for b in ln.data[:4])
                addr = f"{ln.address:04X}"
            else:
                code, addr = "", f"{ln.address:04X}" if ln.label else "    "
            out.append(f"{ln.number:4d}  {addr}  {code:<10}  {ln.text.rstrip()}")
        return "\n".join(out)


def _split_operands(s: str) -> list[str]:
    parts, cur, quote = [], "", None
    depth = 0
    for ch in s:
        if quote:
            cur += ch
            if ch == quote and not cur.endswith("\\" + quote):
                quote = None
        elif ch in "'\"":
            quote = ch
            cur += ch
        elif ch == "(":
            depth += 1
            cur += ch
        elif ch == ")":
            depth -= 1
            cur += ch
        elif ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _strip_comment(s: str) -> str:
    quote = None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            # an apostrophe is only a quote if it closes within 3 chars ('A', '\n')
            if ch == "'" and not re.match(r"'(\\.|[^'\\])'", s[i:]):
                pass
            else:
                quote = ch
        elif ch == ";" or s.startswith("//", i):
            return s[:i]
        i += 1
    return s


def _unescape(body: str) -> bytes:
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            out += _ESCAPES.get(body[i + 1], body[i + 1]).encode("latin-1")
            i += 2
        else:
            out += ch.encode("latin-1")
            i += 1
    return bytes(out)


class Assembler:
    def __init__(self, target: str | None = None):
        self.builtins = assembler_symbols()
        self.symbols: dict[str, int] = {}
        self.labels: dict[str, tuple[str, int]] = {}
        self.defs: dict[str, int] = {}
        self.target = target

    # ----------------------------------------------------------- errors
    @staticmethod
    def _err(ln: Line, msg: str) -> AsmError:
        where = f"{ln.file}:" if ln.file else "line "
        return AsmError(f"{where}{ln.number}: {msg}")

    # ----------------------------------------------------------- expressions
    def eval(self, expr: str, ln: Line, required: bool = True) -> int:
        def repl(m):
            if m.group(1) is not None:
                ch = m.group(1)
                return str(ord(_ESCAPES.get(ch[1], ch[1]) if ch.startswith("\\") else ch))
            if m.group(2):
                return str(int(m.group(2), 16))
            if m.group(3):
                return " and "
            if m.group(4):
                return " or "
            return " not "

        src = _TOKEN_RE.sub(repl, expr.strip())
        try:
            tree = ast.parse(src, mode="eval")
        except SyntaxError:
            raise self._err(ln, f"bad expression '{expr}'")

        def ev(node):
            if isinstance(node, ast.Expression):
                return ev(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, int):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
                left, right = ev(node.left), ev(node.right)
                if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                    if not required:
                        return 0
                    raise self._err(ln, f"division by zero in '{expr}'")
                return _BINOPS[type(node.op)](left, right)
            if isinstance(node, ast.UnaryOp) and type(node.op) in _UNOPS:
                return _UNOPS[type(node.op)](ev(node.operand))
            if isinstance(node, ast.BoolOp):
                vals = [ev(v) for v in node.values]
                return int(all(vals) if isinstance(node.op, ast.And) else any(vals))
            if isinstance(node, ast.Compare) and len(node.ops) == 1 \
                    and type(node.ops[0]) in _CMPOPS:
                return int(_CMPOPS[type(node.ops[0])](ev(node.left),
                                                      ev(node.comparators[0])))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id.upper() in FUNCTIONS and len(node.args) == 1:
                return FUNCTIONS[node.func.id.upper()](ev(node.args[0]))
            if isinstance(node, ast.Name):
                return self._lookup(node.id, ln, required)
            raise self._err(ln, f"unsupported expression '{expr}'")

        return ev(tree)

    def _lookup(self, name: str, ln: Line, required: bool) -> int:
        key = name.upper()
        if key == "PC":
            return ln.address
        if key in self.symbols:
            return self.symbols[key]
        if key in self.builtins:
            return self.builtins[key]
        if required:
            raise self._err(ln, f"undefined symbol '{name}'")
        return 0

    def _range(self, value: int, lo: int, hi: int, what: str, ln: Line) -> int:
        if not lo <= value <= hi:
            raise self._err(ln, f"{what} {value} is out of range {lo} to {hi}")
        return value

    def _imm8(self, s: str, ln: Line) -> int:
        v = self.eval(s, ln)
        return self._range(v, -128, 255, "8-bit value", ln) & 0xFF

    # ------------------------------------------------------------- registers
    def _reg(self, s: str, ln: Line, lo: int = 0, hi: int = 31) -> int:
        t = s.strip()
        m = re.fullmatch(r"[rR](\d+)", t)
        if m:
            v = int(m.group(1))
        elif t.upper() in self.defs:
            v = self.defs[t.upper()]
        elif t.upper() in ("XL", "XH", "YL", "YH", "ZL", "ZH"):
            v = self.builtins[t.upper()]
        else:
            raise self._err(ln, f"'{s}' is not a register")
        if not 0 <= v <= 31:
            raise self._err(ln, f"there is no register r{v}")
        if not lo <= v <= hi:
            raise self._err(ln, f"{ln.op} needs a register from r{lo} to r{hi}, "
                                f"not r{v}")
        return v

    def _reg_pair(self, s: str, ln: Line) -> int:
        """A register pair: r24, r25:r24, X, Y, Z, XL..ZL.  Returns the low register."""
        t = s.strip().upper()
        if t in ("X", "Y", "Z"):
            return {"X": 26, "Y": 28, "Z": 30}[t]
        if ":" in t:
            high, low = (self._reg(p, ln) for p in t.split(":"))
            if high != low + 1:
                raise self._err(ln, f"'{s}' is not a register pair (high:low)")
            return low
        return self._reg(s, ln)

    # ---------------------------------------------------------------- parsing
    def _parse(self, source: str, filename: str, base: Path | None,
               depth: int = 0) -> list[Line]:
        lines = []
        for n, raw in enumerate(source.splitlines(), 1):
            ln = Line(n, raw.rstrip(), filename)
            body = _strip_comment(raw).strip()
            m = re.match(r"([A-Za-z_][\w]*)\s*:(?!:)\s*(.*)$", body)
            if m and not re.match(r"[rR]\d+\s*:", body):
                ln.label, body = m.group(1), m.group(2)
            if body:
                parts = body.split(None, 1)
                ln.op = parts[0].lower()
                rest = parts[1] if len(parts) > 1 else ""
                if ln.op in (".equ", ".set", ".def"):
                    m = re.match(r"([A-Za-z_]\w*)\s*=\s*(.+)$", rest)
                    if not m:
                        raise self._err(ln, f"{ln.op} needs NAME = value")
                    ln.operands = [m.group(1), m.group(2).strip()]
                else:
                    ln.operands = _split_operands(rest)
                if ln.op == ".include":
                    lines.append(ln)
                    lines += self._include(ln, base, depth)
                    continue
                if ln.op == ".exit":
                    lines.append(ln)
                    break
            lines.append(ln)
        return lines

    def _include(self, ln: Line, base: Path | None, depth: int) -> list[Line]:
        if not ln.operands:
            raise self._err(ln, ".include needs a file name")
        name = ln.operands[0].strip("\"'<>")
        if Path(name).name.lower() in BUILTIN_INCLUDES:
            return []                          # names are always available
        if depth > 8:
            raise self._err(ln, "includes nested too deeply")
        path = (base or Path.cwd()) / name
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            raise self._err(ln, f"cannot read include file '{name}': {e.strerror}")
        return self._parse(text, path.name, path.parent, depth + 1)

    # ----------------------------------------------------------------- sizes
    def _size(self, ln: Line) -> int:
        """Size of a line in its segment's units (words in cseg, bytes elsewhere)."""
        op = ln.op
        if op == ".db":
            count = 0
            for item in ln.operands:
                if len(item) >= 2 and item[0] == item[-1] == '"':
                    count += len(_unescape(item[1:-1]))
                else:
                    count += 1
            return (count + 1) // 2 if ln.segment == "cseg" else count
        if op == ".dw":
            return len(ln.operands) * (1 if ln.segment == "cseg" else 2)
        if op == ".byte":
            return self.eval(ln.operands[0], ln) if ln.operands else 1
        if op in TWO_WORD:
            return 2
        if op in MNEMONICS:
            return 1
        raise self._err(ln, f"unknown instruction '{op}'")

    # ---------------------------------------------------------------- passes
    def assemble(self, source: str, filename: str = "",
                 base: Path | None = None) -> Program:
        lines = self._parse(source, filename, base)
        self._pass1(lines)
        flash, eeprom = self._pass2(lines)
        names = {n.upper(): n for n in self.labels}
        for ln in lines:
            if ln.op in (".equ", ".set") and ln.operands:
                names.setdefault(ln.operands[0].upper(), ln.operands[0])
        prog = Program(flash, eeprom, dict(self.symbols), dict(self.labels), lines, names)
        if self.target == "uno" and prog.end_byte > UNO_BOOTLOADER_BYTE:
            raise AsmError(
                f"program ends at byte hex {prog.end_byte:04X}, past hex "
                f"{UNO_BOOTLOADER_BYTE:04X} where the Uno bootloader starts")
        return prog

    def _pass1(self, lines: list[Line]) -> None:
        loc = {"cseg": 0, "dseg": SRAM_START, "eseg": 0}
        seg = "cseg"
        cond: list[bool] = []
        for ln in lines:
            ln.segment = seg
            ln.address = loc[seg]
            active = all(cond)
            op = ln.op
            if op in (".if", ".ifdef", ".ifndef", ".else", ".elif", ".endif"):
                self._conditional(ln, cond, active)
                ln.op = None
                continue
            if not active:
                ln.op, ln.label = None, None
                continue
            if op in (".macro", ".endm", ".endmacro"):
                raise self._err(ln, "macros are not supported")
            if op in (".error",):
                raise self._err(ln, " ".join(ln.operands).strip('"'))
            if ln.label:
                if ln.label.upper() in self.symbols:
                    raise self._err(ln, f"'{ln.label}' is defined twice")
                self.labels[ln.label] = (seg, loc[seg])
                self.symbols[ln.label.upper()] = loc[seg]
            if op is None:
                continue
            if op in (".equ", ".set"):
                name = ln.operands[0].upper()
                if op == ".equ" and name in self.symbols:
                    raise self._err(ln, f"'{name}' is defined twice")
                self.symbols[name] = self.eval(ln.operands[1], ln, required=False)
            elif op == ".def":
                self.defs[ln.operands[0].upper()] = self._reg(ln.operands[1], ln)
            elif op == ".undef":
                self.defs.pop(ln.operands[0].upper(), None)
            elif op in (".cseg", ".dseg", ".eseg"):
                seg = op[1:]
            elif op == ".org":
                loc[seg] = ln.address = self.eval(ln.operands[0], ln)
                if ln.label:
                    self.labels[ln.label] = (seg, loc[seg])
                    self.symbols[ln.label.upper()] = loc[seg]
            elif op in DIRECTIVES:
                if op in (".db", ".dw", ".byte"):
                    if op != ".byte" and seg == "dseg":
                        raise self._err(ln, f"{op} is not allowed in .dseg; "
                                            f"use .byte to reserve space")
                    loc[seg] += self._size(ln)
            else:
                if seg != "cseg":
                    raise self._err(ln, f"instruction '{op}' outside .cseg")
                loc[seg] += self._size(ln)
            limit = {"cseg": FLASH_WORDS, "dseg": RAMEND + 1, "eseg": EEPROM_SIZE}[seg]
            if loc[seg] > limit:
                raise self._err(ln, f"{seg} past its end (hex {limit:04X})")

        # Re-evaluate constants now that every label is known.
        self.symbols.update({n.upper(): a for n, (_, a) in self.labels.items()})
        for ln in lines:
            if ln.op == ".equ":
                self.symbols[ln.operands[0].upper()] = self.eval(ln.operands[1], ln)

    def _conditional(self, ln: Line, cond: list[bool], active: bool) -> None:
        op = ln.op
        if op == ".if":
            cond.append(bool(self.eval(ln.operands[0], ln)) if active else False)
        elif op in (".ifdef", ".ifndef"):
            name = ln.operands[0].upper()
            defined = name in self.symbols or name in self.builtins
            cond.append(defined == (op == ".ifdef"))
        elif op == ".else":
            if not cond:
                raise self._err(ln, ".else without .if")
            cond[-1] = not cond[-1]
        elif op == ".elif":
            if not cond:
                raise self._err(ln, ".elif without .if")
            cond[-1] = (not cond[-1]) and bool(self.eval(ln.operands[0], ln))
        else:
            if not cond:
                raise self._err(ln, ".endif without .if")
            cond.pop()

    def _pass2(self, lines: list[Line]) -> tuple[dict[int, int], dict[int, int]]:
        flash: dict[int, int] = {}
        eeprom: dict[int, int] = {}
        for ln in lines:
            op = ln.op
            if op is None:
                continue
            if op in (".set",):              # replay redefinitions in order
                self.symbols[ln.operands[0].upper()] = self.eval(ln.operands[1], ln)
                continue
            if op == ".def":
                self.defs[ln.operands[0].upper()] = self._reg(ln.operands[1], ln)
                continue
            if op == ".undef":
                self.defs.pop(ln.operands[0].upper(), None)
                continue
            if op in (".db", ".dw") and ln.segment == "eseg":
                ln.data = self._data_bytes(ln)
                for i, b in enumerate(ln.data):
                    a = ln.address + i
                    if a in eeprom:
                        raise self._err(ln, f"overlaps EEPROM byte hex {a:04X}")
                    eeprom[a] = b
                continue
            if op in DIRECTIVES:
                if op in (".db", ".dw"):
                    ln.words = self._data_words(ln)
                else:
                    continue
            else:
                ln.words = self._encode(ln)
            for i, w in enumerate(ln.words):
                a = ln.address + i
                if a in flash:
                    raise self._err(ln, f"overlaps code at word hex {a:04X}")
                flash[a] = w
        return flash, eeprom

    def _data_bytes(self, ln: Line) -> bytes:
        out = bytearray()
        for item in ln.operands:
            if len(item) >= 2 and item[0] == item[-1] == '"':
                if ln.op == ".dw":
                    raise self._err(ln, "strings need .db, not .dw")
                out += _unescape(item[1:-1])
            elif ln.op == ".db":
                out.append(self._imm8(item, ln))
            else:
                v = self._range(self.eval(item, ln), -32768, 65535, "word", ln) & 0xFFFF
                out += bytes([v & 0xFF, v >> 8])
        return bytes(out)

    def _data_words(self, ln: Line) -> list[int]:
        raw = self._data_bytes(ln)
        if len(raw) % 2:
            raw += b"\x00"                   # .db pads to a whole word
        return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]

    # ---------------------------------------------------------------- encode
    def _need(self, ln: Line, n: int) -> None:
        if len(ln.operands) != n:
            raise self._err(ln, f"{ln.op} takes {n} operand{'s' if n != 1 else ''}, "
                                f"not {len(ln.operands)}")

    def _relative(self, s: str, ln: Line, bits: int) -> int:
        target = self.eval(s, ln)
        offset = target - (ln.address + 1)
        half = 1 << (bits - 1)
        if not -half <= offset < half:
            raise self._err(ln, f"{ln.op} target is {offset} words away; the "
                                f"limit is {-half} to {half - 1}")
        return offset & ((1 << bits) - 1)

    def _encode(self, ln: Line) -> list[int]:
        op, ops = ln.op, ln.operands
        if op in NO_OPERANDS:
            self._need(ln, 0)
            return [encode(op)]
        if op in RR:
            self._need(ln, 2)
            return [encode(op, d=self._reg(ops[0], ln), r=self._reg(ops[1], ln))]
        if op in REG_ALIASES:
            self._need(ln, 1)
            d = self._reg(ops[0], ln)
            return [encode(REG_ALIASES[op], d=d, r=d)]
        if op in RK or op in ("sbr", "cbr"):
            self._need(ln, 2)
            d = self._reg(ops[0], ln, 16, 31) - 16
            k = self._imm8(ops[1], ln)
            if op == "sbr":
                return [encode("ori", d=d, K=k)]
            if op == "cbr":
                return [encode("andi", d=d, K=~k & 0xFF)]
            return [encode(op, d=d, K=k)]
        if op == "ser":
            self._need(ln, 1)
            return [encode("ldi", d=self._reg(ops[0], ln, 16, 31) - 16, K=0xFF)]
        if op == "muls":
            self._need(ln, 2)
            return [encode(op, d=self._reg(ops[0], ln, 16, 31) - 16,
                           r=self._reg(ops[1], ln, 16, 31) - 16)]
        if op in R3:
            self._need(ln, 2)
            return [encode(op, d=self._reg(ops[0], ln, 16, 23) - 16,
                           r=self._reg(ops[1], ln, 16, 23) - 16)]
        if op == "movw":
            self._need(ln, 2)
            d, r = self._reg_pair(ops[0], ln), self._reg_pair(ops[1], ln)
            if d % 2 or r % 2:
                raise self._err(ln, "movw needs even registers (r0, r2, ... r30)")
            return [encode(op, d=d // 2, r=r // 2)]
        if op in ("adiw", "sbiw"):
            self._need(ln, 2)
            d = self._reg_pair(ops[0], ln)
            if d not in (24, 26, 28, 30):
                raise self._err(ln, f"{op} works only on r24, r26, r28 or r30")
            k = self._range(self.eval(ops[1], ln), 0, 63, "value", ln)
            return [encode(op, d=(d - 24) // 2, K=k)]
        if op in SINGLE_D:
            self._need(ln, 1)
            return [encode(op, d=self._reg(ops[0], ln))]
        if op == "push":
            self._need(ln, 1)
            return [encode(op, r=self._reg(ops[0], ln))]
        if op in SREG_ALIASES:
            self._need(ln, 0)
            name, s = SREG_ALIASES[op]
            return [encode(name, s=s)]
        if op in ("bset", "bclr"):
            self._need(ln, 1)
            return [encode(op, s=self._range(self.eval(ops[0], ln), 0, 7, "bit", ln))]
        if op in BRANCHES:
            self._need(ln, 1)
            name, s = BRANCHES[op]
            return [encode(name, s=s, k=self._relative(ops[0], ln, 7))]
        if op in ("brbs", "brbc"):
            self._need(ln, 2)
            s = self._range(self.eval(ops[0], ln), 0, 7, "bit", ln)
            return [encode(op, s=s, k=self._relative(ops[1], ln, 7))]
        if op in ("rjmp", "rcall"):
            self._need(ln, 1)
            return [encode(op, k=self._relative(ops[0], ln, 12))]
        if op in ("jmp", "call"):
            self._need(ln, 1)
            k = self._range(self.eval(ops[0], ln), 0, FLASH_WORDS - 1, "address", ln)
            return [encode(op, k=k >> 16), k & 0xFFFF]
        if op in AB:
            self._need(ln, 2)
            a = self._range(self.eval(ops[0], ln), 0, 31, "I/O address", ln)
            b = self._range(self.eval(ops[1], ln), 0, 7, "bit", ln)
            return [encode(op, A=a, b=b)]
        if op in ("bld", "bst"):
            self._need(ln, 2)
            return [encode(op, d=self._reg(ops[0], ln),
                           b=self._range(self.eval(ops[1], ln), 0, 7, "bit", ln))]
        if op in ("sbrc", "sbrs"):
            self._need(ln, 2)
            return [encode(op, r=self._reg(ops[0], ln),
                           b=self._range(self.eval(ops[1], ln), 0, 7, "bit", ln))]
        if op == "in":
            self._need(ln, 2)
            return [encode(op, d=self._reg(ops[0], ln),
                           A=self._range(self.eval(ops[1], ln), 0, 63, "I/O address", ln))]
        if op == "out":
            self._need(ln, 2)
            return [encode(op, A=self._range(self.eval(ops[0], ln), 0, 63, "I/O address", ln),
                           r=self._reg(ops[1], ln))]
        if op == "lds":
            self._need(ln, 2)
            k = self._range(self.eval(ops[1], ln), 0, 0xFFFF, "data address", ln)
            return [encode(op, d=self._reg(ops[0], ln)), k]
        if op == "sts":
            self._need(ln, 2)
            k = self._range(self.eval(ops[0], ln), 0, 0xFFFF, "data address", ln)
            return [encode(op, r=self._reg(ops[1], ln)), k]
        if op in ("ld", "ldd"):
            self._need(ln, 2)
            return [self._load_store(ln, "ld", self._reg(ops[0], ln), ops[1])]
        if op in ("st", "std"):
            self._need(ln, 2)
            return [self._load_store(ln, "st", self._reg(ops[1], ln), ops[0])]
        if op == "lpm":
            if not ops:
                return [encode("lpm")]
            self._need(ln, 2)
            p = ops[1].replace(" ", "").upper()
            if p not in ("Z", "Z+"):
                raise self._err(ln, "lpm reads through Z or Z+ only")
            return [encode("lpm_z+" if p == "Z+" else "lpm_z", d=self._reg(ops[0], ln))]
        raise self._err(ln, f"unknown instruction '{op}'")

    def _load_store(self, ln: Line, kind: str, reg: int, ptr: str) -> int:
        p = ptr.replace(" ", "").upper()
        field = "d" if kind == "ld" else "r"
        m = re.fullmatch(r"([YZ])\+(.+)", p)
        if m and m.group(2):
            q = self._range(self.eval(ptr.split("+", 1)[1], ln), 0, 63,
                            "displacement", ln)
            name = ("ldd_" if kind == "ld" else "std_") + m.group(1).lower()
            return encode(name, **{field: reg, "q": q})
        forms = {"X": "_x", "X+": "_x+", "-X": "_-x", "Y": "_y", "Y+": "_y+",
                 "-Y": "_-y", "Z": "_z", "Z+": "_z+", "-Z": "_-z"}
        if p not in forms:
            raise self._err(ln, f"'{ptr}' is not a pointer (X, Y, Z, X+, -X, Y+q ...)")
        base = {"X": 26, "Y": 28, "Z": 30}[p.strip("+-")]
        if p not in ("X", "Y", "Z") and reg in (base, base + 1):
            raise self._err(ln, f"r{reg} is part of the pointer {p.strip('+-')}; "
                                f"{kind} with {p} through it is undefined")
        return encode(kind + forms[p], **{field: reg})


def assemble(source: str, filename: str = "", base: Path | None = None,
             target: str | None = None) -> Program:
    return Assembler(target).assemble(source, filename, base)


def assemble_file(path: str | Path, target: str | None = None) -> Program:
    p = Path(path)
    return assemble(p.read_text(encoding="utf-8"), p.name, p.parent, target)
