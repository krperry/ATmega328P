import unittest

from atmega328p import assemble
from atmega328p.board import Board

HALT = "\nhalt: rjmp halt\n"


def board_run(src: str, max_cycles: int = 2_000_000, setup=None) -> Board:
    b = Board()
    b.cpu.load(assemble(src).binary())
    if setup:
        setup(b)
    b.cpu.run(max_cycles=max_cycles)
    return b


class Ports(unittest.TestCase):
    def test_output_and_events(self):
        events = []

        def setup(b):
            b.gpio.on_output = lambda p, bit, lvl, cpu: events.append((p, bit, lvl))
        b = board_run("sbi DDRB, 5\nsbi PORTB, 5\ncbi PORTB, 5\nsbi PINB, 5" + HALT,
                      setup=setup)
        self.assertEqual(events, [("B", 5, 0), ("B", 5, 1), ("B", 5, 0), ("B", 5, 1)])
        self.assertEqual(b.gpio.level("B", 5), 1)

    def test_pin_write_toggles_port(self):
        b = board_run("ldi r16, 0x0F\nout PORTD, r16\nldi r16, 0x05\nout PIND, r16" + HALT)
        self.assertEqual(b.cpu.data[0x2B], 0x0A)

    def test_inputs_and_pullups(self):
        def setup(b):
            b.gpio.set_input("D", 2, 1)
        b = board_run("ldi r16, 0x10\nout PORTD, r16\nin r17, PIND" + HALT, setup=setup)
        self.assertEqual(b.cpu.r[17], 0x14)       # PD4 pulled up, PD2 driven high

    def test_pull_up_disable(self):
        b = board_run("ldi r16, 0x10\nout PORTD, r16\nldi r16, 0x10\nout MCUCR, r16\n"
                      "in r17, PIND" + HALT)
        self.assertEqual(b.cpu.r[17], 0)

    def test_sbic_on_input(self):
        def setup(b):
            b.gpio.set_input("B", 0, 1)
        b = board_run("sbic PINB, 0\nldi r16, 1\nsbis PINB, 0\nldi r17, 1" + HALT, setup=setup)
        self.assertEqual((b.cpu.r[16], b.cpu.r[17]), (1, 0))


class ExternalInterrupts(unittest.TestCase):
    SRC = """
        jmp main
        jmp int0_isr
        .org 0x06
        jmp pcint0_isr
    main:
        ldi r16, (1 << ISC01)           ; INT0 on a falling edge
        sts EICRA, r16
        ldi r16, (1 << INT0)
        out EIMSK, r16
        ldi r16, (1 << PCIE0)
        sts PCICR, r16
        ldi r16, (1 << PCINT1)
        sts PCMSK0, r16
        sei
    loop:
        rjmp loop
    int0_isr:
        inc r20
        reti
    pcint0_isr:
        inc r21
        reti
    """

    def test_edges(self):
        b = Board()
        b.cpu.load(assemble(self.SRC).binary())
        b.gpio.set_input("D", 2, 1)
        b.cpu.run(max_cycles=200)
        b.gpio.set_input("D", 2, 0)             # falling: counts
        b.cpu.run(max_cycles=200)
        b.gpio.set_input("D", 2, 1)             # rising: ignored
        b.cpu.run(max_cycles=200)
        b.gpio.set_input("B", 1, 1)             # pin change
        b.cpu.run(max_cycles=200)
        b.gpio.set_input("B", 1, 0)             # pin change
        b.cpu.run(max_cycles=200)
        b.gpio.set_input("B", 2, 1)             # not in the mask
        b.cpu.run(max_cycles=200)
        self.assertEqual((b.cpu.r[20], b.cpu.r[21]), (1, 2))


