"""Command-line front end: assemble, disassemble, run, trace and debug."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import sys
from pathlib import Path

from . import decoder, describe, intelhex
from .assembler import AsmError, Program, assemble_file
from .board import Board
from .cpu import ATmega328P, CPUError
from .intelhex import HexError
from .registers import CLOCK_HZ, FLASH_WORDS, SRAM_START, UNO_BOOTLOADER_BYTE

ACCESSIBLE_ENV = "ATMEGA328P_ACCESSIBLE"


def is_accessible(args) -> bool:
    if getattr(args, "accessible", False):
        return True
    return os.environ.get(ACCESSIBLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def say(lines, stream=None) -> None:
    stream = stream or sys.stdout
    if isinstance(lines, str):
        lines = [lines]
    for line in lines:
        print(line, file=stream)


# --------------------------------------------------------------------- loading
class Loaded:
    """A program ready to put in flash: words, EEPROM bytes, labels."""

    def __init__(self, flash: dict[int, int], eeprom: dict[int, int],
                 program: Program | None):
        self.flash = flash
        self.eeprom = eeprom
        self.program = program
        self.labels = program.code_labels() if program else {}
        self.symbols = ({n: a for n, (seg, a) in program.labels.items() if seg == "cseg"}
                        if program else {})

    @property
    def end_word(self) -> int:
        return max(self.flash) + 1 if self.flash else 0


def _cells_to_words(cells: dict[int, int]) -> dict[int, int]:
    words: dict[int, int] = {}
    for a, b in cells.items():
        w = words.get(a >> 1, 0xFFFF)
        words[a >> 1] = ((w & 0x00FF) | (b << 8)) if a & 1 else ((w & 0xFF00) | b)
    return words


def load_program(path: str, target: str | None = None) -> Loaded:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in (".hex", ".ihex", ".ihx"):
        return Loaded(_cells_to_words(intelhex.parse(p.read_text())), {}, None)
    if suffix in (".bin", ".rom"):
        return Loaded(_cells_to_words(dict(enumerate(p.read_bytes()))), {}, None)
    if suffix == ".elf":
        raise OSError(f"{p.name}: ELF files are not supported; convert it with "
                      f"avr-objcopy -O ihex {p.name} {p.stem}.hex")
    prog = assemble_file(p, target)
    return Loaded(dict(prog.flash), dict(prog.eeprom), prog)


class Console:
    """Character output from the chip.

    In accessible mode output is line-buffered and each line is announced
    as "Output: ..." so it never interleaves with other messages.
    """

    def __init__(self, stream=None, accessible: bool = False):
        self.stream = stream or sys.stdout
        self.accessible = accessible
        self.text = ""
        self.pending = ""
        self.holding = False
        self.held: list[str] = []

    def hold(self) -> None:
        """Keep whole lines back (during a narrated step) until release()."""
        self.holding = True

    def release(self) -> None:
        self.holding = False
        for line in self.held:
            self.stream.write(line)
        self.held.clear()
        self.stream.flush()

    def _line(self, text: str) -> None:
        if self.holding:
            self.held.append(text)
        else:
            self.stream.write(text)

    def write(self, value: int) -> None:
        ch = chr(value)
        self.text += ch
        if not self.accessible:
            self.stream.write(ch)
            self.stream.flush()
        elif ch == "\n":
            self.flush()
        elif ch != "\r":
            self.pending += ch

    def message(self, line: str) -> None:
        """Print a line of our own (such as a pin change) between chip output."""
        if self.accessible:
            self.flush()
        elif self.text and not self.text.endswith("\n"):
            self.stream.write("\n")
            self.text += "\n"
        self._line(line + "\n")
        self.stream.flush()

    def flush(self) -> None:
        if self.accessible:
            if self.pending:
                self._line(f"Output: {self.pending}\n")
            self.pending = ""
        elif self.text and not self.text.endswith("\n"):
            self.stream.write("\n")
            self.text += "\n"
        self.stream.flush()


PIN_RE = re.compile(r"P([BCD])([0-7])$", re.I)


def parse_pin(name: str) -> tuple[str, int]:
    m = PIN_RE.match(name.strip())
    if not m:
        raise ValueError(f"'{name}' is not a pin name such as PB5 or PD2")
    return m.group(1).upper(), int(m.group(2))


def pin_event_text(port: str, bit: int, level: int, cpu, accessible: bool) -> str:
    if accessible:
        name = describe.pin_text(port, bit)
        sep = ", " if "," in name else " "
        return (f"Pin {name}{sep}went {'high' if level else 'low'} "
                f"at {cpu.elapsed:.6f} seconds.")
    note = " (LED)" if (port, bit) == ("B", 5) else ""
    return f"[{cpu.elapsed:12.6f} s] P{port}{bit}{note} -> {'high' if level else 'low'}"


def parse_adc(spec: str) -> tuple[int, float]:
    """'A0=2.5', '0=2.5' or 'ADC0=2.5' -> (0, 2.5)."""
    name, sep, volts = spec.partition("=")
    if not sep:
        raise ValueError(f"expected CHANNEL=VOLTS, such as A0=2.5, not {spec!r}")
    name = name.strip().upper().removeprefix("ADC").removeprefix("A")
    try:
        channel, value = int(name), float(volts)
    except ValueError:
        raise ValueError(f"expected CHANNEL=VOLTS, such as A0=2.5, not {spec!r}") from None
    if not 0 <= channel < 8:
        raise ValueError("ADC channel must be 0 to 7")
    return channel, value


def make_board(loaded: Loaded, args) -> tuple[Board, Console]:
    board = Board(clock_hz=getattr(args, "clock", CLOCK_HZ))
    cpu = board.cpu
    for a, w in loaded.flash.items():
        cpu.flash[a] = w
    eeprom_file = getattr(args, "eeprom", None)
    if eeprom_file and Path(eeprom_file).exists():
        load_eeprom(cpu, Path(eeprom_file))
    else:
        for a, b in loaded.eeprom.items():
            cpu.eeprom[a] = b
    acc = is_accessible(args)
    console = Console(accessible=acc)
    board.usart.on_transmit = console.write
    if getattr(args, "debug_console", False):
        cpu.on_debug_write = console.write
    if getattr(args, "pins", False):
        board.gpio.on_output = lambda port, bit, level, c: console.message(
            pin_event_text(port, bit, level, c, acc))
    for spec in getattr(args, "adc", None) or []:
        board.adc.set_voltage(*parse_adc(spec))
    cpu.on_reset = lambda cause, c: console.message(
        f"The chip was reset by the {cause} at {c.elapsed:.6f} seconds." if acc
        else f"[{c.elapsed:12.6f} s] {cause} reset")
    for spec in getattr(args, "pin", None) or []:
        name, _, value = spec.partition("=")
        port, bit = parse_pin(name)
        board.gpio.set_input(port, bit, int(value, 0) if value else 1)
    text = getattr(args, "input", None)
    if text:
        board.usart.feed(text.encode("latin-1").decode("unicode_escape").encode("latin-1"))
    infile = getattr(args, "input_file", None)
    if infile:
        board.usart.feed(Path(infile).read_bytes())
    return board, console


def load_eeprom(cpu, path: Path) -> None:
    if path.suffix.lower() in (".eep", ".hex"):
        cells = intelhex.parse(path.read_text())
    else:
        cells = dict(enumerate(path.read_bytes()))
    for a, b in cells.items():
        if a < len(cpu.eeprom):
            cpu.eeprom[a] = b


def save_eeprom(cpu, path: Path) -> None:
    if path.suffix.lower() in (".eep", ".hex"):
        path.write_text(intelhex.dump(bytes(cpu.eeprom)))
    else:
        path.write_bytes(bytes(cpu.eeprom))


# -------------------------------------------------------------------- display
def sreg_text(sreg: int) -> str:
    return "".join(ch if sreg >> (7 - i) & 1 else "-" for i, ch in enumerate("ITHSVNZC"))


def fmt_state(cpu: ATmega328P) -> str:
    lines = [f"PC={cpu.pc:04X}  SP={cpu.sp:04X}  SREG={sreg_text(cpu.sreg)}  "
             f"X={cpu.x:04X} Y={cpu.y:04X} Z={cpu.z:04X}  cycles={cpu.cycles}"]
    for base in range(0, 32, 8):
        regs = " ".join(f"{cpu.data[base + i]:02X}" for i in range(8))
        lines.append(f"R{base:02d}-R{base + 7:02d}: {regs}")
    return "\n".join(lines)


def trace_line(cpu: ATmega328P, labels=None) -> None:
    text, size = decoder.disassemble(cpu.flash, cpu.pc, labels)
    raw = " ".join(f"{cpu.flash[(cpu.pc + i) % FLASH_WORDS]:04X}" for i in range(size))
    print(f"{cpu.pc:04X}  {raw:<9}  {text:<28} SREG={sreg_text(cpu.sreg)} SP={cpu.sp:04X}",
          file=sys.stderr)


def dump_ram(cpu: ATmega328P, start: int = SRAM_START, count: int | None = None) -> str:
    """Hex dump; with no count, only the 16-byte rows that are not all zero."""
    end = min(start + count, len(cpu.data)) if count else len(cpu.data)
    out = []
    for row in range(start - start % 16, end, 16):
        chunk = [cpu.peek(a) if a < len(cpu.data) else 0 for a in range(row, row + 16)]
        if count or any(chunk):
            out.append(f"  {row:04X}: " + " ".join(f"{b:02X}" for b in chunk))
    return "\n".join(out) or "  (all zero)"


def summary(cpu: ATmega328P, reason: str) -> str:
    return "\n".join([
        f"-- stopped: {reason} after {cpu.cycles} cycles "
        f"({cpu.elapsed * 1000:.3f} ms at {cpu.clock_hz / 1e6:g} MHz), "
        f"{cpu.instructions} instructions",
        fmt_state(cpu),
        "SRAM (rows that are not zero):",
        dump_ram(cpu),
    ])


# ------------------------------------------------------------------- commands
def cmd_asm(args) -> int:
    acc = is_accessible(args)
    src = Path(args.source)
    prog = assemble_file(src, args.target)
    fmt = args.format
    out = Path(args.output) if args.output else src.with_suffix("." + fmt)
    if fmt == "hex":
        out.write_text(prog.hex())
    else:
        out.write_bytes(prog.binary())
    size = prog.end_byte
    msgs = [f"Assembled {src.name}: {size} bytes of flash written to {out}." if acc
            else f"wrote {size} bytes of flash to {out}"]
    if prog.eeprom:
        eep = out.with_suffix(".eep")
        eep.write_text(prog.eeprom_hex())
        msgs.append(f"EEPROM data, {len(prog.eeprom)} bytes, written to {eep}." if acc
                    else f"wrote {len(prog.eeprom)} bytes of EEPROM data to {eep}")
    if size > UNO_BOOTLOADER_BYTE and args.target != "uno":
        msgs.append(f"Warning: the program runs past byte hex {UNO_BOOTLOADER_BYTE:04X}, "
                    "where the Uno bootloader lives.")
    say(msgs)
    if args.listing and acc:
        say("Listing. Each line gives the source line number, word address, "
            "words and source.")
        for ln in prog.lines:
            code = " ".join(ln.text.split(";")[0].split())
            if ln.words:
                hexes = " ".join(f"{w:04X}" for w in ln.words)
                say(f"Line {ln.number}, {describe.hexword(ln.address)}, words {hexes}: {code}")
            elif ln.label:
                where = (describe.hexword(ln.address) if ln.segment == "cseg"
                         else f"{ln.segment} address hex {ln.address:04X}")
                say(f"Line {ln.number}: label {ln.label} at {where}.")
        say("Symbols.")
        for name, value in prog.symbol_table():
            say(f"{name} is hex {value:04X}, decimal {value}.")
    elif args.listing:
        print(prog.listing())
        print("\nSymbols:")
        for name, value in prog.symbol_table():
            print(f"  {name:<20} 0x{value:04X}")
    return 0


def cmd_disasm(args) -> int:
    acc = is_accessible(args)
    loaded = load_program(args.program)
    flash = [0xFFFF] * FLASH_WORDS
    for a, w in loaded.flash.items():
        flash[a] = w
    addr = int(args.start, 16) if args.start else 0
    end = loaded.end_word if args.count is None else FLASH_WORDS
    shown = 0
    while addr < end and (args.count is None or shown < args.count):
        text, size = decoder.disassemble(flash, addr, loaded.labels)
        raw = " ".join(f"{flash[addr + i]:04X}" for i in range(size))
        label = loaded.labels.get(addr)
        if acc:
            where = describe.hexword(addr) + (f", label {label}" if label else "")
            say(f"{where}, words {raw}: {describe.instruction_text(flash, addr, loaded.labels)}")
        else:
            if label:
                print(f"{label}:")
            print(f"{addr:04X}  {raw:<9}  {text}")
        addr += size
        shown += 1
    return 0


def cmd_run(args) -> int:
    acc = is_accessible(args)
    loaded = load_program(args.program)
    board, console = make_board(loaded, args)
    cpu = board.cpu
    try:
        if acc and args.trace:
            narrator = describe.StepNarrator(lambda s: say(s, sys.stderr), loaded.labels,
                                             console.hold, console.release)
            start = cpu.cycles
            while not cpu.halted and cpu.cycles - start < args.max_cycles:
                narrator.step(cpu)
            reason = cpu.stop_reason if cpu.halted else "cycle limit"
        else:
            trace = (lambda c: trace_line(c, loaded.labels)) if args.trace else None
            reason = cpu.run(max_cycles=args.max_cycles, trace=trace)
    finally:
        console.flush()
        if args.eeprom:
            save_eeprom(cpu, Path(args.eeprom))
    if not args.quiet:
        if acc:
            say(describe.summary_lines(cpu, reason, loaded.labels), sys.stderr)
            say(board_lines(board, True), sys.stderr)
        else:
            print(summary(cpu, reason), file=sys.stderr)
            say(board_lines(board, False), sys.stderr)
    return 0


def board_lines(board: Board, acc: bool) -> list[str]:
    """Peripheral facts for the end-of-run summary."""
    lines = []
    u = board.usart
    if u.sent:
        if acc:
            lines.append(f"Serial port sent {len(u.sent)} bytes at {u.baud_used:.0f} baud.")
        else:
            lines.append(f"serial: {len(u.sent)} bytes sent at {u.baud_used:.0f} baud")
    if u.rx_queue:
        lines.append(f"{len(u.rx_queue)} bytes of serial input were never read."
                     if acc else f"serial: {len(u.rx_queue)} input bytes unread")
    outs = []
    for port in "BCD":
        for bit in range(8 if port != "C" else 7):
            if board.gpio.is_output(port, bit):
                outs.append((port, bit, board.gpio.level(port, bit)))
    if outs:
        if acc:
            lines.append("Output pins: " + ", ".join(
                f"P{p}{b} {'high' if v else 'low'}" for p, b, v in outs) + ".")
        else:
            lines.append("outputs: " + " ".join(f"P{p}{b}={v}" for p, b, v in outs))
    lines += board.pwm_lines(acc)
    resets = board.cpu.resets
    if resets:
        times = "once" if len(resets) == 1 else f"{len(resets)} times"
        lines.append(f"The watchdog reset the chip {times}." if acc
                     else f"resets: {len(resets)} by the watchdog")
    if board.adc.conversions:
        n = board.adc.conversions
        lines.append(f"{n} ADC conversion{'s' if n != 1 else ''}." if acc
                     else f"adc: {board.adc.conversions} conversions")
    if board.eeprom.writes:
        lines.append(f"{board.eeprom.writes} EEPROM writes." if acc
                     else f"eeprom: {board.eeprom.writes} writes")
    return lines


DEBUG_HELP = """commands:
  s [n]          step n instructions (default 1)
  n              step over a call       fin  run until this function returns
  c              continue until breakpoint, watchpoint or stop
  b <addr|label> toggle a breakpoint    bl   list breakpoints
  w <data addr>  toggle a watchpoint on writes to a data address
  r              registers              m [addr] [n]  data memory (hex addr)
  io [all]       I/O registers          e [addr] [n]  EEPROM
  u [addr] [n]   disassemble            reset         reset the CPU
  pin [Pxn [0|1|float]]  show pins, or drive an input pin
  send <text>    queue serial input (\\n for newline)
  irq            interrupts enabled or pending   timers  timers and watchdog
  adc [A0 2.5]   show the ADC, or set an analog input voltage
  q              quit
