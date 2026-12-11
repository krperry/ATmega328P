# Plan: an ATmega328P emulator

This plan builds an emulator, assembler, disassembler and debugger for the
ATmega328P, the 8-bit AVR microcontroller on the Arduino Uno. It follows
the same design as the Intel 4004 project in `c:\repos\i4004`:

- pure Python 3.10+, no dependencies
- a library package with a `python -m` command-line front end
- the commands `asm`, `disasm`, `run` and `debug`
- an accessible output mode (`-a`) with plain sentences for screen readers
- example programs, `unittest` tests and an HTML tutorial in `docs/`

The 328P is far bigger than the 4004: about 130 instructions instead of
46, plus on-chip peripherals and interrupts. So the work is split into
phases. Each phase ends with something that runs and is tested.

## Goals

1. Run real AVR machine code exactly: every instruction, every flag and
   the correct cycle count. A `.hex` file built by `avr-gcc` for an Uno
   should run unchanged, as long as it uses only the peripherals we model.
2. Include a small, self-contained assembler, so examples and tests need
   no outside toolchain.
3. Make the debugger and trace output as readable as the i4004 ones, in
   both normal and accessible modes.
4. Teach the chip through a tutorial, as `docs/` does for the 4004.

## Out of scope at first

- Exact analog behavior (ADC noise, analog comparator timing).
- Timing on the pins (we model pin levels, not electrical signals).
- Fuses, the bootloader section and `SPM` self-programming. We may add a
  simple `SPM` later.
- Speed. Pure Python will reach about 1 to 5 million AVR cycles per
  second. That is fine for teaching and tests, but slower than real time
  at 16 MHz.

## Project layout

```
ATmega328P/
  README.md
  PLAN.md
  .gitignore
  atmega328p/
    __init__.py        exports ATmega328P, assemble, disassemble, errors
    __main__.py        python -m atmega328p
    cpu.py             core: registers, SREG, memory map, execute, cycles
    decoder.py         16-bit opcode -> instruction table (shared by cpu
                       and disassembler)
    memory.py          flash, data space, EEPROM, I/O register dispatch
    peripherals/
      __init__.py
      gpio.py          PORTB/C/D, DDRx, PINx
      usart.py         USART0 (the console)
      timers.py        Timer/Counter 0, 1, 2
      eeprom.py        EEPROM control registers
      interrupts.py    vector table, priorities, pending flags
      watchdog.py      later phase
    intelhex.py        read and write Intel HEX
    assembler.py       two-pass AVR assembler
    describe.py        plain-language text for accessible mode
    cli.py             asm / disasm / run / debug
  examples/
    hello.asm          print over the USART
    blink.asm          toggle PB5 (the Uno's LED) with a timer
    counter.asm        Timer1 interrupt that counts seconds
    mul_table.asm      uses MUL and the X/Y/Z pointers
  tests/
    test_instructions.py
    test_flags.py
    test_assembler.py
    test_peripherals.py
    test_interrupts.py
    test_cli.py
  docs/
    index.html, meet_the_328p.html, opcodes.html, hello.html,
    blink.html, style.css
```

The package name is `atmega328p`, so the commands look like this:

```
python -m atmega328p run examples/hello.asm --console
python -m atmega328p run blink.hex --trace --max-cycles 100000
python -m atmega328p debug examples/counter.asm
python -m atmega328p asm examples/hello.asm -l
python -m atmega328p disasm firmware.hex
```

## The chip in brief

These facts drive the design. The source is the Microchip ATmega328P data
sheet and the AVR Instruction Set Manual.

| Item | Detail |
| --- | --- |
| Flash | 32 KB = 16K 16-bit words; the PC counts words (14 bits) |
| Data space | 0x000-0x01F registers R0-R31, 0x020-0x05F I/O (64 regs), 0x060-0x0FF extended I/O, 0x100-0x8FF SRAM (2 KB) |
| EEPROM | 1 KB, its own address space |
| Registers | R0-R31; X = R27:R26, Y = R29:R28, Z = R31:R30 |
| SREG | I T H S V N Z C, at I/O 0x3F |
| Stack | SP at I/O 0x3D/0x3E, reset value RAMEND (0x08FF), grows down; return addresses are 2 bytes |
| Core | AVRe+: has MUL, MOVW, LPM Rd,Z+, SPM; no ELPM, EIJMP, DES |
| Clock | 16 MHz on the Uno; most instructions take 1 cycle |
| Interrupts | 26 vectors, 2 words each, at the start of flash |

