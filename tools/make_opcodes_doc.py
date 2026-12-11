"""Generate docs/opcodes.html from atmega328p/reference.py.

Usage:  python tools/make_opcodes_doc.py
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atmega328p.decoder import SPEC_BY_NAME  # noqa: E402
from atmega328p.reference import ENTRIES, GROUPS  # noqa: E402

FLAG_WORDS = {"Z": "zero", "C": "carry", "N": "negative", "V": "overflow",
              "S": "sign", "H": "half carry", "T": "T bit", "I": "interrupt enable"}


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def anchor(syntax: str) -> str:
    word = syntax.split()[0]
    rest = "".join(ch for ch in syntax[len(word):] if ch.isalnum() or ch in "+-")
    rest = rest.replace("+", "plus").replace("-", "minus")
    return f"i-{word}" + (f"-{rest.lower()}" if rest else "")


def group_id(group: str) -> str:
    return "g-" + re.sub(r"[^a-z]+", "-", group.lower()).strip("-")


def flags_text(flags: str) -> str:
    if flags in ("none", ""):
        return "None."
    if flags.startswith("the bit"):
        return f"Only {flags}."
    main, _, extra = flags.partition("(")
    names = [FLAG_WORDS.get(f, f) for f in main.split()]
    text = ", ".join(names)
    if extra:
        text += f" ({extra.rstrip(')')})"
    return text[0].upper() + text[1:] + "."


def encoding(spec_name: str) -> tuple[str, int]:
    spec = SPEC_BY_NAME[spec_name]
    p = spec.pattern
    grouped = " ".join(p[i:i + 4] for i in range(0, 16, 4))
    if spec.words == 2:
        grouped += ", then a second word holding the address"
    return grouped, spec.words


def render() -> str:
    out = []
    w = out.append
    w("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ATmega328P Instruction Reference</title>
<link rel="stylesheet" href="style.css">
</head>
<body>
<a class="skip" href="#groups">Skip to the instruction groups</a>

<h1>ATmega328P Instruction Reference</h1>

<p>Every instruction the ATmega328P runs, grouped by what it does. Each
group starts with a table you can scan quickly, then gives each
instruction its own heading with the details: what it does, its bit
pattern, the flags it changes, how many clock cycles it takes and an
example. Use your screen reader's heading keys to move between
instructions.</p>

<p><em>This page is generated from <code>atmega328p/reference.py</code>,
and the tests check every cycle count here against the emulator.</em></p>

<h2 id="reading">How to Read the Entries</h2>

<ul>
<li><strong>Rd</strong> is the destination register and <strong>Rr</strong>
the source register, r0 to r31 unless the entry says otherwise.</li>
<li><strong>K</strong> is a constant. <strong>k</strong> is a code address,
which the assembler takes as a label.</li>
<li><strong>A</strong> is an I/O address and <strong>b</strong> a bit number
from 0 to 7. <strong>s</strong> is a bit of the status register SREG, and
<strong>q</strong> a displacement from 0 to 63.</li>
<li>The <strong>bit pattern</strong> shows the 16-bit instruction word,
most significant bit first, in groups of four. Letters mark where each
operand's bits go: d for Rd, r for Rr, K for a constant, k for an
address, A, b, s and q as above.</li>
<li>The <strong>flags</strong> are the bits of SREG: carry, zero, negative,
overflow, sign, half carry, the T bit and interrupt enable.</li>
<li><strong>Cycles</strong> are clock cycles. At the Uno's 16 MHz, one
cycle is a sixteenth of a microsecond.</li>
<li>An <strong>alias</strong> is another name for an existing instruction:
<code>clr r16</code> is really <code>eor r16, r16</code>.</li>
</ul>

<h2 id="groups">Instruction Groups</h2>
<ul>""")
    for g in GROUPS:
        count = sum(1 for e in ENTRIES if e.group == g)
        w(f'<li><a href="#{group_id(g)}">{esc(g)}</a>, {count} entries</li>')
    w("</ul>")

    for g in GROUPS:
        entries = [e for e in ENTRIES if e.group == g]
        w(f'\n<h2 id="{group_id(g)}">{esc(g)}</h2>')
        w(f"<table>\n<caption>{esc(g)}: summary</caption>")
        w('<tr><th scope="col">Instruction</th><th scope="col">What it does</th>'
          '<th scope="col">Flags</th><th scope="col">Cycles</th></tr>')
        for e in entries:
            cycles = e.cycles if len(e.cycles) < 12 else e.cycles.split(",")[0] + " or more"
            w(f'<tr><td><a href="#{anchor(e.syntax)}"><code>{esc(e.syntax)}</code></a></td>'
              f"<td>{esc(e.operation)}</td><td>{esc(e.flags)}</td>"
              f"<td>{esc(cycles)}</td></tr>")
        w("</table>")
        for e in entries:
            pattern, words = encoding(e.spec)
            w(f'\n<h3 id="{anchor(e.syntax)}"><code>{esc(e.syntax)}</code></h3>')
            w(f"<p>{esc(e.operation)}</p>")
            w("<ul>")
            if e.alias_of:
                w(f"<li>Alias: assembles as <code>{esc(e.alias_of)}</code>.</li>")
            w(f"<li>Bit pattern: <code>{esc(pattern)}</code>.</li>")
            w(f"<li>Size: {words} word{'s' if words > 1 else ''}, "
              f"{2 * words} bytes.</li>")
            w(f"<li>Flags changed: {esc(flags_text(e.flags))}</li>")
            w(f"<li>Cycles: {esc(e.cycles)}.</li>")
            if e.example:
                w(f"<li>Example: <code>{esc(e.example)}</code></li>")
            w("</ul>")
            if e.notes:
                w(f"<p>{esc(e.notes)}</p>")

    w("""
<nav class="lessons" aria-label="Lessons">
<p><a href="index.html">Back to the list of lessons</a></p>
</nav>

</body>
</html>""")
    return "\n".join(out) + "\n"


def main() -> int:
    (ROOT / "docs" / "opcodes.html").write_text(render(), encoding="utf-8")
    print(f"wrote docs/opcodes.html, {len(ENTRIES)} entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
