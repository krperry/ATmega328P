"""Compile the C test programs in tests/data/c to Intel HEX.

The .hex files are checked in, so the tests run without avr-gcc. Rerun
this after changing a .c file (needs the avr-gcc toolchain, for example
``scoop install avr-gcc``).

Usage:  python tools/build_c_tests.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tests" / "data" / "c"
CFLAGS = ["-mmcu=atmega328p", "-DF_CPU=16000000UL", "-Os", "-Wall", "-Wextra",
          "-std=gnu11"]


def main() -> int:
    if not shutil.which("avr-gcc"):
        print("avr-gcc not found; install the avr-gcc toolchain first.")
        return 2
    version = subprocess.run(["avr-gcc", "--version"], capture_output=True,
                             text=True).stdout.splitlines()[0]
    for c in sorted(SRC.glob("*.c")):
        elf = c.with_suffix(".elf")
        # relative paths: some avr tools misread backslashes in Windows paths
        subprocess.run(["avr-gcc", *CFLAGS, "-o", elf.name, c.name, "-lm"],
                       check=True, cwd=SRC)
        subprocess.run(["avr-objcopy", "-O", "ihex", "-R", ".eeprom", elf.name,
                        c.with_suffix(".hex").name], check=True, cwd=SRC)
        elf.unlink()
        print(f"built {c.with_suffix('.hex').name}")
    (SRC / "TOOLCHAIN.txt").write_text(
        f"Built with: {version}\nFlags: {' '.join(CFLAGS)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
