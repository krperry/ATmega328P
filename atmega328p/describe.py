"""Plain-language descriptions for accessible output.

Accessible mode is designed to read well with a screen reader:

* one fact per line, as full sentences;
* no bracketed dumps or packed hex strings;
* flash addresses read as "word hex 0034" and data addresses as
  "data hex 0100", so the two address spaces are never confused;
* byte values read as "hex 3F, 63";
* SREG reads as named flags, not a bit string;
* runs of zero registers or bytes are summarised;
* trace output says what each instruction does and what changed.
"""

from __future__ import annotations

from . import decoder
from .registers import IO_OFFSET, NAME_AT, PIN_NOTES, RAMEND, SRAM_START, VECTORS

FLAG_NAMES = ["carry", "zero", "negative", "overflow", "sign", "half carry",
              "T bit", "interrupt enable"]

BRANCH_TEXT = {
    "breq": "the zero flag is set, meaning equal",
    "brne": "the zero flag is clear, meaning not equal",
    "brcs": "the carry flag is set, meaning lower when unsigned",
    "brcc": "the carry flag is clear, meaning same or higher when unsigned",
    "brmi": "the negative flag is set",
    "brpl": "the negative flag is clear",
    "brvs": "the overflow flag is set",
    "brvc": "the overflow flag is clear",
    "brlt": "less than, signed",
    "brge": "greater than or equal, signed",
    "brhs": "the half carry flag is set",
    "brhc": "the half carry flag is clear",
    "brts": "the T bit is set",
    "brtc": "the T bit is clear",
    "brie": "interrupts are enabled",
    "brid": "interrupts are disabled",
}

STOP_REASONS = {
    "halted": "the program jumped to itself and nothing can interrupt it",
    "break": "a BREAK instruction",
    "sleep": "the chip went to sleep and nothing can wake it",
    "breakpoint": "breakpoint reached",
    "watchpoint": "a watched data address was written",
    "cycle limit": "the time or cycle limit was reached",
}


def hexword(addr: int) -> str:
    return f"word hex {addr:04X}"


def hexdata(addr: int) -> str:
    name = NAME_AT.get(addr)
    return name if name else f"data hex {addr:04X}"


def byte(value: int) -> str:
    return f"hex {value:02X}, {value}"


def io_name(io_addr: int) -> str:
    return hexdata(io_addr + IO_OFFSET)


def target_text(addr: int, labels: dict[int, str] | None) -> str:
    label = labels.get(addr) if labels else None
    return f"{hexword(addr)}, label {label}" if label else hexword(addr)


def flags_text(sreg: int) -> str:
    names = [FLAG_NAMES[i] for i in range(8) if sreg >> i & 1]
    if not names:
        return "No flags are set."
    return "Flags set: " + ", ".join(names) + "."