class Serial(unittest.TestCase):
    def test_frame_timing(self):
        # Two back-to-back bytes: the second waits a full frame for the
        # shift register. 9600 baud = 16 * 104 cycles per bit, 10 bits.
        src = """
            ldi r16, 103
            sts UBRR0L, r16
            ldi r16, (1 << TXEN0)
            sts UCSR0B, r16
            ldi r16, 'A'
            sts UDR0, r16
            sts UDR0, r16
            lds r17, UCSR0A          ; buffer full: UDRE0 clear
        wait: lds r18, UCSR0A
            sbrs r18, TXC0
            rjmp wait
            break
        """
        b = board_run(src)
        self.assertEqual(bytes(b.usart.sent), b"AA")
        self.assertFalse(b.cpu.r[17] & 0x20)
        frame = 10 * 16 * 104
        self.assertGreaterEqual(b.cpu.cycles, 2 * frame)
        self.assertLess(b.cpu.cycles, 2 * frame + 40)

    def test_transmit_off_loses_bytes(self):
        b = board_run("ldi r16, 'A'\nsts UDR0, r16" + HALT)
        self.assertEqual(bytes(b.usart.sent), b"")

    def test_output_finishes_after_stop(self):
        b = board_run("ldi r16, 8\nsts UCSR0B, r16\nldi r16, 'Z'\nsts UDR0, r16" + HALT)
        self.assertEqual(bytes(b.usart.sent), b"Z")

    def test_receive_interrupt(self):
        src = """
            jmp main
            .org URXCaddr
            jmp rx
        main:
            ldi r16, (1 << RXEN0) | (1 << RXCIE0)
            sts UCSR0B, r16
            ldi XL, low(0x100)
            ldi XH, high(0x100)
            sei
        loop: rjmp loop
        rx: lds r16, UDR0
            st X+, r16
            reti
        """
        b = board_run(src, setup=lambda b: b.usart.feed(b"xyz"))
        self.assertEqual(bytes(b.cpu.data[0x100:0x103]), b"xyz")
        self.assertEqual(b.cpu.stop_reason, "halted")   # nothing left to wake it


class Eeprom(unittest.TestCase):
    WRITE = """
        ldi r16, 0x12
        out EEARL, r16
        ldi r16, 0x55
        out EEDR, r16
        sbi EECR, EEMPE
        sbi EECR, EEPE
    w:  sbic EECR, EEPE
        rjmp w
        sbi EECR, EERE
        in r20, EEDR
    """

    def test_write_then_read(self):
        b = board_run(self.WRITE + HALT)
        self.assertEqual(b.cpu.eeprom[0x12], 0x55)
        self.assertEqual(b.cpu.r[20], 0x55)
        self.assertGreater(b.cpu.cycles, int(3.4e-3 * 16e6))

    def test_write_needs_master_enable(self):
        src = self.WRITE.replace("sbi EECR, EEMPE\n", "")
        b = board_run(src + HALT)
        self.assertEqual(b.cpu.eeprom[0x12], 0xFF)

    def test_master_enable_times_out(self):
        src = self.WRITE.replace("sbi EECR, EEPE", "nop\nnop\nnop\nnop\nsbi EECR, EEPE")
        b = board_run(src + HALT)
        self.assertEqual(b.cpu.eeprom[0x12], 0xFF)


class Sleep(unittest.TestCase):
    def test_sleep_wakes_on_serial_input(self):
        src = """
            jmp main
            .org URXCaddr
            jmp rx
        main:
            ldi r16, (1 << RXEN0) | (1 << RXCIE0)
            sts UCSR0B, r16
            ldi r16, (1 << SE)
            out SMCR, r16
            sei
        again: sleep
            inc r21
            rjmp again
        rx: lds r20, UDR0
            reti
        """
        b = board_run(src, setup=lambda b: b.usart.feed(b"ab"))
        self.assertEqual((b.cpu.r[20], b.cpu.r[21]), (ord("b"), 2))
        self.assertEqual(b.cpu.stop_reason, "sleep")
        self.assertLess(b.cpu.instructions, 40)          # time skipped, not stepped


if __name__ == "__main__":
    unittest.main()
