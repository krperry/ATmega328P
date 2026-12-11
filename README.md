# atmega328p: an ATmega328P emulator

An emulator, assembler, disassembler and debugger for the ATmega328P, the
8-bit AVR microcontroller on the Arduino Uno. It is written in pure Python
3.10+ with no dependencies, in the same style as the Intel 4004 emulator
`i4004`. See [PLAN.md](PLAN.md) for the design and the phases of work.

## Lessons

The `docs` folder holds a tutorial written to work well with a screen
reader: open [docs/index.html](docs/index.html) in a browser. It has a tour
of the chip, line-by-line walkthroughs of `examples/hello.asm` and
`examples/blink.asm`, and a reference for every instruction.

## Quick start

```
python -m atmega328p run examples/hello.asm               # serial output
python -m atmega328p run examples/echo.asm --input "hi.\n"
python -m atmega328p run examples/blink.asm --pins --time 3
python -m atmega328p run examples/counter.asm             # timer + sleep
python -m atmega328p run examples/hello.asm --trace       # each step
python -m atmega328p debug examples/hello.asm             # debugger
python -m atmega328p asm examples/hello.asm -l            # .hex + listing
python -m atmega328p disasm examples/hello.hex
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
| `--input TEXT` | serial input for the program (`\n` for a new line) |
| `--input-file FILE` | serial input from a file |
| `--pin PD2=0` | drive an input pin (repeatable; `--pin PD2` means high) |
| `--pins` | report every change on an output pin, with its time |
| `--adc A0=2.5` | voltage on an analog input, A0 to A7 (repeatable) |
| `--eeprom FILE` | load EEPROM from FILE if it exists and save it afterwards (`.eep`/`.hex` for Intel HEX, otherwise raw bytes) |
| `--debug-console` | also print bytes written to GPIOR0 (an emulator feature; a real chip just stores them) |
| `--time SECONDS` | stop after this much chip time |
| `--max-cycles N` | stop after N cycles (default 100 million, 6.25 s) |
| `--clock HZ` | clock used for timing reports (default 16 MHz) |
| `-t`, `--trace` | print every instruction to stderr |
| `-q`, `--quiet` | skip the final register and memory dump |
| `-a`, `--accessible` | screen-reader friendly output (see below) |

Whatever the program sends on the serial port is printed. When the
program stops, the summary also reports the baud rate it used, its
output pins, any PWM outputs and any EEPROM writes.

The AVR has no HALT instruction. The emulator stops on `BREAK`, on a
jump to itself (`done: rjmp done`) when no interrupt could ever leave the
loop, and on `SLEEP` when nothing could wake the chip.

## What is emulated

- **CPU:** every ATmega328P instruction, with exact cycle counts, all
  SREG flags, the stack and the memory-mapped register file.
- **Ports B, C and D:** DDRx, PORTx and PINx, pull-ups (and the PUD
  bit), writing PINx to toggle, and the INT0/INT1 and pin-change
  interrupts.
- **USART0:** transmit and receive with real frame timing (start, data,
  parity and stop bits at the programmed baud rate), the UDRE0, TXC0 and
  RXC0 flags and their interrupts.
- **EEPROM:** reads, and timed writes (3.4 ms) with the EEMPE/EEPE
  sequence, the three programming modes and the EE_READY interrupt.
- **Timers 0, 1 and 2:** every waveform mode (normal, CTC, fast PWM,
  phase-correct PWM) with all TOP choices, both prescalers and their
  GTCCR resets, overflow and compare interrupts, Timer 1's 16-bit
  registers through TEMP, and the output-compare pins: toggle, set or
  clear on a match (reported as pin changes), and PWM duty and
  frequency. Not modelled: external clock inputs, input capture, Timer
  2's 32 kHz crystal mode, and OCR double-buffering in PWM modes.
- **Watchdog:** interrupt, reset, and interrupt-then-reset modes, all
  ten time-outs from 16 ms to 8 s, `WDR`, the timed sequence for
  turning it off or changing the time-out, and WDRF in MCUSR, which
  keeps it running after a watchdog reset until the program clears it.
  A watchdog reset restarts the program and keeps the clock going; it
  is reported with its time. MCUSR reads 0 after power-on, as it does
  for a sketch on an Uno, whose bootloader clears it.
- **ADC:** 10-bit conversions with the right timing (25 ADC clocks for
  the first, 13 after), all three references, left adjust, the
  temperature sensor, bandgap and ground channels, the ADCL/ADCH lock,
  free running mode and the ADC interrupt. Input voltages come from
  `--adc` or the debugger's `adc` command. Not modelled: auto trigger
  from sources other than free running, and the analog comparator.
- **Interrupts:** the vector table, priorities, the 4-cycle response,
  one instruction after `SEI` and after `RETI` before the next
  interrupt, and `SLEEP` waking on an interrupt.

Peripherals are event-driven: the emulator jumps straight to the next
event (a byte finishing, an EEPROM write completing) instead of
ticking every cycle. A program waiting in `SLEEP` or in a jump to
itself skips straight to the next event, so a program that blinks an
LED from a timer interrupt runs many seconds of chip time in a fraction
of a second. Busy code runs at about a million instructions a second.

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

Board-level commands: `pin` shows the ports, `pin PD2 1` drives an
input (`0`, `1` or `float`), `send text` queues serial input, `irq`
lists interrupts that are enabled or flagged, `timers` describes the
running timers, PWM outputs and the watchdog, and `adc` describes the
ADC; `adc A0 2.5` sets an analog input.

## Running on real hardware

Programs built by this assembler are real AVR machine code, and the
`.hex` files can be flashed to a chip. On an Arduino Uno, over USB:

```
python -m atmega328p asm examples/hello.asm --target uno
avrdude -p m328p -c arduino -P COM3 -b 115200 -U flash:w:examples/hello.hex
```

Then open a serial monitor at 9600 baud. `examples/blink.asm` is a good
first program: it needs no extra parts and blinks the Uno's own LED.
Things to know:

- The Uno's bootloader takes the top 512 bytes of flash, so a program
  must end below byte address 0x7E00. `asm --target uno` checks this.
- The examples' delays and baud rates assume the Uno's 16 MHz clock. A
  bare chip on its internal 8 MHz or 1 MHz clock needs other values.
- The `--debug-console` (GPIOR0) does nothing on a real chip; use the
  serial port instead.
- A bare chip also needs its fuses set once with a programmer. An Uno
  comes ready.

## Library use

```python
from atmega328p import assemble
from atmega328p.board import Board

board = Board()                         # CPU plus peripherals
board.cpu.load(assemble(open("examples/echo.asm").read()).binary())
board.usart.on_transmit = lambda b: print(chr(b), end="")
board.usart.feed(b"hello.\n")
board.gpio.set_input("D", 2, 1)
board.cpu.run()
print(board.cpu.r[16], board.cpu.sreg, board.cpu.cycles)
```

`atmega328p.ATmega328P` is the bare CPU without peripherals.

## Tests

```
python -m unittest discover -s tests
```

The tests include:

- a reference file of instruction encodings worked out by hand from the
  AVR Instruction Set Manual, and confirmed against GNU `avr-as` by
  `tools/check_encodings.py`;
- a disassemble and reassemble round trip over every opcode;
- exhaustive flag checks against plain integer arithmetic;
- C programs compiled with `avr-gcc` (in `tests/data/c`, with their
  `.hex` files checked in), whose output is compared with results worked
  out independently. `tools/build_c_tests.py` rebuilds them;
- a check of every cycle count in the instruction reference against the
  emulator. The reference page, `docs/opcodes.html`, is generated from
  `atmega328p/reference.py` by `tools/make_opcodes_doc.py`, and a test
  fails if the page is out of date.