## Design

### CPU core (`cpu.py`, `decoder.py`)

- State: `r` (a 32-byte `bytearray` that is the bottom of data space, so
  the registers are memory-mapped as on the real chip), `pc` in words,
  `sreg` as one byte with helpers for each flag, `sp`, `cycles`,
  `halted`.
- Decoding: build a 65,536-entry table once at import, mapping each
  16-bit opcode to a handler and its decoded operands. This avoids a
  long chain of mask checks on every step and is the main speed win in
  Python. Two-word instructions (`JMP`, `CALL`, `LDS`, `STS`) read the
  next word at execute time.
- One table feeds both execution and `disassemble(flash, addr)`, so the
  two cannot disagree.
- `step()` runs one instruction and adds its exact cycle count,
  including the extra cycle for a taken branch and for skips over a
  2-word instruction.
- `run(max_cycles, breakpoints, trace)` returns a stop reason, as in the
  4004 version: `"halted"`, `"breakpoint"`, `"cycle limit"`, `"sleep"`.
- Halting. The AVR has no HALT either. We stop on:
  - a jump to itself (`rjmp .`, the end of every `avr-gcc` `main`
    through `_exit`, which ends in `cli` and a loop)
  - `BREAK`
  - `SLEEP` with interrupts off (nothing could ever wake it)
- Flags. Each arithmetic group gets one helper that computes H, S, V, N,
  Z and C from the data sheet's Boolean formulas. Note the traps: `CPC`,
  `SBC` and `SBCI` only clear Z, never set it, and `ADIW`/`SBIW` work on
  16 bits.

### Memory and I/O (`memory.py`)

- Flash is a `bytearray` of 32 KB, read as little-endian words.
- Data space reads and writes go through one function. Addresses below
  0x20 hit the register file. Addresses 0x20-0xFF look up a dict of
  I/O handlers that peripherals register (`read(addr)`,
  `write(addr, value)`). Plain SRAM is a `bytearray`.
- `IN`/`OUT`/`SBI`/`CBI`/`SBIS`/`SBIC` use I/O addresses (data address
  minus 0x20); `LD`/`ST`/`LDS`/`STS` use data addresses. Both paths
  reach the same handlers.
- Writing 1 to an interrupt flag bit clears it, and writing 1 to a
  `PINx` bit toggles the matching `PORTx` bit. Both are handled in the
  peripheral.
- Reads of unmapped I/O return 0, and the debugger can warn about them.

### Peripherals

Each peripheral gets `tick(cycles)` after every instruction, so timers
stay in step with the cycle count.

1. **GPIO:** PORTB, PORTC, PORTD with DDRx, PORTx and PINx. External
   inputs are set with `--pin PD2=1` or the debugger. A hook
   `on_pin_change(port, pin, level)` lets the CLI print LED changes, for
   example "PB5 (LED) on at 0.500 s".
2. **USART0:** The console. Writing UDR0 sends a byte at once, or after
   the right baud-rate delay in a later phase. UDRE0 and TXC0 are set so
   that polling loops work. Input for RXC0 comes from stdin or from
   `--input "text"`.
3. **Timer/Counter 0 and 2 (8-bit), 1 (16-bit):** Normal and CTC modes
   and the prescaler first, with overflow and compare-match interrupts.
   Fast PWM and phase-correct PWM come later, shown as a duty cycle on
   the pin. Timer0 is needed for the Arduino `millis()`.
4. **EEPROM:** EEAR, EEDR, EECR with the EEMPE/EEPE write sequence. The
   contents can be loaded from and saved to a file with `--eeprom FILE`.
5. **Interrupts:** Before each instruction, if I is set and a flag is
   pending and enabled, take the lowest-numbered vector. Push the PC,
   clear I and add 4 cycles. Follow the data sheet's details: the
   instruction after `SEI` always runs first, and one main-program
   instruction runs after `RETI` before the next interrupt.
