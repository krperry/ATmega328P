"""ATmega328P CPU core.

Behaviour follows the AVR Instruction Set Manual and the ATmega328P data
sheet:

* 32 general registers R0-R31, mapped at data addresses 0x00-0x1F;
  X = R27:R26, Y = R29:R28, Z = R31:R30.
* 64 I/O registers at data 0x20-0x5F (I/O addresses 0x00-0x3F), 160
  extended I/O registers at 0x60-0xFF, and 2 KB of SRAM at 0x100-0x8FF.
* SREG (I T H S V N Z C) at data 0x5F; SP at 0x5D/0x5E, reset to RAMEND.
* 32 KB of flash as 16K 16-bit words.  The PC counts words.
* Return addresses are pushed low byte first, so they sit in memory
  high byte first.
* Cycle counts are those of the AVRe+ core with a 16-bit PC.

The AVR has no HALT instruction.  The emulator stops on BREAK, on a jump
to itself when no interrupt could ever leave the loop, and on SLEEP when
no interrupt could ever wake the chip.
"""

from __future__ import annotations

from typing import Callable, Optional

from . import decoder
from .registers import (CLOCK_HZ, DATA_SIZE, EEPROM_SIZE, FLASH_WORDS,
                        IO_OFFSET, RAMEND, REGISTERS)

SREG = 0x5F
SPL = 0x5D
SPH = 0x5E
GPIOR0 = REGISTERS["GPIOR0"][0]
SMCR = REGISTERS["SMCR"][0]
MCUSR = REGISTERS["MCUSR"][0]

C, Z, N, V, S, H, T, I = (1 << i for i in range(8))
ERASED = 0xFFFF
NEVER = float("inf")


class CPUError(Exception):
    pass


