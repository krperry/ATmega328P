import unittest
from pathlib import Path

from atmega328p import assemble
from atmega328p.board import Board

C_DIR = Path(__file__).resolve().parent / "data" / "c"


def make(src: str) -> Board:
    b = Board()
    b.cpu.load(assemble(src).binary())
    return b


def run(src: str, max_cycles: int = 1_000_000) -> Board:
    b = make(src)
    b.cpu.run(max_cycles=max_cycles)
    return b


class Counting(unittest.TestCase):
    def test_normal_mode_overflow_after_256_clocks(self):
        # Start Timer 0 at clock/1, then poll TOV0. The counter starts at
        # 0 when the timer starts, so the flag comes 256 cycles later.
        b = run("""
            ldi r16, 1
            out TCCR0B, r16          ; start, clock / 1
        w:  sbis TIFR0, TOV0
            rjmp w
            break
        """)
        start = 1 + 1                # ldi + out: the timer starts after the out
        self.assertGreaterEqual(b.cpu.cycles - start, 256)
        self.assertLess(b.cpu.cycles - start, 256 + 5)

    def test_read_counter(self):
        b = run("""
            ldi r16, 2
            out TCCR0B, r16          ; clock / 8
            ldi r17, 100
        d:  dec r17                  ; 100 * 3 - 1 = 299 cycles
            brne d
            in r20, TCNT0
            break
        """)
        self.assertIn(b.cpu.r[20], (299 // 8, 299 // 8 + 1))

    def test_write_counter(self):
        b = run("ldi r16, 200\nout TCNT0, r16\nin r20, TCNT0\nbreak")
        self.assertEqual(b.cpu.r[20], 200)

    def test_ctc_period(self):
        # CTC with OCR0A = 9 at clock / 8: a match every 80 cycles.
        b = make("""
            jmp main
            .org OC0Aaddr
            jmp isr
        main:
            ldi r16, 9
            out OCR0A, r16
            ldi r16, (1 << WGM01)
            out TCCR0A, r16
            ldi r16, (1 << OCIE0A)
            sts TIMSK0, r16
            ldi r16, (1 << CS01)
            out TCCR0B, r16
            sei
        loop: rjmp loop
        isr: inc r20
            reti
        """)
        b.cpu.run(max_cycles=80 * 100 + 40)
        self.assertEqual(b.cpu.r[20], 100)

    def test_timer2_prescaler_32(self):
        b = run("""
            ldi r16, 3
            sts TCCR2B, r16          ; clock / 32 (Timer 2 only)
            ldi r17, 255
        d:  nop
            dec r17
            brne d                   ; 255 * 4 - 1 = 1019 cycles
            lds r20, TCNT2
            break
        """)
        self.assertIn(b.cpu.r[20], (1019 // 32, 1019 // 32 + 1))

    def test_phase_correct_overflow_period(self):
        # Phase-correct 8-bit: up to 255 and back down, TOV every 510 clocks.
        b = make("""
            jmp main
            .org OVF0addr
            jmp isr
        main:
            ldi r16, (1 << WGM00)
            out TCCR0A, r16
            ldi r16, (1 << TOIE0)
            sts TIMSK0, r16
            ldi r16, 1
            out TCCR0B, r16
            sei
        loop: rjmp loop
        isr: inc r20
            reti
        """)
        b.cpu.run(max_cycles=510 * 20 + 30)
        self.assertEqual(b.cpu.r[20], 20)

    def test_prescaler_reset(self):
        b = run("""
            ldi r16, 5
            out TCCR0B, r16          ; clock / 1024
            ldi r17, 200
        d:  dec r17
            brne d
            ldi r16, (1 << PSRSYNC)
            out GTCCR, r16           ; restart the prescaler
            clr r16
            out TCNT0, r16
            ldi r17, 255
        e:  nop
            nop
            dec r17
            brne e                   ; 1274 cycles: one clock of /1024
            in r20, TCNT0
            in r21, GTCCR
            break
        """)
        self.assertEqual(b.cpu.r[20], 1)
        self.assertEqual(b.cpu.r[21], 0)          # PSRSYNC clears itself


class Timer1(unittest.TestCase):
    def test_16_bit_access_through_temp(self):
        b = run("""
            ldi r16, 0x12
            sts OCR1AH, r16          ; high byte first, into TEMP
            ldi r16, 0x34
            sts OCR1AL, r16          ; low byte writes both
            lds r20, OCR1AL
            lds r21, OCR1AH
            ldi r16, 0xAB
            sts TCNT1H, r16
            ldi r16, 0xCD
            sts TCNT1L, r16
            lds r22, TCNT1L          ; low byte read latches high into TEMP
            lds r23, TCNT1H
            break
        """)
        self.assertEqual((b.cpu.r[21], b.cpu.r[20]), (0x12, 0x34))
        self.assertEqual((b.cpu.r[23], b.cpu.r[22]), (0xAB, 0xCD))
        self.assertEqual(b.timers.t1.ocr["A"], 0x1234)

    def test_ctc_on_icr1(self):
        b = make("""
            jmp main
            .org OC1Aaddr
            jmp isr
        main:
            ldi r16, high(999)
            sts ICR1H, r16
            ldi r16, low(999)
            sts ICR1L, r16           ; TOP = 999
            ldi r16, high(500)
            sts OCR1AH, r16
            ldi r16, low(500)
            sts OCR1AL, r16
            ldi r16, (1 << OCIE1A)
            sts TIMSK1, r16
            ldi r16, (1 << WGM13) | (1 << WGM12) | (1 << CS10)  ; mode 12
            sts TCCR1B, r16
            sei
        loop: rjmp loop
        isr: inc r20
            reti
        """)
        b.cpu.run(max_cycles=1000 * 10 + 600)
        self.assertEqual(b.cpu.r[20], 11)        # at 501, 1501, ... 10501


class Outputs(unittest.TestCase):
    def test_compare_toggle_pin(self):
        events = []
        b = make("""
            sbi DDRD, DDD6           ; OC0A pin
            ldi r16, 99
            out OCR0A, r16
            ldi r16, (1 << COM0A0) | (1 << WGM01)   ; toggle on match, CTC
            out TCCR0A, r16
            ldi r16, (1 << CS00)
            out TCCR0B, r16
        loop: rjmp loop
        """)
        b.gpio.on_output = lambda p, bit, lvl, cpu: events.append((cpu.cycles, lvl))
        b.cpu.run(max_cycles=1000)
        toggles = [c for c, _ in events[1:]]
        gaps = {t2 - t1 for t1, t2 in zip(toggles, toggles[1:])}
        self.assertEqual(gaps, {100})
        self.assertGreaterEqual(len(toggles), 8)

    def test_pwm_duty(self):
        b = run("""
            sbi DDRD, DDD6
            ldi r16, 63
            out OCR0A, r16
            ldi r16, (1 << COM0A1) | (1 << WGM01) | (1 << WGM00)  ; fast PWM
            out TCCR0A, r16
            ldi r16, (1 << CS00)
            out TCCR0B, r16
            break
        """)
        (name, pin, duty, freq), = b.timers.t0.pwm_report()
        self.assertEqual((name, pin), ("OC0A", ("D", 6)))
        self.assertAlmostEqual(duty, 0.25)
        self.assertAlmostEqual(freq, 16e6 / 256)


class InterruptTiming(unittest.TestCase):
    def test_instruction_after_sei_runs_first(self):
        b = run("""
            jmp main
            .org OVF0addr
            jmp isr
        main:
            ldi r16, (1 << TOIE0)
            sts TIMSK0, r16
            sbi TIFR0, TOV0          ; no flag yet: writing 1 clears
            ldi r16, 1
            out TIFR0, r16
            ldi r16, 255
            out TCNT0, r16
            ldi r16, 1
            out TCCR0B, r16          ; overflow on the next clock
            nop
            nop
            sei
            ldi r20, 1               ; runs before the interrupt
            ldi r21, 1               ; does not
        h:  rjmp h
        isr: mov r22, r20
            mov r23, r21
            break
        """)
        self.assertEqual((b.cpu.r[22], b.cpu.r[23]), (1, 0))

    def test_response_time_and_stack(self):
        b = make("""
            jmp main
            .org OVF0addr
            jmp isr
        main:
            ldi r16, (1 << TOIE0)
            sts TIMSK0, r16
            ldi r16, 255
            out TCNT0, r16
            sei
            ldi r16, 1
            out TCCR0B, r16
        here: nop
            nop
            nop
        h:  rjmp h
        isr: break
        """)
        b.cpu.run(max_cycles=100)
        self.assertEqual(b.cpu.last_irq, 16)                # TIMER0_OVF
        self.assertEqual(b.cpu.sp, 0x8FD)                   # return address pushed
        self.assertFalse(b.cpu.sreg & 0x80)                 # I cleared
        self.assertFalse(b.cpu.data[0x35] & 1)              # TOV0 cleared by hardware

    def test_priority_lower_vector_first(self):
        b = run("""
            jmp main
            .org OC0Aaddr
            jmp isr_a
            .org OVF0addr
            jmp isr_ovf
        main:
            ldi r16, (1 << TOIE0) | (1 << OCIE0A)
            sts TIMSK0, r16
            ldi r16, 255
            out OCR0A, r16           ; match and overflow on the same clock
            out TCNT0, r16
            ldi r16, 1
            out TCCR0B, r16
            nop
            nop
            ldi XL, low(0x100)
            ldi XH, high(0x100)
            sei
        h:  rjmp h
        isr_a: ldi r16, 'A'
            st X+, r16
            reti
        isr_ovf: ldi r16, 'O'
            st X+, r16
            reti
        """, max_cycles=200)
        self.assertEqual(bytes(b.cpu.data[0x100:0x102]), b"AO")

    def test_one_instruction_between_back_to_back_interrupts(self):
        b = run("""
            jmp main
            .org OC0Aaddr
            jmp isr
        main:
            ldi r16, (1 << OCIE0A)
            sts TIMSK0, r16
            ldi r16, 1
            out OCR0A, r16
            ldi r16, (1 << WGM01)
            out TCCR0A, r16
            ldi r16, 1
            out TCCR0B, r16          ; a match every 2 cycles: always pending
            sei
        loop: inc r21
            rjmp loop
        isr: inc r20
            reti
        """, max_cycles=2000)
        # Each RETI lets exactly one main-program instruction run, so the
        # loop's inc and rjmp take turns: r21 counts every other interrupt.
        self.assertGreater(b.cpu.r[20], 50)
        self.assertLessEqual(abs(b.cpu.r[20] - 2 * b.cpu.r[21]), 2)


class IdleLoops(unittest.TestCase):
    def test_blink_example_skips_idle_time(self):
        events = []
        b = make(Path(__file__).resolve().parent.parent.joinpath(
            "examples", "blink.asm").read_text())
        b.gpio.on_output = lambda p, bit, lvl, cpu: events.append((cpu.cycles, lvl))
        reason = b.cpu.run(max_cycles=16_000_000 * 2)
        self.assertEqual(reason, "cycle limit")
        times = [c / 16e6 for c, _ in events]
        self.assertEqual([round(t, 3) for t in times], [0.0, 0.5, 1.0, 1.5])
        self.assertLess(b.cpu.instructions, 16_000_000)   # counted, not stepped

    def test_halts_when_no_interrupt_can_come(self):
        b = run("sei\nh: rjmp h")
        self.assertEqual(b.cpu.stop_reason, "halted")


class CompiledMillis(unittest.TestCase):
    def test_millis_program(self):
        b = Board()
        b.load_hex((C_DIR / "millis.hex").read_text())
        events = []
        b.gpio.on_output = lambda p, bit, lvl, cpu: events.append(round(cpu.elapsed, 3))
        self.assertEqual(b.cpu.run(max_cycles=40_000_000), "halted")
        self.assertEqual(events, [0.0, 0.25, 0.5, 0.75, 1.0])
        self.assertEqual(b.usart.sent.decode(), "ms=1010\n")


if __name__ == "__main__":
    unittest.main()
