"""Check tests/data/encodings.txt against GNU avr-as.

The reference file was worked out by hand from the AVR Instruction Set
Manual. This script assembles each line with avr-as (part of the avr-gcc
toolchain) and reports any line where avr-as disagrees, so the file
does not have to be trusted on faith.

Usage:  python tools/check_encodings.py

Lines that use syntax only our assembler knows (register pairs written
r17:r16, X/Y/Z as adiw operands, I/O register names) are translated or
skipped. GNU as uses byte addresses for JMP/CALL and ".+n" byte offsets
for relative jumps, so those are converted.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atmega328p.registers import assembler_symbols  # noqa: E402

SYMBOLS = assembler_symbols()
PAD = 64


def to_gnu(src: str) -> str | None:
    s = src
    s = re.sub(r"\br(\d+):r(\d+)\b", r"r\2", s)              # r25:r24 -> r24
    s = re.sub(r"^(adiw|sbiw) X\b", r"\1 r26", s)
    m = re.match(r"(\w+)\s+PC([+-]\d+)?$", s)                 # relative jumps
    if m:
        k = int(m.group(2) or 0)
        off = 2 * (k - 1)
        return f"{m.group(1)} .{off:+d}"
    m = re.match(r"(jmp|call)\s+(\S+)$", s)
    if m:
        return f"{m.group(1)} {2 * int(m.group(2), 0)}"
    op, _, rest = s.partition(" ")
    for name, value in SYMBOLS.items():                       # I/O names
        if name.startswith(("XL", "XH", "YL", "YH", "ZL", "ZH")):
            continue
        rest = re.sub(rf"\b{name}\b(?![+-]?\d)", str(value), rest, flags=re.I) \
            if not re.fullmatch(r"[XYZ]", name) else rest
    s = f"{op} {rest}".strip()
    return s


def main() -> int:
    if not shutil.which("avr-as"):
        print("avr-as not found; install the avr-gcc toolchain first.")
        return 2
    lines = []
    for line in (ROOT / "tests" / "data" / "encodings.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            src, words = (p.strip() for p in line.split("|"))
            lines.append((src, [int(w, 16) for w in words.split()]))
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for src, want in lines:
            gnu = to_gnu(src)
            # 64 words of padding so a backward jump stays above address 0;
            # linking resolves the relative jumps that avr-as leaves blank.
            (t / "a.s").write_text(f".rept {PAD}\nnop\n.endr\n{gnu}\n")
            # relative names: avr-as reads backslashes in paths as escapes
            r = subprocess.run(["avr-gcc", "-mmcu=atmega328p", "-nostdlib",
                                "-nostartfiles", "-o", "a.elf", "a.s"],
                               capture_output=True, text=True, cwd=t)
            if r.returncode:
                bad += 1
                print(f"FAIL  {src:<26} avr-gcc: {r.stderr.strip().splitlines()[-1]}")
                continue
            subprocess.run(["avr-objcopy", "-O", "binary", "-j", ".text",
                            "a.elf", "a.bin"], check=True, cwd=t)
            raw = (t / "a.bin").read_bytes()[2 * PAD:]
            got = [raw[i] | raw[i + 1] << 8 for i in range(0, len(raw), 2)]
            if got != want:
                bad += 1
                print(f"DIFF  {src:<26} file {' '.join(f'{w:04X}' for w in want)}  "
                      f"avr-as {' '.join(f'{w:04X}' for w in got)}  ({gnu})")
    print(f"{len(lines)} lines checked, {bad} differences.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
