"""The watchdog timer and the ADC."""

import unittest

from atmega328p import assemble
from atmega328p.board import Board

PROLOGUE = """
        .org 0
        rjmp reset
        .org WDTaddr
        rjmp wdt_isr
        .org ADCCaddr
        rjmp adc_isr
        .org INT_VECTORS_SIZE
wdt_isr:
        inc r20
        reti
adc_isr:
        inc r21
        lds r22, ADCL
        lds r23, ADCH
        reti
reset:
"""


def board_for(body: str) -> Board:
    b = Board()
    b.cpu.load(assemble(PROLOGUE + body).binary())
    return b


def seconds(b: Board) -> float:
    return b.cpu.cycles / b.cpu.clock_hz


class Watchdog(unittest.TestCase):
    def test_interrupt_mode_period(self):
        # WDIE with WDP = 0110: 1 s.  Count interrupts for 3.5 s.
        # Changing WDP needs the timed sequence, as on the chip.
        b = board_for("""
        ldi r16, (1 << WDCE) | (1 << WDE)
        sts WDTCSR, r16
        ldi r16, (1 << WDIE) | (1 << WDP2) | (1 << WDP1)
        sts WDTCSR, r16
        sei
idle:   rjmp idle
""")
        b.cpu.run(max_cycles=int(3.5 * 16_000_000))
        self.assertEqual(b.cpu.data[20], 3)
        self.assertEqual(b.watchdog.period_seconds(), 2048 * 64 / 128_000)

    def test_prescaler_ignored_without_the_sequence(self):
        b = board_for("""
        ldi r16, (1 << WDIE) | (1 << WDP2) | (1 << WDP1)
        sts WDTCSR, r16
        break
""")
        b.cpu.run()
        self.assertEqual(b.watchdog.prescale(), 0)
        self.assertEqual(b.watchdog.mode(), "interrupt")

    def test_reset_mode_restarts_the_program(self):
        # WDE with the default 16 ms time-out: the program never runs wdr.
        b = board_for("""
        in r16, GPIOR1
        inc r16
        ldi r17, (1 << WDE)
        sts WDTCSR, r17
idle:   rjmp idle
""")
        b.cpu.run(max_cycles=int(0.05 * 16_000_000))
        resets = b.cpu.resets
        self.assertEqual(len(resets), 3)
        self.assertAlmostEqual(resets[0][1] / 16e6, 0.016, places=3)
        self.assertTrue(b.cpu.data[0x54] & 0x08)          # WDRF in MCUSR

    def test_wdr_keeps_it_from_firing(self):
        b = board_for("""
        ldi r17, (1 << WDE)
        sts WDTCSR, r17
loop:   wdr
        ldi r18, 100
wait:   dec r18
        brne wait
        rjmp loop
""")
        b.cpu.run(max_cycles=int(0.1 * 16_000_000))
        self.assertEqual(b.cpu.resets, [])

    def test_turning_it_off_needs_the_timed_sequence(self):
        b = board_for("""
        ldi r17, (1 << WDE)
        sts WDTCSR, r17
        ldi r17, 0
        sts WDTCSR, r17               ; ignored: WDE cannot just be cleared
        lds r24, WDTCSR
        ldi r17, (1 << WDCE) | (1 << WDE)
        sts WDTCSR, r17
        ldi r17, 0
        sts WDTCSR, r17               ; within 4 cycles: turns it off
        lds r25, WDTCSR
        break
""")
        self.assertEqual(b.cpu.run(), "break")
        self.assertEqual(b.cpu.data[24], 0x08)
        self.assertEqual(b.cpu.data[25], 0x00)

    def test_after_a_watchdog_reset_wdrf_must_be_cleared(self):
        # The classic trap: after a watchdog reset the watchdog is still on.
        b = board_for("""
        in r16, MCUSR
        sbrs r16, WDRF
        rjmp first
        ldi r17, (1 << WDCE) | (1 << WDE)
        sts WDTCSR, r17
        ldi r17, 0
        sts WDTCSR, r17               ; WDRF is still set: WDE stays on
        lds r24, WDTCSR
        out MCUSR, r17                ; clear WDRF
        ldi r17, (1 << WDCE) | (1 << WDE)
        sts WDTCSR, r17
        ldi r17, 0
        sts WDTCSR, r17
        lds r25, WDTCSR
        break
first:  ldi r17, (1 << WDE)
        sts WDTCSR, r17
idle:   rjmp idle
""")
        self.assertEqual(b.cpu.run(max_cycles=16_000_000), "break")
        self.assertEqual(len(b.cpu.resets), 1)
        self.assertEqual(b.cpu.data[24], 0x08)
        self.assertEqual(b.cpu.data[25], 0x00)

    def test_interrupt_then_reset(self):
        b = board_for("""
        ldi r16, (1 << WDE) | (1 << WDIE)
        sts WDTCSR, r16
        sei
idle:   rjmp idle
""")
        b.cpu.run(max_cycles=int(0.040 * 16_000_000))
        # interrupt at 16 ms, reset at 32 ms
        self.assertEqual(len(b.cpu.resets), 1)
        self.assertAlmostEqual(b.cpu.resets[0][1] / 16e6, 0.032, places=3)

    def test_sleep_with_interrupts_off_still_resets(self):
        b = board_for("""
        ldi r17, (1 << WDE)
        sts WDTCSR, r17
        ldi r16, (1 << SE) | (1 << SM1)    ; power-down
        out SMCR, r16
        sleep
        rjmp PC
""")
        b.cpu.run(max_cycles=int(0.02 * 16_000_000))
        self.assertEqual(len(b.cpu.resets), 1)


