# atmega328p: an ATmega328P emulator

An emulator, assembler, disassembler and debugger for the ATmega328P, the
8-bit AVR microcontroller on the Arduino Uno. It is written in pure Python
3.10+ with no dependencies, in the same style as the Intel 4004 emulator
`i4004`. See [PLAN.md](PLAN.md) for the design and the phases of work.

## Quick start

```
python -m atmega328p run examples/hello_debug.asm --debug-console
python -m atmega328p run examples/hello_debug.asm --trace     # each step
python -m atmega328p debug examples/hello_debug.asm           # debugger
python -m atmega328p asm examples/hello_debug.asm -l          # .hex + listing
python -m atmega328p disasm examples/hello_debug.hex
```

`run`, `debug` and `disasm` accept `.asm` source (assembled on the fly),
Intel HEX (`.hex`, as made by `avr-gcc` and the Arduino IDE) or a raw
`.bin` image. ELF files must be converted first with
`avr-objcopy -O ihex prog.elf prog.hex`.

All code addresses are word addresses, because the AVR program counter
counts 16-bit words. Data addresses are byte addresses.

Run options:

| Option | Meaning |
| --- | --- |
| `--debug-console` | print bytes written to GPIOR0 (an emulator feature; a real chip just stores them) |
| `--max-cycles N` | stop after N cycles (default 100 million) |
| `--clock HZ` | clock used for timing reports (default 16 MHz) |
| `-t`, `--trace` | print every instruction to stderr |
| `-q`, `--quiet` | skip the final register and memory dump |
| `-a`, `--accessible` | screen-reader friendly output (see below) |

The AVR has no HALT instruction. The emulator stops on `BREAK`, on a
jump to itself (`done: rjmp done`) when no interrupt could ever leave the
loop, and on `SLEEP` when nothing could wake the chip.

## Accessible output

Add `-a` or `--accessible` to any command, or set the environment
variable `ATMEGA328P_ACCESSIBLE=1`. Output then becomes plain sentences
built for screen readers:

- One fact per line, with no bracketed dumps or packed hex strings.
- Flash addresses read as `word hex 0034` and data addresses as
  `data hex 0100`. Byte values read as `hex 3F, 63`.
- Flags are named ("Flags set: carry, zero.") instead of a bit string.
- Runs of zero registers or bytes are summarised.
- Chip output is line-buffered and announced as `Output: ...`.
- `--trace`, and single steps in the debugger, say what each
  instruction does and what changed:

```
Step 3, at word hex 0002: lpm r16, Z+. Load r16 from program memory at
the byte address in Z, then add 1 to Z. Result: r16 became hex 48, 72;
r30 became hex 11, 17.
```

## Assembly syntax

The assembler follows Atmel's syntax (as used by avra and Microchip
Studio), and the names from `m328Pdef.inc` are built in.

```
.include "m328Pdef.inc"         ; accepted; the names are always there
.equ  LED = PB5                 ; constant (.set may be redefined)
.def  temp = r16                ; register alias
.cseg                           ; flash, word addresses (the default)
.org  0
        rjmp  reset
reset:  ldi   temp, high(RAMEND)
        out   SPH, temp
        ldi   ZL, low(2*table)  ; LPM uses byte addresses: 2 * label
table:  .db   "Hi", 0           ; bytes, packed two to a word
        .dw   1234              ; words
.dseg                           ; SRAM, data addresses from 0x100
buf:    .byte 16
.eseg                           ; EEPROM, written to a .eep file
saved:  .db   1, 2, 3
```

- Numbers: `42`, `0x2A`, `$2A`, `0b101010`, `'A'`. `PC` is the current
  address.
- Expressions: `+ - * / % & | ^ << >> ~ !`, comparisons, `&& ||`, and
  `low() high() byte2() byte3() lwrd() hwrd() lo8() hi8() exp2() log2()`.
- `.if`, `.ifdef`, `.ifndef`, `.elif`, `.else`, `.endif` and
  `.include "file"` work. Macros are not supported yet.
- I/O registers below data address 0x60 are named by their I/O address
  (for `in`, `out`, `sbi`, `cbi`); the rest by their data address (for
  `lds`, `sts`), as in Atmel's include file.
- The assembler checks ranges: branches reach -64 to +63 words,
  `rjmp`/`rcall` -2048 to +2047, `ldi` and friends need r16-r31, `adiw`
  needs r24/r26/r28/r30, and `movw` needs even registers.

## Debugger commands

`s [n]` step, `n` step over a call, `fin` run until the function
returns, `c` continue, `b <addr|label>` toggle a breakpoint, `bl` list
them, `w <addr>` toggle a watchpoint on writes to a data address, `r`
registers, `m [addr] [n]` data memory, `io [all]` I/O registers,
`e [addr] [n]` EEPROM, `u [addr] [n]` disassemble, `reset`, `q` quit.

## Library use

```python
from atmega328p import ATmega328P, assemble

prog = assemble(open("examples/hello_debug.asm").read())
cpu = ATmega328P()
cpu.load(prog.binary())
cpu.on_debug_write = lambda b: print(chr(b), end="")
cpu.run()
print(cpu.r[16], cpu.sreg, cpu.cycles)
```

## Tests

```
python -m unittest discover -s tests
```

The tests include a reference file of instruction encodings worked out
by hand from the AVR Instruction Set Manual, a disassemble and
reassemble round trip over every opcode, and exhaustive flag checks
against plain integer arithmetic.