6. **Later:** watchdog, ADC (with values from `--adc 0=512`), SPI, TWI,
   pin-change interrupts INT0/INT1 and PCINT.

### Loading programs (`intelhex.py`)

- `.asm` is assembled on the fly, as in i4004.
- `.hex` is Intel HEX, what `avr-gcc` and the Arduino IDE produce. We
  support record types 00, 01, 02 and 04.
- `.bin` is a raw image loaded at address 0.
- `.elf` is not supported. Users convert it with `avr-objcopy -O ihex`.

### Assembler (`assembler.py`)

- Two passes, the same structure as `i4004/assembler.py`.
- Syntax close to Atmel/avra, so examples from books work: `.org`,
  `.equ`, `.def`, `.db`, `.dw`, `.byte`, `.cseg`, `.dseg`, `.eseg`,
  `.include "m328Pdef.inc"`. The include is built in and supplies the
  register and bit names (`PORTB`, `DDB5`, `UDR0`, `RAMEND`, and so on).
- Functions `low()`, `high()`, `byte2()`, and expressions as in i4004.
- Range checks: `RJMP` and `RCALL` must be within +/-2K words, branches
  within -64..+63 words, `LDI` and similar only R16-R31, `ADIW` only
  R24/26/28/30, `MOVW` only even registers.
- Writes `.hex` by default and `.bin` with `-f bin`, plus a listing with
  `-l`.

### Accessible output (`describe.py`)

This keeps the conventions of the i4004 version and adds:

- `-a`/`--accessible`, or the environment variable
  `ATMEGA328P_ACCESSIBLE=1`
- addresses read as "word hex 0034" for flash and "data hex 0100" for
  RAM, so the two spaces are never confused
- SREG read as named flags ("carry and zero are set") rather than a bit
  string
- trace lines say what the instruction did and what changed, for
  example: "Step 12, at word hex 0005: OUT PORTB, R16. Write R16 to
  port B. Result: PB5 went high."
- console output line-buffered as "Output: ..."
- RAM dumps that summarize runs of zeros

### Debugger

These are the same commands as i4004, adjusted for the AVR: `s [n]`,
`c`, `b <addr|label>`, `bl`, `r` (registers and SREG), `m <addr> [n]`
(data memory), `io` (named I/O registers), `e` (EEPROM), `u [addr] [n]`,
`pin <name> 0|1`, `irq` (pending and enabled interrupts), `reset`, `q`.
New commands:

- `n`: step over a `CALL`/`RCALL`
- `fin`: run until the current function returns
- `w <addr>`: break when a data address is written (a watchpoint)

## Phases

Each phase ends with passing tests and a short README update.

### Phase 1: core and assembler

- Decoder table and all ATmega328P instructions, with exact cycle
  counts.
- Data space with registers, SP and SREG mapped. No peripherals yet,
  except a debug console: a write to a spare I/O address (GPIOR0) prints
  a character, so early tests can show output.
- Two-pass assembler with the built-in `m328Pdef.inc` names.
- `asm`, `disasm` and `run` commands, `--trace`, the final register
  dump.
- Tests: one or more tests per instruction, plus table-driven flag
  tests for ADD/ADC/SUB/SBC/CP/CPC/NEG/INC/DEC/ADIW/SBIW over edge values
  (0x00, 0x7F, 0x80, 0xFF, with and without carry). Assemble and
  disassemble every instruction and check the round trip.

### Phase 2: real I/O

- GPIO, USART0 transmit and receive, and Intel HEX load and save.
- `examples/hello.asm` printing over USART0.
- `--console`, `--input` and `--pin` options.
- Test: a `.hex` built with `avr-gcc` (checked in under `tests/data/`,
  with its C source beside it) prints the expected text. This proves we
  run real compiler output, not only our own assembler's.

### Phase 3: timers and interrupts

- Interrupt controller, Timer0/1/2 in normal and CTC modes, overflow
  and compare interrupts, `SLEEP` waking on an interrupt.
- `examples/blink.asm` and `examples/counter.asm`.
- Tests for interrupt timing: latency, `SEI` delay, `RETI` plus one
  instruction, and priority order.
