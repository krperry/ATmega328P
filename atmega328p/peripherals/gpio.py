"""I/O ports B, C and D, with external (INT0/INT1) and pin-change interrupts.

Each port has three registers:

* DDRx: 1 makes the pin an output.
* PORTx: the output level, or for an input pin, 1 turns on the pull-up.
* PINx: reading gives the pin levels; writing 1 to a bit toggles PORTx.

Inputs are driven from outside with ``set_input(port, bit, level)``.
An undriven input reads 1 if its pull-up is on, otherwise 0 (a real
floating pin could read either).
"""

from __future__ import annotations

from typing import Callable, Optional

from ..registers import REGISTERS
from .base import IrqSource, Peripheral

R = {name: addr for name, (addr, _) in REGISTERS.items()}
PORTS = {"B": (R["PINB"], R["DDRB"], R["PORTB"], 8),
         "C": (R["PINC"], R["DDRC"], R["PORTC"], 7),
         "D": (R["PIND"], R["DDRD"], R["PORTD"], 8)}
# pin-change group per port: (PCMSK register, PCIFR/PCICR bit)
PCINT_GROUP = {"B": (R["PCMSK0"], 0), "C": (R["PCMSK1"], 1), "D": (R["PCMSK2"], 2)}
EXT_INT = {("D", 2): 0, ("D", 3): 1}          # INT0 on PD2, INT1 on PD3
MCUCR_PUD = 0x10


class GPIO(Peripheral):
    sources = (
        IrqSource(1, R["EIFR"], 0x01, R["EIMSK"], 0x01),
        IrqSource(2, R["EIFR"], 0x02, R["EIMSK"], 0x02),
        IrqSource(3, R["PCIFR"], 0x01, R["PCICR"], 0x01),
        IrqSource(4, R["PCIFR"], 0x02, R["PCICR"], 0x02),
        IrqSource(5, R["PCIFR"], 0x04, R["PCICR"], 0x04),
    )

    def __init__(self):
        self.inputs: dict[tuple[str, int], int] = {}
        # Levels forced by a peripheral (a timer's output-compare pin).
        self.overrides: dict[tuple[str, int], int] = {}
        # Called as (port, bit, level, cpu) when an output pin changes level.
        self.on_output: Optional[Callable] = None

    def attach(self, cpu) -> None:
        super().attach(cpu)
        for port, (pin, ddr, prt, _) in PORTS.items():
            self.hook(pin, read=lambda p=port: self.pins(p),
                      write=lambda v, m, p=port: self._toggle(p, v & m),
                      peek=lambda p=port: self.pins(p))
            self.hook(ddr, write=lambda v, m, a=ddr: self._change(a, v, m))
            self.hook(prt, write=lambda v, m, a=prt: self._change(a, v, m))
        for name in ("EIFR", "PCIFR"):
            self.hook(R[name], write=lambda v, m, a=R[name]: self.clear_flags(a, v, m))
        for name in ("EIMSK", "PCICR", "EICRA"):
            self.hook(R[name], write=self.enable_write(R[name]))

    def reset(self) -> None:
        self.overrides.clear()
        self._levels = {p: self.pins(p) for p in PORTS}
        self._outputs = {p: 0 for p in PORTS}

    # ----------------------------------------------------------------- levels
    def level(self, port: str, bit: int) -> int:
        pin, ddr, prt, _ = PORTS[port]
        d = self.data
        if d[ddr] >> bit & 1:
            forced = self.overrides.get((port, bit))
            return forced if forced is not None else d[prt] >> bit & 1
        if (port, bit) in self.inputs:
            return self.inputs[(port, bit)]
        pull = d[prt] >> bit & 1 and not d[R["MCUCR"]] & MCUCR_PUD
        return 1 if pull else 0

    def pins(self, port: str) -> int:
        v = 0
        for bit in range(PORTS[port][3]):
            v |= self.level(port, bit) << bit
        return v

    def is_output(self, port: str, bit: int) -> bool:
        return bool(self.data[PORTS[port][1]] >> bit & 1)

    # ---------------------------------------------------------------- writes
    def _change(self, addr: int, value: int, mask: int) -> None:
        self.store(addr, value, mask)
        self._update()

    def _toggle(self, port: str, bits: int) -> None:
        prt = PORTS[port][2]
        self.data[prt] ^= bits
        self._update()

    def set_override(self, port: str, bit: int, level: Optional[int]) -> None:
        """Let a peripheral drive an output pin (None hands it back to PORTx)."""
        if level is None:
            if self.overrides.pop((port, bit), None) is None:
                return
        elif self.overrides.get((port, bit)) == level:
            return
        else:
            self.overrides[(port, bit)] = level
        self._update()

    def set_input(self, port: str, bit: int, level: Optional[int]) -> None:
        """Drive an input pin from outside (None lets it float)."""
        if level is None:
            self.inputs.pop((port, bit), None)
        else:
            self.inputs[(port, bit)] = 1 if level else 0
        self._update()
        self.cpu.wake()

    def _update(self) -> None:
        """Report output changes and raise pin-change and INTn flags."""
        d = self.data
        changed_irq = False
        for port in PORTS:
            new = self.pins(port)
            old = self._levels[port]
            outputs = d[PORTS[port][1]]
            if self.on_output:
                was_out = self._outputs[port]
                for bit in range(PORTS[port][3]):
                    m = 1 << bit
                    if outputs & m and ((new ^ old) & m or not was_out & m):
                        self.on_output(port, bit, new >> bit & 1, self.cpu)
            self._outputs[port] = outputs
            diff = new ^ old
            self._levels[port] = new
            if not diff:
                continue
            mask_reg, group = PCINT_GROUP[port]
            if diff & d[mask_reg]:
                d[R["PCIFR"]] |= 1 << group
                changed_irq = True
            for bit in range(8):
                n = EXT_INT.get((port, bit))
                if n is None or not diff >> bit & 1:
                    continue
                sense = d[R["EICRA"]] >> (2 * n) & 3
                rising = new >> bit & 1
                if sense == 1 or (sense == 2 and not rising) or (sense == 3 and rising):
                    d[R["EIFR"]] |= 1 << n
                    changed_irq = True
        if changed_irq or self.data[R["EIMSK"]]:
            self.cpu.update_irq()

    # ----------------------------------------------------------- interrupts
    def pending_irq(self):
        # INTn in low-level mode fires while the pin is low; no flag is used.
        d = self.data
        for n, (port, bit) in ((0, ("D", 2)), (1, ("D", 3))):
            if d[R["EIMSK"]] >> n & 1 and d[R["EICRA"]] >> (2 * n) & 3 == 0 \
                    and not self.level(port, bit):
                return n + 1
        return super().pending_irq()