Addresses are hex. Code addresses are word addresses."""

DEBUG_HELP_ACCESSIBLE = [
    "Debugger commands. Addresses are hex. Code addresses are word addresses.",
    "s, optionally followed by a count: step one or more instructions.",
    "n: step over a call.",
    "fin: run until the current function returns.",
    "c: continue until a breakpoint, a watchpoint or a stop.",
    "b followed by an address or label: set or clear a breakpoint.",
    "bl: list breakpoints.",
    "w followed by a data address: set or clear a watchpoint on writes.",
    "r: describe the registers.",
    "m, optionally followed by a data address and a count: describe data memory.",
    "io: describe I/O registers that are not zero. io all includes the rest.",
    "e, optionally followed by an address and a count: describe EEPROM.",
    "u, optionally followed by an address and a count: disassemble.",
    "reset: reset the CPU.",
    "pin: describe the ports. pin followed by a name such as PD2: describe "
    "that pin. Add 0, 1 or float to drive it as an input.",
    "send followed by text: queue serial input. Write backslash n for a new line.",
    "irq: describe interrupts that are enabled or have their flag set.",
    "timers: describe running timers, PWM outputs and the watchdog.",
    "adc: describe the ADC. adc followed by a channel and volts, such as "
    "adc A0 2.5, sets an analog input.",
    "q: quit.",
]


class Debugger:
    def __init__(self, cpu: ATmega328P, loaded: Loaded, args, console):
        self.cpu = cpu
        self.loaded = loaded
        self.args = args
        self.console = console
        self.acc = is_accessible(args)
        self.labels = loaded.labels
        self.symbols = {k.upper(): v for k, v in loaded.symbols.items()}
        self.breaks: set[int] = set()
        self.narrator = describe.StepNarrator(
            say, self.labels, console.hold if console else None,
            console.release if console else None)

    # ------------------------------------------------------------- helpers
    def addr_of(self, token: str) -> int:
        t = token.upper()
        return self.symbols[t] if t in self.symbols else int(token, 16)

    def show_state(self) -> None:
        if self.acc:
            say(describe.state_lines(self.cpu, self.labels))
        else:
            print(fmt_state(self.cpu))

    def show_next(self) -> None:
        cpu = self.cpu
        label = self.labels.get(cpu.pc)
        if self.acc:
            where = describe.target_text(cpu.pc, self.labels)
            note = " The program has stopped." if cpu.halted else ""
            say(f"Next instruction at {where}: "
                f"{describe.instruction_text(cpu.flash, cpu.pc, self.labels)}{note}")
        else:
            text, _ = decoder.disassemble(cpu.flash, cpu.pc, self.labels)
            print(f"  next {cpu.pc:04X}  {label + ': ' if label else ''}{text}"
                  + ("  [stopped]" if cpu.halted else ""))

    def report_stop(self, reason: str) -> None:
        if self.console:
            self.console.flush()
        if self.acc:
            say(f"Stopped: {describe.STOP_REASONS.get(reason, reason)}.")
        else:
            print(f"-- {reason}")
        if reason == "watchpoint" and self.cpu.watch_hit is not None:
            a = self.cpu.watch_hit
            say(f"{describe.hexdata(a)} was written; it is now "
                f"{describe.byte(self.cpu.data[a])}." if self.acc
                else f"   wrote {a:04X} = {self.cpu.data[a]:02X}")
        self.cpu.watch_hit = None
        self.show_state()
        self.show_next()

    def step_quiet(self) -> None:
        self.cpu.step()
        if self.cpu.watch_hit is not None:
            raise StopIteration("watchpoint")

    def run_until(self, done, limit: int) -> str:
        cpu = self.cpu
        start = cpu.cycles
        try:
            while not cpu.halted:
                if cpu.cycles - start >= limit:
                    return "cycle limit"
                self.step_quiet()
                if done():
                    return "done"
                if cpu.pc in self.breaks:
                    return "breakpoint"
        except StopIteration as e:
            return str(e)
        return cpu.stop_reason or "halted"

    # ------------------------------------------------------------ commands
    def cmd_step(self, rest) -> None:
        cpu = self.cpu
        count = int(rest[0]) if rest else 1
        for _ in range(count):
            if cpu.halted:
                break
            if self.acc and count == 1:
                self.narrator.step(cpu)
            else:
                if not self.acc and count == 1:
                    trace_line(cpu, self.labels)
                cpu.step()
            if cpu.watch_hit is not None:
                self.report_stop("watchpoint")
                return
        if self.console:
            self.console.flush()
        if not self.acc:
            print(fmt_state(cpu))
        elif count > 1:
            self.show_state()
        self.show_next()

    def cmd_next(self) -> None:
        cpu = self.cpu
        word = cpu.flash[cpu.pc]
        m = decoder.mnemonic(word)
        if m not in ("call", "rcall", "icall"):
            self.cmd_step([])
            return
        ret = (cpu.pc + decoder.instruction_words(word)) % FLASH_WORDS
        sp = cpu.sp
        reason = self.run_until(lambda: cpu.pc == ret and cpu.sp == sp,
                                self.args.max_cycles)
        if reason == "done":
            if self.console:
                self.console.flush()
            self.show_state() if self.acc else print(fmt_state(cpu))
            self.show_next()
        else:
            self.report_stop(reason)

    def cmd_finish(self) -> None:
        cpu = self.cpu
        sp = cpu.sp
        # Returning pops the 2-byte return address, lifting SP above its
        # value at any point inside the function.
        reason = self.run_until(lambda: cpu.sp >= sp + 2, self.args.max_cycles)
        if reason == "done":
            if self.console:
                self.console.flush()
            say("Returned." if self.acc else "-- returned")
            self.show_state() if self.acc else print(fmt_state(cpu))
            self.show_next()
        else:
            self.report_stop(reason)

    def cmd_continue(self) -> None:
        reason = self.cpu.run(max_cycles=self.args.max_cycles, breakpoints=self.breaks)
        self.report_stop(reason)

    def cmd_memory(self, rest) -> None:
        start = int(rest[0], 16) if rest else SRAM_START
        count = int(rest[1], 0) if len(rest) > 1 else 64
        if self.acc:
            say(describe.ram_lines(self.cpu, start, count))
        else:
            print(dump_ram(self.cpu, start, count))

    def cmd_eeprom(self, rest) -> None:
        start = int(rest[0], 16) if rest else 0
        count = int(rest[1], 0) if len(rest) > 1 else 64
        data = self.cpu.eeprom[start:start + count]
        if self.acc:
            if all(b == 0xFF for b in data):
                say(f"All {len(data)} EEPROM bytes from hex {start:04X} are erased, hex FF.")
            for i, b in enumerate(data):
                if b != 0xFF:
                    say(f"EEPROM hex {start + i:04X} is {describe.byte(b)}.")
        else:
            for row in range(0, len(data), 16):
                print(f"  {start + row:04X}: " + " ".join(f"{b:02X}" for b in data[row:row + 16]))

    def cmd_unassemble(self, rest) -> None:
        cpu = self.cpu
        a = self.addr_of(rest[0]) if rest else cpu.pc
        for _ in range(int(rest[1]) if len(rest) > 1 else 10):
            text, size = decoder.disassemble(cpu.flash, a, self.labels)
            label = self.labels.get(a)
            if self.acc:
                where = describe.target_text(a, self.labels)
                here = ", current position" if a == cpu.pc else ""
                say(f"{where}{here}: {describe.instruction_text(cpu.flash, a, self.labels)}")
            else:
                print(f"{'>' if a == cpu.pc else ' '}{a:04X}  "
                      f"{(label + ':') if label else '':<12} {text}")
            a = (a + size) % FLASH_WORDS

    def extra_command(self, cmd: str, rest: list[str]) -> bool:
        """Board-level commands: pins and serial input.  True if handled."""
        board = getattr(self, "board", None)
        if board is None:
            return False
        if cmd == "pin":
            if not rest:
                for port in "BCD":
                    self._show_port(port)
                return True
            port, bit = parse_pin(rest[0])
            if len(rest) > 1:
                value = rest[1].lower()
                level = None if value in ("float", "none", "-") else int(value, 0)
                board.gpio.set_input(port, bit, level)
            level = board.gpio.level(port, bit)
            kind = "output" if board.gpio.is_output(port, bit) else "input"
            if self.acc:
                say(f"Pin {describe.pin_text(port, bit)} is an {kind}, "
                    f"{'high' if level else 'low'}.")
            else:
                print(f"P{port}{bit}: {kind} {level}")
            return True
        if cmd == "irq":
            rows = board.interrupts()
            active = [r for r in rows if r[2] or r[3]]
            if self.acc:
                say(f"Interrupts are {'enabled' if self.cpu.sreg & 0x80 else 'disabled'} "
                    "globally.")
                if not active:
                    say("No interrupt is enabled or flagged.")
                for vec, name, en, flag in active:
                    say(f"{name}, vector {vec} at {describe.hexword(2 * vec)}: "
                        f"{'enabled' if en else 'not enabled'}, "
                        f"{'flag set' if flag else 'flag clear'}.")
            else:
                print(f"I={1 if self.cpu.sreg & 0x80 else 0}")
                for vec, name, en, flag in active:
                    print(f"  {vec:2d} {name:<14} {'enabled' if en else '-------'} "
                          f"{'FLAG' if flag else ''}")
                if not active:
                    print("  (none enabled or flagged)")
            return True
        if cmd == "timers":
            say(board.timer_lines(self.acc))
            say(board.pwm_lines(self.acc))
            say(board.watchdog_lines(self.acc))
            return True
        if cmd == "adc":
            if rest:
                spec = rest[0] if "=" in rest[0] else "=".join(rest[:2])
                board.adc.set_voltage(*parse_adc(spec))
            say(board.adc_lines(self.acc))
            return True
        if cmd == "send":
            text = " ".join(rest).encode("latin-1").decode("unicode_escape")
            board.usart.feed(text.encode("latin-1"))
            say(f"Queued {len(text)} bytes of serial input." if self.acc
                else f"queued {len(text)} bytes")
            return True
        return False

    def _show_port(self, port: str) -> None:
        g = self.board.gpio
        bits = range(8 if port != "C" else 7)
        if self.acc:
            outs = [f"P{port}{b} {'high' if g.level(port, b) else 'low'}"
                    for b in bits if g.is_output(port, b)]
            say(f"Port {port}: " + (("outputs " + ", ".join(outs)) if outs
                                    else "all inputs") + f". Pins read hex {g.pins(port):02X}.")
        else:
            dirs = "".join("O" if g.is_output(port, b) else "i" for b in reversed(bits))
            print(f"port {port}: pins={g.pins(port):02X} dir={dirs} (bit 7..0)")

    def loop(self) -> int:
        cpu = self.cpu
        say("ATmega328P debugger. Type h for help." if self.acc
            else "ATmega328P debugger -- type 'h' for help")
        self.show_state()
        self.show_next()
        while True:
            try:
                line = input("avr> ")
            except EOFError:
                print()
                break
            try:
                parts = shlex.split(line)
            except ValueError as e:
                say(f"Bad input: {e}.")
                continue
            if not parts:
                continue
            cmd, rest = parts[0].lower(), parts[1:]
            try:
                if cmd in ("q", "quit", "exit"):
                    break
                elif cmd in ("h", "help", "?"):
                    say(DEBUG_HELP_ACCESSIBLE if self.acc else DEBUG_HELP)
                elif cmd == "s":
                    self.cmd_step(rest)
                elif cmd == "n":
                    self.cmd_next()
                elif cmd == "fin":
                    self.cmd_finish()
                elif cmd == "c":
                    self.cmd_continue()
                elif cmd == "b":
                    a = self.addr_of(rest[0])
                    self.breaks ^= {a}
                    state = "set" if a in self.breaks else "cleared"
                    say(f"Breakpoint {state} at {describe.target_text(a, self.labels)}."
                        if self.acc else f"breakpoint {state} at {a:04X}")
                elif cmd == "bl":
                    if self.acc:
                        say("Breakpoints: " + (", ".join(
                            describe.target_text(a, self.labels) for a in sorted(self.breaks))
                            or "none") + ".")
                    else:
                        print(" ".join(f"{a:04X}" for a in sorted(self.breaks)) or "(none)")
                elif cmd == "w":
                    a = int(rest[0], 16)
                    cpu.watchpoints ^= {a}
                    state = "set" if a in cpu.watchpoints else "cleared"
                    say(f"Watchpoint {state} on {describe.hexdata(a)}." if self.acc
                        else f"watchpoint {state} at {a:04X}")
                elif cmd == "r":
                    self.show_state()
                elif cmd == "m":
                    self.cmd_memory(rest)
                elif cmd == "io":
                    lines = describe.io_lines(cpu, bool(rest))
                    if self.acc:
                        say(lines)
                    else:
                        for ln in lines:
                            print("  " + ln.replace(" is hex ", " = ").split(",")[0].rstrip("."))
                elif cmd == "e":
                    self.cmd_eeprom(rest)
                elif cmd == "u":
                    self.cmd_unassemble(rest)
                elif cmd == "reset":
                    cpu.reset()
                    say("CPU reset." if self.acc else "reset")
                    self.show_next()
                elif not self.extra_command(cmd, rest):
                    say("Unknown command. Type h for help." if self.acc
                        else "unknown command; 'h' for help")
            except (IndexError, ValueError, KeyError) as e:
                say(f"Bad arguments: {e}." if self.acc else f"bad arguments: {e}")
            except CPUError as e:
                say(f"CPU error: {e}")
        if self.console:
            self.console.flush()
        return 0


def cmd_debug(args) -> int:
    loaded = load_program(args.program)
    board, console = make_board(loaded, args)
    dbg = Debugger(board.cpu, loaded, args, console)
    dbg.board = board
    try:
        return dbg.loop()
    finally:
        if args.eeprom:
            save_eeprom(board.cpu, Path(args.eeprom))


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-a", "--accessible", action="store_true", default=argparse.SUPPRESS,
        help="screen-reader friendly output: plain sentences, one fact per "
             f"line, no packed hex dumps (or set {ACCESSIBLE_ENV}=1)")

    ap = argparse.ArgumentParser(
        prog="atmega328p", parents=[common],
        description="ATmega328P assembler, emulator and debugger")
    sub = ap.add_subparsers(dest="command", required=True)

    a = sub.add_parser("asm", parents=[common], help="assemble a .asm file")
    a.add_argument("source")
    a.add_argument("-o", "--output", help="output file (default: alongside the source)")
    a.add_argument("-f", "--format", choices=("hex", "bin"), default="hex",
                   help="Intel HEX (default) or a raw binary image")
    a.add_argument("-l", "--listing", action="store_true", help="print a listing")
    a.add_argument("--target", choices=("uno",),
                   help="check the program fits below the Uno bootloader")
    a.set_defaults(func=cmd_asm)

    d = sub.add_parser("disasm", parents=[common],
                       help="disassemble a .hex, .bin or .asm file")
    d.add_argument("program")
    d.add_argument("--start", help="first word address, in hex")
    d.add_argument("-n", "--count", type=int, help="number of instructions")
    d.set_defaults(func=cmd_disasm)

    for name, func, hlp in (("run", cmd_run, "run a program (.asm, .hex or .bin)"),
                            ("debug", cmd_debug, "interactive debugger")):
        p = sub.add_parser(name, parents=[common], help=hlp)
        p.add_argument("program")
        p.add_argument("--max-cycles", type=int, default=100_000_000,
                       help="stop after this many cycles (default 100 million)")
        p.add_argument("--time", type=float, metavar="SECONDS",
                       help="stop after this much chip time (sets --max-cycles)")
        p.add_argument("--clock", type=int, default=CLOCK_HZ,
                       help="clock in hertz, for timing reports (default 16000000)")
        p.add_argument("--debug-console", action="store_true",
                       help="also print bytes written to GPIOR0 (emulator only; a "
                            "real chip ignores them)")
        p.add_argument("--input", metavar="TEXT",
                       help="serial input for the program (\\n for newline)")
        p.add_argument("--input-file", metavar="FILE", help="serial input from a file")
        p.add_argument("--pin", action="append", metavar="PIN=LEVEL",
                       help="drive an input pin, such as PD2=0 (repeatable)")
        p.add_argument("--adc", action="append", metavar="CH=VOLTS",
                       help="voltage on an analog input, such as A0=2.5 (repeatable)")
        p.add_argument("--pins", action="store_true",
                       help="report every change on an output pin")
        p.add_argument("--eeprom", metavar="FILE",
                       help="load EEPROM from FILE if it exists, and save it there "
                            "afterwards (.eep/.hex for Intel HEX, else raw)")
        if name == "run":
            p.add_argument("-t", "--trace", action="store_true",
                           help="print every instruction to stderr")
            p.add_argument("-q", "--quiet", action="store_true",
                           help="no final register and memory dump")
        p.set_defaults(func=func)

    args = ap.parse_args(argv)
    if getattr(args, "time", None):
        args.max_cycles = int(args.time * args.clock)
    try:
        return args.func(args)
    except (AsmError, CPUError, HexError, OSError, ValueError) as e:
        print(f"Error: {e}" if is_accessible(args) else f"error: {e}", file=sys.stderr)
        return 1