class ATmega328P:
    """The CPU, its memories and its I/O register bus.

    Peripherals attach through ``io_read`` and ``io_write``, dicts keyed
    by data address.  A read hook takes no arguments and returns the
    byte.  A write hook takes ``(value, mask)``: ``mask`` is 0xFF for
    OUT/STS and a single bit for SBI/CBI, which on the ATmega328P touch
    only that bit (so they are safe on flag registers and PINx).

    Peripherals are event-driven rather than ticked every cycle, which
    keeps Python fast.  A device in ``devices`` may provide:

    * ``sync()``: bring its state up to ``cpu.cycles`` (called at its
      events; devices also call it themselves on register access);
    * ``next_event()``: the absolute cycle of its next event, or None;
    * ``pending_irq()``: its lowest pending, enabled vector, or None;
    * ``ack_irq(vector)``: the CPU is taking that interrupt;
    * ``could_interrupt()``: could it ever raise an interrupt from here?

    A device calls ``cpu.reschedule()`` when its next event moves and
    ``cpu.update_irq()`` when an interrupt flag or enable bit changes.
    """

    def __init__(self, clock_hz: int = CLOCK_HZ):
        self.clock_hz = clock_hz
        self.flash = [ERASED] * FLASH_WORDS
        self.eeprom = bytearray(b"\xff" * EEPROM_SIZE)
        self.data = bytearray(DATA_SIZE)
        self.io_read: dict[int, Callable[[], int]] = {}
        self.io_write: dict[int, Callable[[int, int], None]] = {}
        self.io_peek: dict[int, Callable[[], int]] = {}
        self.devices: list = []
        self.watchpoints: set[int] = set()
        self.watch_hit: Optional[int] = None
        # Phase 1 debug console: bytes written to GPIOR0 are passed here.
        # On a real chip GPIOR0 is just a spare register.
        self.on_debug_write: Optional[Callable[[int], None]] = None
        # Called as on_reset(cause, cpu) after a reset while running.
        self.on_reset: Optional[Callable[[str, "ATmega328P"], None]] = None
        self._exec = self._build_exec_table()
        self._dcache: dict[int, tuple] = {}
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self, keep_time: bool = False, mcusr: int = 0) -> None:
        """Power-on reset, or with ``keep_time`` a reset while running
        (the watchdog), which leaves the clock and counts going and sets
        the cause bits ``mcusr`` in MCUSR.  Flash and EEPROM are kept."""
        cause = (self.data[MCUSR] | mcusr) if keep_time else mcusr
        self.data[:] = bytes(DATA_SIZE)
        self.data[MCUSR] = cause
        self.pc = 0
        self.sp = RAMEND
        if not keep_time:
            self.cycles = 0
            self.instructions = 0
            self.resets = []
        self._reset_request = None
        self._at = 0
        self.halted = False
        self.stop_reason: Optional[str] = None
        self.sleeping = False
        self._irq_delay = 0
        self.last_irq: Optional[int] = None
        self._next_event = NEVER
        self._limit = NEVER
        self._idle = False
        self.idle_skipped = 0
        self._pending: Optional[int] = None
        self._pending_dev = None
        for dev in self.devices:
            if hasattr(dev, "reset"):
                dev.reset()
        self.reschedule()
        self.update_irq()

    def attach(self, device) -> None:
        self.devices.append(device)
        if hasattr(device, "attach"):
            device.attach(self)
        if hasattr(device, "reset"):
            device.reset()
        self.reschedule()
        self.update_irq()

    def load(self, image: bytes, origin: int = 0) -> None:
        """Load a raw flash image at byte address ``origin``."""
        for i, b in enumerate(image):
            a = origin + i
            w = a >> 1
            if w >= FLASH_WORDS:
                raise CPUError(f"image does not fit in flash (byte 0x{a:04X})")
            word = self.flash[w]
            self.flash[w] = ((word & 0x00FF) | (b << 8)) if a & 1 \
                else ((word & 0xFF00) | b)

    def load_words(self, words, origin: int = 0) -> None:
        for i, w in enumerate(words):
            self.flash[origin + i] = w & 0xFFFF

    def flash_byte(self, addr: int) -> int:
        w = self.flash[(addr >> 1) % FLASH_WORDS]
        return w >> 8 if addr & 1 else w & 0xFF

    @property
    def sp(self) -> int:
        return self.data[SPL] | (self.data[SPH] << 8)

    @sp.setter
    def sp(self, value: int) -> None:
        self.data[SPL] = value & 0xFF
        self.data[SPH] = (value >> 8) & 0xFF

    @property
    def sreg(self) -> int:
        return self.data[SREG]

    @sreg.setter
    def sreg(self, value: int) -> None:
        self.data[SREG] = value & 0xFF

    @property
    def r(self) -> bytearray:
        """The register file R0-R31 (a view into data space)."""
        return memoryview(self.data)[:32]

    def reg16(self, low: int) -> int:
        return self.data[low] | (self.data[low + 1] << 8)

    def set_reg16(self, low: int, value: int) -> None:
        self.data[low] = value & 0xFF
        self.data[low + 1] = (value >> 8) & 0xFF

    @property
    def x(self) -> int:
        return self.reg16(26)

    @property
    def y(self) -> int:
        return self.reg16(28)

    @property
    def z(self) -> int:
        return self.reg16(30)

    @property
    def elapsed(self) -> float:
        """Seconds of chip time so far."""
        return self.cycles / self.clock_hz

    # -------------------------------------------------------------- data bus
    def read(self, addr: int) -> int:
        if 0x20 <= addr <= 0xFF:
            hook = self.io_read.get(addr)
            if hook:
                return hook() & 0xFF
        elif addr > RAMEND:
            raise CPUError(f"read from data hex {addr:04X}, past the end of "
                           f"SRAM (hex {RAMEND:04X}) at word hex {self._at:04X}")
        return self.data[addr]

    def peek(self, addr: int) -> int:
        """Read data space without side effects (for debuggers)."""
        hook = self.io_peek.get(addr)
        return hook() & 0xFF if hook else self.data[addr]

    def write(self, addr: int, value: int, mask: int = 0xFF) -> None:
        if self.watchpoints and addr in self.watchpoints:
            self.watch_hit = addr
        if 0x20 <= addr <= 0xFF:
            hook = self.io_write.get(addr)
            if hook:
                hook(value & 0xFF, mask)
                return
            if addr == GPIOR0 and self.on_debug_write and mask == 0xFF:
                self.on_debug_write(value & 0xFF)
        elif addr > RAMEND:
            raise CPUError(f"write to data hex {addr:04X}, past the end of "
                           f"SRAM (hex {RAMEND:04X}) at word hex {self._at:04X}")
        self.data[addr] = (self.data[addr] & ~mask) | (value & mask)

    def push(self, value: int) -> None:
        sp = self.sp
        self.write(sp, value)
        self.sp = (sp - 1) & 0xFFFF

    def pop(self) -> int:
        sp = (self.sp + 1) & 0xFFFF
        self.sp = sp
        return self.read(sp)

    def push_pc(self, pc: int) -> None:
        self.push(pc & 0xFF)
        self.push((pc >> 8) & 0xFF)

    def pop_pc(self) -> int:
        high = self.pop()
        return ((high << 8) | self.pop()) % FLASH_WORDS

    # ------------------------------------------------------- events and IRQs
    def reschedule(self) -> None:
        """Recompute the cycle of the next device event."""
        nxt = NEVER
        for dev in self.devices:
            f = getattr(dev, "next_event", None)
            if f:
                t = f()
                if t is not None and t < nxt:
                    nxt = t
        self._next_event = nxt

    def _events(self) -> None:
        for dev in self.devices:
            f = getattr(dev, "sync", None)
            if f:
                f()
        self.reschedule()

    def update_irq(self) -> None:
        """Recompute the highest-priority pending interrupt."""
        best, best_dev = None, None
        for dev in self.devices:
            f = getattr(dev, "pending_irq", None)
            if f:
                v = f()
                if v is not None and (best is None or v < best):
                    best, best_dev = v, dev
        self._pending, self._pending_dev = best, best_dev

    def irq_possible(self) -> bool:
        """Could an interrupt ever fire from here on?"""
        if not self.data[SREG] & I:
            return False
        if self._pending is not None:
            return True
        return any(getattr(d, "could_interrupt", lambda: False)() for d in self.devices)

    def _service_irq(self) -> None:
        vector, dev = self._pending, self._pending_dev
        if self.sleeping:
            self.sleeping = False
            self._advance(4)                # wake-up delay from idle sleep
        dev.ack_irq(vector)
        self.update_irq()
        self.reschedule()
        self.push_pc(self.pc)
        self.data[SREG] &= ~I & 0xFF
        self.pc = 2 * vector
        self.last_irq = vector
        self._advance(4)

    def request_reset(self, mcusr: int, cause: str) -> None:
        """A device asks for a chip reset; it happens before the next step."""
        self._reset_request = (mcusr, cause)

    def _do_reset(self) -> None:
        mcusr, cause = self._reset_request
        self.resets.append((cause, self.cycles))
        self.reset(keep_time=True, mcusr=mcusr)
        if self.on_reset:
            self.on_reset(cause, self)

    def reset_possible(self) -> bool:
        """Could a device still reset the chip (the watchdog)?"""
        return any(getattr(d, "can_reset", lambda: False)() for d in self.devices)

    def _advance(self, cycles: int) -> None:
        self.cycles += cycles
        if self.cycles >= self._next_event:
            self._events()

    # ------------------------------------------------------------- execution
    def step(self) -> None:
        """Execute one instruction, or take one interrupt."""
        if self.halted:
            return
        if self._reset_request:
            self._do_reset()
            return
        if self._irq_delay:
            self._irq_delay -= 1
        elif self._pending is not None and self.data[SREG] & I:
            self._service_irq()
            return
        if self.sleeping:
            self._sleep_until_event()
            return
        pc = self._at = self.pc
        word = self.flash[pc]
        entry = self._dcache.get(word)
        if entry is None:
            entry = self._decode(word, pc)
        self.pc = (pc + 1) % FLASH_WORDS
        cycles = entry[0](*entry[1])
        self.cycles += cycles
        self.instructions += 1
        if self.cycles >= self._next_event:
            self._events()
        if self._idle:
            self._skip_idle(cycles)

    def _skip_idle(self, loop_cycles: int) -> None:
        """The program is spinning in a jump to itself.  Skip whole turns
        of the loop up to the next event."""
        self._idle = False
        self.idle_skipped = 0
        if self._pending is not None and self.data[SREG] & I:
            return
        target = min(self._next_event, self._limit)
        if target == NEVER or target <= self.cycles:
            return
        turns = -(-(target - self.cycles) // loop_cycles)
        self.cycles += turns * loop_cycles
        self.instructions += turns
        self.idle_skipped = turns * loop_cycles
        if self.cycles >= self._next_event:
            self._events()

    def _decode(self, word: int, pc: int) -> tuple:
        d = decoder.decode(word)
        if d is None:
            if word == ERASED:
                raise CPUError(f"ran into erased flash at word hex {pc:04X}")
            raise CPUError(f"undefined opcode hex {word:04X} at word hex {pc:04X}")
        spec, args = d
        entry = (self._exec[spec.name], args)
        self._dcache[word] = entry
        return entry

    def _sleep_until_event(self) -> None:
        """Skip time while asleep, straight to the next device event."""
        if not self.irq_possible() and not self.reset_possible():
            self._halt("sleep")
            return
        if self._next_event == NEVER:
            self._halt("sleep")
            return
        self.cycles = max(self.cycles + 1, self._next_event)
        self._events()

    def run(self, max_cycles: int = 100_000_000, breakpoints=(), trace=None) -> str:
        """Run until a stop, a breakpoint or the cycle limit.  Returns why."""
        start = self.cycles
        first = True
        step = self.step
        self._limit = start + max_cycles
        try:
            return self._run_loop(start, max_cycles, breakpoints, trace, step, first)
        finally:
            self._limit = NEVER

    def _run_loop(self, start, max_cycles, breakpoints, trace, step, first) -> str:
        while not self.halted:
            if not first and self.pc in breakpoints and not self.sleeping:
                return "breakpoint"
            first = False
            if self.cycles - start >= max_cycles:
                return "cycle limit"
            if trace:
                trace(self)
            step()
            if self.watch_hit is not None:
                return "watchpoint"
        return self.stop_reason or "halted"

    def _halt(self, reason: str) -> None:
        self.halted = True
        self.stop_reason = reason
        self._drain()

    def wake(self) -> None:
        """Something outside changed (a pin, serial input): a program that
        stopped because nothing could happen any more may now go on."""
        if self.halted and self.stop_reason in ("halted", "sleep"):
            self.halted = False
            self.stop_reason = None

    def _drain(self, limit_seconds: float = 10.0) -> None:
        """Let busy peripherals finish, as the chip would while it loops.

        A byte still shifting out of the serial port, for example, is
        sent before the emulator reports the stop.
        """
        limit = self.cycles + int(limit_seconds * self.clock_hz)
        while any(getattr(d, "busy", lambda: False)() for d in self.devices):
            if self._next_event == NEVER or self._next_event > limit:
                break
            self.cycles = max(self.cycles, self._next_event)
            self._events()

    # ----------------------------------------------------------- flag helpers
    def _add(self, a: int, b: int, c: int) -> int:
        res = a + b + c
        r = res & 0xFF
        s = self.data[SREG] & (I | T)
        if (a & 0xF) + (b & 0xF) + c > 0xF:
            s |= H
        if ~(a ^ b) & (a ^ r) & 0x80:
            s |= V
        if r & 0x80:
            s |= N
        if not r:
            s |= Z
        if res > 0xFF:
            s |= C
        if bool(s & N) != bool(s & V):
            s |= S
        self.data[SREG] = s
        return r

    def _sub(self, a: int, b: int, c: int, keep_z: bool = False) -> int:
        res = a - b - c
        r = res & 0xFF
        old = self.data[SREG]
        s = old & (I | T)
        if (a & 0xF) - (b & 0xF) - c < 0:
            s |= H
        if (a ^ b) & (a ^ r) & 0x80:
            s |= V
        if r & 0x80:
            s |= N
        if not r and (not keep_z or old & Z):
            s |= Z
        if res < 0:
            s |= C
        if bool(s & N) != bool(s & V):
            s |= S
        self.data[SREG] = s
        return r

    def _logic(self, r: int) -> int:
        s = self.data[SREG] & (I | T | H | C)
        if r & 0x80:
            s |= N | S
        if not r:
            s |= Z
        self.data[SREG] = s
        return r

    def _shift_flags(self, r: int, carry: int) -> None:
        """Flags for LSR, ROR, ASR: V = N xor C, S = N xor V."""
        s = self.data[SREG] & (I | T | H)
        n = r >> 7
        if carry:
            s |= C
        if n:
            s |= N
        if not r:
            s |= Z
        v = n ^ carry
        if v:
            s |= V
        if n ^ v:
            s |= S
        self.data[SREG] = s

    def _skip(self) -> int:
        """Skip the next instruction; return the extra cycles."""
        words = decoder.instruction_words(self.flash[self.pc])
        self.pc = (self.pc + words) % FLASH_WORDS
        return words

    # ------------------------------------------------------- instruction set
    def _build_exec_table(self) -> dict[str, Callable]:
        t = {}
        for spec in decoder.SPECS:
            n = spec.name
            if n.startswith(("ld_x", "ld_-x", "ld_y+", "ld_-y", "ld_z+", "ld_-z")):
                t[n] = self.op_ld
            elif n.startswith(("st_x", "st_-x", "st_y+", "st_-y", "st_z+", "st_-z")):
                t[n] = self.op_st
            elif n in ("ld_y", "ld_z", "ldd_y", "ldd_z"):
                t[n] = self.op_ldd
            elif n in ("st_y", "st_z", "std_y", "std_z"):
                t[n] = self.op_std
            elif n in ("lpm_z", "lpm_z+"):
                t[n] = self.op_lpm_z
            else:
                t[n] = getattr(self, "op_" + n)
        return t

    def op_nop(self):
        return 1

    # arithmetic
    def op_add(self, d, r):
        self.data[d] = self._add(self.data[d], self.data[r], 0)
        return 1

    def op_adc(self, d, r):
        self.data[d] = self._add(self.data[d], self.data[r], self.data[SREG] & C)
        return 1

    def op_sub(self, d, r):
        self.data[d] = self._sub(self.data[d], self.data[r], 0)
        return 1

    def op_sbc(self, d, r):
        self.data[d] = self._sub(self.data[d], self.data[r], self.data[SREG] & C, True)
        return 1

    def op_subi(self, d, k):
        self.data[d] = self._sub(self.data[d], k, 0)
        return 1

    def op_sbci(self, d, k):
        self.data[d] = self._sub(self.data[d], k, self.data[SREG] & C, True)
        return 1

    def op_cp(self, d, r):
        self._sub(self.data[d], self.data[r], 0)
        return 1

    def op_cpc(self, d, r):
        self._sub(self.data[d], self.data[r], self.data[SREG] & C, True)
        return 1

    def op_cpi(self, d, k):
        self._sub(self.data[d], k, 0)
        return 1

    def op_cpse(self, d, r):
        if self.data[d] == self.data[r]:
            return 1 + self._skip()
        return 1

    def _word_flags(self, r: int, v: bool, c: bool) -> None:
        s = self.data[SREG] & (I | T | H)
        if r & 0x8000:
            s |= N
        if not r:
            s |= Z
        if v:
            s |= V
        if c:
            s |= C
        if bool(s & N) != bool(s & V):
            s |= S
        self.data[SREG] = s

    def op_adiw(self, d, k):
        a = self.reg16(d)
        r = (a + k) & 0xFFFF
        self.set_reg16(d, r)
        self._word_flags(r, not a & 0x8000 and r & 0x8000,
                         not r & 0x8000 and a & 0x8000)
        return 2

    def op_sbiw(self, d, k):
        a = self.reg16(d)
        r = (a - k) & 0xFFFF
        self.set_reg16(d, r)
        self._word_flags(r, a & 0x8000 and not r & 0x8000,
                         r & 0x8000 and not a & 0x8000)
        return 2

    def op_inc(self, d):
        r = (self.data[d] + 1) & 0xFF
        self.data[d] = r
        self._incdec_flags(r, r == 0x80)
        return 1

    def op_dec(self, d):
        r = (self.data[d] - 1) & 0xFF
        self.data[d] = r
        self._incdec_flags(r, r == 0x7F)
        return 1

    def _incdec_flags(self, r: int, v: bool) -> None:
        s = self.data[SREG] & (I | T | H | C)
        if r & 0x80:
            s |= N
        if not r:
            s |= Z
        if v:
            s |= V
        if bool(s & N) != bool(s & V):
            s |= S
        self.data[SREG] = s

    def op_com(self, d):
        r = self._logic(~self.data[d] & 0xFF)
        self.data[SREG] |= C
        self.data[d] = r
        return 1

    def op_neg(self, d):
        a = self.data[d]
        r = (-a) & 0xFF
        s = self.data[SREG] & (I | T)
        if (r | a) & 0x08:
            s |= H
        if r == 0x80:
            s |= V
        if r & 0x80:
            s |= N
        if not r:
            s |= Z
        else:
            s |= C
        if bool(s & N) != bool(s & V):
            s |= S
        self.data[SREG] = s
        self.data[d] = r
        return 1

    # logic
    def op_and(self, d, r):
        self.data[d] = self._logic(self.data[d] & self.data[r])
        return 1

    def op_andi(self, d, k):
        self.data[d] = self._logic(self.data[d] & k)
        return 1

    def op_or(self, d, r):
        self.data[d] = self._logic(self.data[d] | self.data[r])
        return 1

    def op_ori(self, d, k):
        self.data[d] = self._logic(self.data[d] | k)
        return 1

    def op_eor(self, d, r):
        self.data[d] = self._logic(self.data[d] ^ self.data[r])
        return 1

    # shifts
    def op_lsr(self, d):
        a = self.data[d]
        r = a >> 1
        self.data[d] = r
        self._shift_flags(r, a & 1)
        return 1

    def op_ror(self, d):
        a = self.data[d]
        r = (a >> 1) | ((self.data[SREG] & C) << 7)
        self.data[d] = r
        self._shift_flags(r, a & 1)
        return 1

    def op_asr(self, d):
        a = self.data[d]
        r = (a >> 1) | (a & 0x80)
        self.data[d] = r
        self._shift_flags(r, a & 1)
        return 1

    def op_swap(self, d):
        a = self.data[d]
        self.data[d] = ((a << 4) | (a >> 4)) & 0xFF
        return 1

    # multiply
    def _mul_result(self, product: int, fractional: bool) -> int:
        product &= 0xFFFF
        carry = product >> 15
        if fractional:
            product = (product << 1) & 0xFFFF
        self.data[0] = product & 0xFF
        self.data[1] = product >> 8
        s = self.data[SREG] & ~(C | Z) & 0xFF
        if carry:
            s |= C
        if not product:
            s |= Z
        self.data[SREG] = s
        return 2

    @staticmethod
    def _s8(v: int) -> int:
        return v - 256 if v & 0x80 else v

    def op_mul(self, d, r):
        return self._mul_result(self.data[d] * self.data[r], False)

    def op_muls(self, d, r):
        return self._mul_result(self._s8(self.data[d]) * self._s8(self.data[r]), False)

    def op_mulsu(self, d, r):
        return self._mul_result(self._s8(self.data[d]) * self.data[r], False)

    def op_fmul(self, d, r):
        return self._mul_result(self.data[d] * self.data[r], True)

    def op_fmuls(self, d, r):
        return self._mul_result(self._s8(self.data[d]) * self._s8(self.data[r]), True)

    def op_fmulsu(self, d, r):
        return self._mul_result(self._s8(self.data[d]) * self.data[r], True)

    # moves
    def op_mov(self, d, r):
        self.data[d] = self.data[r]
        return 1

    def op_movw(self, d, r):
        self.data[d] = self.data[r]
        self.data[d + 1] = self.data[r + 1]
        return 1

    def op_ldi(self, d, k):
        self.data[d] = k
        return 1

    def op_in(self, d, a):
        self.data[d] = self.read(a + IO_OFFSET)
        return 1

    def op_out(self, a, r):
        self.write(a + IO_OFFSET, self.data[r])
        return 1

    def op_lds(self, d):
        addr = self.flash[self.pc]
        self.pc = (self.pc + 1) % FLASH_WORDS
        self.data[d] = self.read(addr)
        return 2

    def op_sts(self, r):
        addr = self.flash[self.pc]
        self.pc = (self.pc + 1) % FLASH_WORDS
        self.write(addr, self.data[r])
        return 2

    def _pointer(self, ptr: int, mode: int) -> int:
        p = self.reg16(ptr)
        if mode == 2:
            p = (p - 1) & 0xFFFF
            self.set_reg16(ptr, p)
        elif mode == 1:
            self.set_reg16(ptr, (p + 1) & 0xFFFF)
        return p

    def op_ld(self, d, ptr, mode):
        addr = self._pointer(ptr, mode)
        self.data[d] = self.read(addr)
        return 2

    def op_st(self, r, ptr, mode):
        value = self.data[r]               # read before the pointer changes
        self.write(self._pointer(ptr, mode), value)
        return 2

    def op_ldd(self, d, ptr, q):
        self.data[d] = self.read((self.reg16(ptr) + q) & 0xFFFF)
        return 2

    def op_std(self, r, ptr, q):
        self.write((self.reg16(ptr) + q) & 0xFFFF, self.data[r])
        return 2

    def op_lpm(self):
        self.data[0] = self.flash_byte(self.z)
        return 3

    def op_lpm_z(self, d, inc):
        z = self.z
        self.data[d] = self.flash_byte(z)
        if inc:
            self.set_reg16(30, (z + 1) & 0xFFFF)
        return 3

    def op_spm(self):
        return 1                            # self-programming is not modelled

    def op_push(self, r):
        self.push(self.data[r])
        return 2

    def op_pop(self, d):
        self.data[d] = self.pop()
        return 2

    # bits
    def op_bset(self, s):
        if s == 7 and not self.data[SREG] & I:
            self._irq_delay = 1             # the next instruction always runs
        self.data[SREG] |= 1 << s
        return 1

    def op_bclr(self, s):
        self.data[SREG] &= ~(1 << s) & 0xFF
        return 1

    def op_bst(self, d, b):
        if self.data[d] >> b & 1:
            self.data[SREG] |= T
        else:
            self.data[SREG] &= ~T & 0xFF
        return 1

    def op_bld(self, d, b):
        if self.data[SREG] & T:
            self.data[d] |= 1 << b
        else:
            self.data[d] &= ~(1 << b) & 0xFF
        return 1

    def op_sbi(self, a, b):
        self.write(a + IO_OFFSET, 1 << b, 1 << b)
        return 2

    def op_cbi(self, a, b):
        self.write(a + IO_OFFSET, 0, 1 << b)
        return 2

    def op_sbic(self, a, b):
        if not self.read(a + IO_OFFSET) >> b & 1:
            return 1 + self._skip()
        return 1

    def op_sbis(self, a, b):
        if self.read(a + IO_OFFSET) >> b & 1:
            return 1 + self._skip()
        return 1

    def op_sbrc(self, r, b):
        if not self.data[r] >> b & 1:
            return 1 + self._skip()
        return 1

    def op_sbrs(self, r, b):
        if self.data[r] >> b & 1:
            return 1 + self._skip()
        return 1

    # flow
    def _jump(self, target: int) -> None:
        target %= FLASH_WORDS
        if target == self._at:
            # Waiting: for an interrupt, or while hardware carries on (a
            # timer toggling a pin, a byte going out).  Nothing coming: stop.
            if self.irq_possible() or self._next_event != NEVER:
                self._idle = True
            else:
                self._halt("halted")
        self.pc = target

    def op_brbs(self, s, k):
        if self.data[SREG] >> s & 1:
            self._jump(self.pc + k)
            return 2
        return 1

    def op_brbc(self, s, k):
        if not self.data[SREG] >> s & 1:
            self._jump(self.pc + k)
            return 2
        return 1

    def op_rjmp(self, k):
        self._jump(self.pc + k)
        return 2

    def op_jmp(self, high):
        self._jump((high << 16) | self.flash[self.pc])
        return 3

    def op_ijmp(self):
        self._jump(self.z)
        return 2

    def op_rcall(self, k):
        self.push_pc(self.pc)
        self.pc = (self.pc + k) % FLASH_WORDS
        return 3

    def op_call(self, high):
        target = (high << 16) | self.flash[self.pc]
        self.push_pc(self.pc + 1)
        self.pc = target % FLASH_WORDS
        return 4

    def op_icall(self):
        self.push_pc(self.pc)
        self.pc = self.z % FLASH_WORDS
        return 3

    def op_ret(self):
        self.pc = self.pop_pc()
        return 4

    def op_reti(self):
        self.pc = self.pop_pc()
        self.data[SREG] |= I
        self._irq_delay = 1                 # one main-program instruction runs
        return 4

    # MCU control
    def op_sleep(self):
        if self.data[SMCR] & 1:             # SE: sleep enabled
            if not self.irq_possible() and not self.reset_possible():
                self._halt("sleep")
            else:
                self.sleeping = True
        return 1

    def op_break(self):
        self._halt("break")
        return 1

    def op_wdr(self):
        for dev in self.devices:
            if hasattr(dev, "watchdog_reset"):
                dev.watchdog_reset()
        return 1