- A compiled Arduino-style program using `millis()` and `delay()`
  should run correctly.

### Phase 4: debugger and accessibility

- The full debugger, with `n`, `fin` and watchpoints.
- `describe.py` text for every instruction and peripheral event.
- CLI tests that capture output in both modes.

### Phase 5: tutorial

- `docs/index.html`, `meet_the_328p.html` (registers, memory map,
  SREG), `opcodes.html` (an instruction reference grouped by kind) and
  line-by-line walk-throughs of `hello` and `blink`. Use the same
  screen-reader-friendly style as `i4004/docs`.

### Phase 6: extras, as wanted

- EEPROM with a backing file, the watchdog, ADC, PWM modes, pin-change
  and external interrupts.
- Speed work: cache decoded instructions per flash word, and skip the
  per-instruction `tick()` for timers when nothing is enabled.
- Optional `SPM` and a bootloader section.

Done: the EEPROM backing file, PWM, pin-change and external interrupts
and the speed work went in with Phases 2 and 3; the watchdog and the
ADC with Phase 6. `SPM` is left out: it only matters for bootloaders,
and `spm` runs as a 1-cycle no-op.

## Testing strategy

- **Unit tests** per instruction and per peripheral, run with
  `python -m unittest discover -s tests`.
- **Golden programs:** a few small C programs compiled with `avr-gcc`,
  checked in as `.hex` files with their source. Tests run them and check
  the output and final state. The tests do not need `avr-gcc` itself.
- **Cross-check (optional, by hand):** if `simavr` is installed, compare
  register and SREG state step by step on the golden programs. This
  finds flag bugs that hand-written tests miss.
- **Round trip:** for every valid opcode, disassemble, reassemble and
  compare the words.
- **Encoding reference:** `tests/data/encodings.txt` lists source lines
  and the exact words they must assemble to. The words come from the AVR
  Instruction Set Manual, not from our assembler, so the assembler and
  the decoder cannot share one mistake unnoticed.
  `tools/check_encodings.py` checks every line against GNU `avr-as`
  (installed with `scoop install avr-gcc`).

## Running on real hardware

Programs built by our assembler are real AVR machine code, and the `.hex`
output can be flashed to a chip. The README gets a section covering:

- the upload command for an Uno:
  `avrdude -p m328p -c arduino -P COM3 -b 115200 -U flash:w:prog.hex`
- the Uno bootloader, which takes the top 512 bytes of flash, so a
  program must end below byte 0x7E00; `asm --target uno` checks this
- the 16 MHz clock that the examples' delays and baud rates assume
- the Phase 1 debug console (GPIOR0), which does nothing on a real chip

`examples/blink.asm` is the first program to try on a real Uno, since it
needs no extra parts.

## Repository and workflow

- The project is a git repository, published as a public GitHub
  repository `krperry/ATmega328P`, created with `gh repo create`.
- Run the tests before every commit. Commit at natural points: the
  skeleton, each group of instructions with its tests, the assembler,
  each CLI command, each peripheral, each example, and each docs page.
- Push to GitHub after each phase.

## Risks and how we handle them

| Risk | Plan |
| --- | --- |
| Flag mistakes in rare instructions | Table-driven tests from the manual's formulas, plus the simavr cross-check |
| Word versus byte addresses confuse users (the PC counts words, `LPM` counts bytes) | Label them clearly in output; the assembler accepts `2*label` as avra does |
| Slow Python main loop | Precomputed decode table; lazy peripheral ticks; a cycle limit on every run |
| Peripheral scope grows without end | Model only what the examples and golden programs need; warn on access to unmodeled registers |
| Interrupt timing details | Follow the data sheet section by section and test each rule |

## First steps

1. Create the package skeleton, `README.md` and `.gitignore`, copied in
   shape from i4004.
2. Write `decoder.py` and the arithmetic and logic instructions, with
   their tests.
3. Add branches, calls, loads and stores, and the stack.
4. Write the assembler and `examples/hello.asm` using the debug console.
5. Add the CLI `run`, `asm` and `disasm` commands, and then move on to
   Phase 2.