def _ptr(ptr: int) -> str:
    return "XYZ"[(ptr - 26) // 2]


def _pair(low: int) -> str:
    return f"r{low + 1} and r{low}"


def action_text(flash, addr: int, labels: dict[int, str] | None = None) -> str:
    """One sentence saying what the instruction at ``addr`` does."""
    word = flash[addr % len(flash)]
    d = decoder.decode(word)
    if d is None:
        return f"An undefined instruction word, hex {word:04X}."
    spec, a = d
    m = decoder.mnemonic(word)
    k = spec.kind
    n = len(flash)
    if m == "lsl":
        return f"Shift r{a[0]} left one bit."
    if m == "rol":
        return f"Rotate r{a[0]} left through the carry."
    if m == "tst":
        return f"Test r{a[0]} for zero or negative."
    if m == "clr":
        return f"Clear r{a[0]} to zero."
    rr = {
        "add": "Add r{r} to r{d}.", "adc": "Add r{r} and the carry to r{d}.",
        "sub": "Subtract r{r} from r{d}.",
        "sbc": "Subtract r{r} and the carry from r{d}.",
        "and": "AND r{d} with r{r}.", "or": "OR r{d} with r{r}.",
        "eor": "Exclusive-OR r{d} with r{r}.", "mov": "Copy r{r} into r{d}.",
        "cp": "Compare r{d} with r{r}.",
        "cpc": "Compare r{d} with r{r}, including the carry.",
        "cpse": "Skip the next instruction if r{d} equals r{r}.",
        "mul": "Multiply r{d} by r{r}, unsigned. The result goes in r1 and r0.",
        "muls": "Multiply r{d} by r{r}, signed. The result goes in r1 and r0.",
        "mulsu": "Multiply signed r{d} by unsigned r{r}. The result goes in r1 and r0.",
        "fmul": "Fractional multiply r{d} by r{r}, unsigned, into r1 and r0.",
        "fmuls": "Fractional multiply r{d} by r{r}, signed, into r1 and r0.",
        "fmulsu": "Fractional multiply signed r{d} by unsigned r{r}, into r1 and r0.",
    }
    if m in rr:
        return rr[m].format(d=a[0], r=a[1])
    rk = {"ldi": "Load {k} into r{d}.", "cpi": "Compare r{d} with {k}.",
          "subi": "Subtract {k} from r{d}.",
          "sbci": "Subtract {k} and the carry from r{d}.",
          "ori": "OR r{d} with {k}.", "andi": "AND r{d} with {k}."}
    if m in rk:
        return rk[m].format(d=a[0], k=byte(a[1]))
    if m == "movw":
        return f"Copy the register pair {_pair(a[1])} into {_pair(a[0])}."
    if m == "adiw":
        return f"Add {a[1]} to the register pair {_pair(a[0])}."
    if m == "sbiw":
        return f"Subtract {a[1]} from the register pair {_pair(a[0])}."
    single = {"com": "Complement every bit of r{0}.",
              "neg": "Negate r{0}, two's complement.",
              "swap": "Swap the two halves of r{0}.", "inc": "Add 1 to r{0}.",
              "dec": "Subtract 1 from r{0}.",
              "asr": "Shift r{0} right one bit, keeping the sign bit.",
              "lsr": "Shift r{0} right one bit.",
              "ror": "Rotate r{0} right through the carry.",
              "pop": "Pop a byte from the stack into r{0}.",
              "push": "Push r{0} onto the stack."}
    if m in single:
        return single[m].format(a[0])
    if spec.name == "bset":
        if a[0] == 7:
            return "Set the interrupt enable flag, allowing interrupts."
        return f"Set the {FLAG_NAMES[a[0]]} flag."
    if spec.name == "bclr":
        if a[0] == 7:
            return "Clear the interrupt enable flag, blocking interrupts."
        return f"Clear the {FLAG_NAMES[a[0]]} flag."
    if k == "br":
        return f"If {BRANCH_TEXT[m]}, jump to {target_text((addr + 1 + a[1]) % n, labels)}."
    if m == "rjmp":
        return f"Jump to {target_text((addr + 1 + a[0]) % n, labels)}."
    if m == "rcall":
        return f"Call the subroutine at {target_text((addr + 1 + a[0]) % n, labels)}."
    if k == "jmp":
        t = ((a[0] << 16) | flash[(addr + 1) % n]) % n
        verb = "Jump to" if m == "jmp" else "Call the subroutine at"
        return f"{verb} {target_text(t, labels)}."
    fixed = {"nop": "Do nothing.", "ijmp": "Jump to the word address in Z.",
             "icall": "Call the subroutine at the word address in Z.",
             "ret": "Return from a subroutine.",
             "reti": "Return from an interrupt and enable interrupts again.",
             "sleep": "Sleep until an interrupt, if sleep is enabled in SMCR.",
             "break": "Stop here. BREAK is for debuggers.",
             "wdr": "Reset the watchdog timer.",
             "spm": "Write program memory, which this emulator ignores.",
             "lpm": "Load r0 from program memory at the byte address in Z."}
    if spec.name in fixed:
        return fixed[spec.name]
    if k == "ab" and m == "sbi" and io_name(a[0]).startswith("PIN"):
        port = io_name(a[0])[3]
        return (f"Toggle bit {a[1]} of PORT{port}. Writing 1 to a PIN register "
                "flips the matching PORT bit.")
    if k == "ab":
        reg = io_name(a[0])
        return {"sbi": f"Set bit {a[1]} of {reg}.",
                "cbi": f"Clear bit {a[1]} of {reg}.",
                "sbis": f"Skip the next instruction if bit {a[1]} of {reg} is set.",
                "sbic": f"Skip the next instruction if bit {a[1]} of {reg} is clear."}[m]
    if m == "bld":
        return f"Copy the T bit into bit {a[1]} of r{a[0]}."
    if m == "bst":
        return f"Copy bit {a[1]} of r{a[0]} into the T bit."
    if m == "sbrc":
        return f"Skip the next instruction if bit {a[1]} of r{a[0]} is clear."
    if m == "sbrs":
        return f"Skip the next instruction if bit {a[1]} of r{a[0]} is set."
    if m == "in":
        return f"Read {io_name(a[1])} into r{a[0]}."
    if m == "out":
        return f"Write r{a[1]} to {io_name(a[0])}."
    if m == "lds":
        return f"Load r{a[0]} from {hexdata(flash[(addr + 1) % n])}."
    if m == "sts":
        return f"Store r{a[0]} to {hexdata(flash[(addr + 1) % n])}."
    if spec.name.startswith("lpm"):
        then = ", then add 1 to Z" if a[1] else ""
        return f"Load r{a[0]} from program memory at the byte address in Z{then}."
    if k in ("ldz", "ldy", "lddz", "lddy"):
        q = f" plus {a[2]}" if a[2] else ""
        return f"Load r{a[0]} from the data address in {_ptr(a[1])}{q}."
    if k in ("stz", "sty", "stdz", "stdy"):
        q = f" plus {a[2]}" if a[2] else ""
        return f"Store r{a[0]} to the data address in {_ptr(a[1])}{q}."
    if k in ("ld", "st"):
        p = _ptr(a[1])
        verb = f"Load r{a[0]} from" if k == "ld" else f"Store r{a[0]} to"
        if a[2] == 1:
            return f"{verb} the data address in {p}, then add 1 to {p}."
        if a[2] == 2:
            return f"Subtract 1 from {p}, then {verb.lower()} the data address in {p}."
        return f"{verb} the data address in {p}."
    return f"{m}."


def instruction_text(flash, addr: int, labels: dict[int, str] | None = None) -> str:
    text, _ = decoder.disassemble(flash, addr, labels)
    return f"{text}. {action_text(flash, addr, labels)}"


# ------------------------------------------------------------------ state
def register_lines(cpu) -> list[str]:
    nonzero = [f"r{i} is {byte(cpu.data[i])}" for i in range(32) if cpu.data[i]]
    if not nonzero:
        return ["All 32 registers are zero."]
    lines = ["Registers that are not zero:"]
    lines += [s + "." for s in nonzero]
    lines.append(f"The other {32 - len(nonzero)} registers are zero.")
    return lines


def state_lines(cpu, labels: dict[int, str] | None = None) -> list[str]:
    lines = [f"Program counter: {target_text(cpu.pc, labels)}.",
             f"Stack pointer: data hex {cpu.sp:04X}.",
             flags_text(cpu.sreg)]
    lines += register_lines(cpu)
    lines.append(f"X is hex {cpu.x:04X}, Y is hex {cpu.y:04X}, Z is hex {cpu.z:04X}.")
    lines.append(f"Time: {cpu.cycles} cycles, {cpu.elapsed * 1000:.3f} milliseconds "
                 f"at {cpu.clock_hz / 1e6:g} megahertz.")
    return lines


def ram_lines(cpu, start: int = SRAM_START, count: int = 64) -> list[str]:
    end = min(start + count, RAMEND + 1)
    lines = []
    run_start = None

    def close_run(a: int) -> None:
        n = a - run_start
        if n == 1:
            lines.append(f"data hex {run_start:04X} is zero.")
        else:
            lines.append(f"data hex {run_start:04X} to {a - 1:04X}, {n} bytes, are zero.")

    for a in range(start, end):
        v = cpu.data[a]
        if v == 0:
            if run_start is None:
                run_start = a
            continue
        if run_start is not None:
            close_run(a)
            run_start = None
        lines.append(f"data hex {a:04X} is {byte(v)}.")
    if run_start is not None:
        close_run(end)
    return lines


def io_lines(cpu, show_all: bool = False) -> list[str]:
    lines = []
    for addr in sorted(NAME_AT):
        if addr in (0x5D, 0x5E, 0x5F):
            continue
        v = cpu.peek(addr)
        if v or show_all:
            lines.append(f"{NAME_AT[addr]} is {byte(v)}.")
    return lines or ["All I/O registers are zero."]


def summary_lines(cpu, reason: str, labels: dict[int, str] | None = None) -> list[str]:
    lines = [f"Stopped: {STOP_REASONS.get(reason, reason)}.",
             f"Ran {cpu.instructions} instructions."]
    lines += state_lines(cpu, labels)
    ram = ram_lines(cpu, SRAM_START, RAMEND + 1 - SRAM_START)
    used = [line for line in ram if line.startswith("data")]
    if used:
        lines.append("SRAM bytes that are not zero:")
        lines += ram
    else:
        lines.append("All SRAM is zero.")
    return lines


def pin_text(port: str, pin: int) -> str:
    note = PIN_NOTES.get((port, pin))
    return f"P{port}{pin}" + (f", {note}" if note else "")


# ----------------------------------------------------------------- stepping
class StepNarrator:
    """Runs one step and says what happened, in sentences."""

    def __init__(self, say, labels: dict[int, str] | None = None,
                 before=None, after=None):
        self.say = say
        self.labels = labels or {}
        self.count = 0
        # Called around each step, so chip output (serial lines, pin
        # changes) can be held back and read after the step it came from.
        self.before = before
        self.after = after

    def step(self, cpu) -> None:
        if self.before:
            self.before()
        try:
            self._step(cpu)
        finally:
            if self.after:
                self.after()

    def _step(self, cpu) -> None:
        self.count += 1
        before = bytes(cpu.data)
        addr = cpu.pc
        size = decoder.instruction_words(cpu.flash[addr])
        instr = instruction_text(cpu.flash, addr, self.labels)
        cpu.last_irq = None
        cpu.step()
        if cpu.last_irq is not None:          # an interrupt, not the instruction
            name = VECTORS[cpu.last_irq][0]
            self.say(f"Step {self.count}: interrupt {name} taken. The return address, "
                     f"{target_text(addr, self.labels)}, was pushed, interrupts were "
                     f"disabled, and the CPU jumped to the vector at {hexword(cpu.pc)}.")
            return
        changes = self.changes(before, cpu)
        if cpu.idle_skipped:
            changes.append(f"waited {cpu.idle_skipped} cycles for an interrupt")
            cpu.idle_skipped = 0
        if cpu.pc != (addr + size) % len(cpu.flash):
            changes.append(f"jumped to {target_text(cpu.pc, self.labels)}")
        if cpu.halted:
            why = STOP_REASONS.get(cpu.stop_reason, cpu.stop_reason)
            changes.append(f"stopped, because {why}")
        if not changes:
            note = _temp_note(cpu.flash, addr)
            if note:
                changes.append(note)
        result = "; ".join(changes) if changes else "nothing changed"
        self.say(f"Step {self.count}, at {hexword(addr)}: {instr} Result: {result}.")

    @staticmethod
    def changes(before: bytes, cpu) -> list[str]:
        after = cpu.data
        out = []
        for i in range(32):
            if before[i] != after[i]:
                out.append(f"r{i} became {byte(after[i])}")
        if before[0x5F] != after[0x5F]:
            on = [FLAG_NAMES[i] for i in range(8)
                  if after[0x5F] >> i & 1 and not before[0x5F] >> i & 1]
            off = [FLAG_NAMES[i] for i in range(8)
                   if before[0x5F] >> i & 1 and not after[0x5F] >> i & 1]
            if on:
                out.append(", ".join(on) + " set")
            if off:
                out.append(", ".join(off) + " cleared")
        if before[0x5D:0x5F] != after[0x5D:0x5F]:
            out.append(f"stack pointer became data hex {cpu.sp:04X}")
        for a in range(0x20, 0x100):
            if a in (0x5D, 0x5E, 0x5F):
                continue
            if before[a] != after[a]:
                out.append(f"{hexdata(a)} became {byte(after[a])}")
        ram = [a for a in range(0x100, len(after)) if before[a] != after[a]]
        for a in ram[:4]:
            out.append(f"data hex {a:04X} became {byte(after[a])}")
        if len(ram) > 4:
            out.append(f"and {len(ram) - 4} more SRAM bytes changed")
        return out


def _temp_note(flash, addr: int) -> str | None:
    """A write to a 16-bit timer register's high byte only fills TEMP."""
    word = flash[addr]
    d = decoder.decode(word)
    if d and d[0].name == "sts":
        name = NAME_AT.get(flash[(addr + 1) % len(flash)], "")
        if name.startswith(("TCNT1", "OCR1", "ICR1")) and name.endswith("H"):
            return ("the high byte is held in the TEMP register until the low "
                    "byte is written")
    return None