class ADC(unittest.TestCase):
    SINGLE = """
        ldi r16, (1 << REFS0)                  ; AVCC reference, channel 0
        sts ADMUX, r16
        ldi r16, (1 << ADEN) | (1 << ADSC) | 7 ; clock / 128
        sts ADCSRA, r16
wait:   lds r16, ADCSRA
        sbrc r16, ADSC
        rjmp wait
        lds r24, ADCL
        lds r25, ADCH
        break
"""

    def test_single_conversion(self):
        b = board_for(self.SINGLE)
        b.adc.set_voltage(0, 2.5)
        start = b.cpu.cycles
        self.assertEqual(b.cpu.run(), "break")
        self.assertEqual(b.cpu.data[24] | b.cpu.data[25] << 8, 512)
        # first conversion: 25 ADC clocks of 128 cycles
        self.assertGreaterEqual(b.cpu.cycles - start, 25 * 128)
        self.assertLess(b.cpu.cycles - start, 25 * 128 + 40)

    def test_full_scale_and_bandgap(self):
        b = board_for(self.SINGLE)
        b.adc.set_voltage(0, 7.0)
        b.cpu.run()
        self.assertEqual(b.cpu.data[24] | b.cpu.data[25] << 8, 1023)
        # The 1.1 V bandgap read against AVCC: 1.1 * 1024 / 5 = 225
        b = board_for(self.SINGLE.replace("(1 << REFS0) ", "(1 << REFS0) | 14"))
        b.cpu.run()
        self.assertEqual(b.cpu.data[24] | b.cpu.data[25] << 8, 225)

    def test_left_adjust(self):
        b = board_for(self.SINGLE.replace("(1 << REFS0) ", "(1 << REFS0) | (1 << ADLAR)"))
        b.adc.set_voltage(0, 5.0 * 300 / 1024 + 0.001)
        b.cpu.run()
        self.assertEqual(b.cpu.data[25], 300 >> 2)
        self.assertEqual(b.cpu.data[24], (300 & 3) << 6)

    def test_free_running_with_interrupts(self):
        b = board_for("""
        ldi r16, (1 << REFS0) | 3
        sts ADMUX, r16
        ldi r16, (1 << ADEN) | (1 << ADSC) | (1 << ADATE) | (1 << ADIE) | 7
        sts ADCSRA, r16
        sei
idle:   rjmp idle
""")
        b.adc.set_voltage(3, 1.0)
        b.cpu.run(max_cycles=25 * 128 + 9 * 13 * 128 + 100)
        self.assertEqual(b.cpu.data[21], 10)
        self.assertEqual(b.cpu.data[22] | b.cpu.data[23] << 8, int(1.0 * 1024 / 5))

    def test_adcl_locks_the_result(self):
        b = Board()
        cpu = b.cpu
        cpu.load(assemble("nop").binary())
        b.adc.set_voltage(0, 1.0)
        cpu.write(0x7C, 0x40, 0xFF)
        cpu.write(0x7A, 0xC7 | 0x20, 0xFF)     # free running
        cpu.cycles += 25 * 128
        low = cpu.read(0x78)
        b.adc.set_voltage(0, 2.0)
        cpu.cycles += 13 * 128
        high = cpu.read(0x79)
        self.assertEqual(low | high << 8, int(1.0 * 1024 / 5))
        cpu.cycles += 1
        self.assertEqual(cpu.read(0x78) | cpu.read(0x79) << 8, int(2.0 * 1024 / 5))


if __name__ == "__main__":
    unittest.main()
