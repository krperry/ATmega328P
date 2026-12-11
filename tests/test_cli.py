import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atmega328p.cli import main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def run_cli(*argv, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    env = {k: v for k, v in os.environ.items() if k != "ATMEGA328P_ACCESSIBLE"}
    with mock.patch.dict(os.environ, env, clear=True), \
            mock.patch("sys.stdin", io.StringIO(stdin)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name: str, text: str) -> str:
        path = self.dir / name
        path.write_text(text)
        return str(path)

    def test_run_debug_console(self):
        code, out, err = run_cli("run", str(EXAMPLES / "hello_debug.asm"),
                                 "--debug-console")
        self.assertEqual(code, 0)
        self.assertEqual(out, "Hello from the ATmega328P!\n")
        self.assertIn("stopped: halted", err)

    def test_run_accessible(self):
        code, out, err = run_cli("-a", "run", str(EXAMPLES / "hello_debug.asm"),
                                 "--debug-console")
        self.assertEqual(out, "Output: Hello from the ATmega328P!\n")
        self.assertIn("Stopped: the program jumped to itself", err)
        self.assertIn("Program counter: word hex 0007, label done.", err)

    def test_accessible_environment_variable(self):
        with mock.patch.dict(os.environ, {"ATMEGA328P_ACCESSIBLE": "1"}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                main(["run", str(EXAMPLES / "hello_debug.asm"), "--debug-console"])
        self.assertTrue(out.getvalue().startswith("Output: "))

    def test_trace(self):
        _, _, err = run_cli("run", str(EXAMPLES / "hello_debug.asm"), "-t", "-q")
        self.assertIn("0002  9105       lpm r16, Z+", err)
        _, _, err = run_cli("-a", "run", str(EXAMPLES / "hello_debug.asm"), "-t", "-q")
        self.assertIn("Step 1, at word hex 0000: ldi r30, 0x10. Load hex 10, 16 into r30. "
                      "Result: r30 became hex 10, 16.", err)

    def test_asm_hex_and_run_hex(self):
        src = self.write("p.asm", "ldi r16, 'A'\nout GPIOR0, r16\nh: rjmp h\n"
                                  ".eseg\n.db 1, 2\n")
        code, out, _ = run_cli("asm", src)
        self.assertEqual(code, 0)
        self.assertIn("wrote 6 bytes of flash", out)
        self.assertTrue((self.dir / "p.hex").exists())
        self.assertTrue((self.dir / "p.eep").exists())
        code, out, _ = run_cli("run", str(self.dir / "p.hex"), "--debug-console", "-q")
        self.assertEqual(out, "A\n")

    def test_asm_bin(self):
        src = self.write("p.asm", "nop\nh: rjmp h\n")
        run_cli("asm", src, "-f", "bin")
        self.assertEqual((self.dir / "p.bin").read_bytes(), b"\x00\x00\xff\xcf")

    def test_listing(self):
        src = self.write("p.asm", "start: ldi r16, 1\n")
        _, out, _ = run_cli("asm", src, "-l")
        self.assertIn("0000  E001", out)
        self.assertIn("start                0x0000", out)
        _, out, _ = run_cli("-a", "asm", src, "-l")
        self.assertIn("Line 1, word hex 0000, words E001: start: ldi r16, 1", out)

    def test_disasm(self):
        _, out, _ = run_cli("disasm", str(EXAMPLES / "hello_debug.asm"), "-n", "3")
        self.assertEqual(out.splitlines()[:2], ["0000  E1E0       ldi r30, 0x10",
                                                "0001  E0F0       ldi r31, 0x00"])
        self.assertIn("next:", out)

    def test_errors(self):
        src = self.write("bad.asm", "ldi r1, 5\n")
        code, _, err = run_cli("asm", src)
        self.assertEqual(code, 1)
        self.assertIn("bad.asm:1: ldi needs a register from r16 to r31", err)
        code, _, err = run_cli("run", self.write("e.asm", "nop\n"))
        self.assertIn("erased flash", err)

    def test_uno_target(self):
        src = self.write("big.asm", ".org 0x3F00\nnop\n")
        code, _, err = run_cli("asm", src, "--target", "uno")
        self.assertEqual(code, 1)
        self.assertIn("bootloader", err)


class SerialAndPins(unittest.TestCase):
    def test_hello_serial(self):
        code, out, err = run_cli("run", str(EXAMPLES / "hello.asm"))
        self.assertEqual(out, "Hello from the ATmega328P!\r\n")
        self.assertIn("serial: 28 bytes sent at 9615 baud", err)

    def test_echo_input(self):
        _, out, _ = run_cli("run", str(EXAMPLES / "echo.asm"), "-q",
                            "--input", "abc, xyz.\\n")
        self.assertEqual(out, "ABC, XYZ.\n")

    def test_accessible_serial(self):
        _, out, err = run_cli("-a", "run", str(EXAMPLES / "hello.asm"))
        self.assertEqual(out, "Output: Hello from the ATmega328P!\n")
        self.assertIn("Serial port sent 28 bytes at 9615 baud.", err)

    def test_pins_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.asm"
            path.write_text("sbi DDRB, 5\nsbi PORTB, 5\nh: rjmp h\n")
            _, out, err = run_cli("run", str(path), "--pins")
            self.assertIn("PB5 (LED) -> low", out)
            self.assertIn("PB5 (LED) -> high", out)
            self.assertIn("outputs: PB5=1", err)
            _, out, _ = run_cli("-a", "run", str(path), "--pins", "-q")
            self.assertIn("Pin PB5, the Uno's LED, Arduino pin 13, went high at "
                          "0.000000 seconds.", out)

    def test_input_pin_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.asm"
            path.write_text("in r16, PIND\nh: rjmp h\n")
            _, _, err = run_cli("run", str(path), "--pin", "PD2=1", "--pin", "PD7")
            self.assertIn("R16-R23: 84", err)

    def test_eeprom_file(self):
        hex_file = str(Path(__file__).parent / "data" / "c" / "eeprom.hex")
        with tempfile.TemporaryDirectory() as tmp:
            eep = str(Path(tmp) / "store.eep")
            _, out, _ = run_cli("run", hex_file, "-q", "--eeprom", eep)
            self.assertEqual(out, "run 1, word ''\n")
            _, out, _ = run_cli("run", hex_file, "-q", "--eeprom", eep)
            self.assertEqual(out, "run 2, word 'avr'\n")


class TimerExamples(unittest.TestCase):
    def test_blink_time_limit(self):
        _, out, err = run_cli("run", str(EXAMPLES / "blink.asm"), "--pins", "--time", "1.2")
        self.assertEqual([ln.split("]")[0].strip("[ s") for ln in out.splitlines()],
                         ["0.000000", "0.500000", "1.000000"])
        self.assertIn("stopped: cycle limit", err)

    def test_counter(self):
        _, out, _ = run_cli("run", str(EXAMPLES / "counter.asm"), "-q")
        self.assertEqual(out, "1 s\n2 s\n3 s\n4 s\n5 s\n")

    def test_accessible_trace_of_interrupts(self):
        code, out, err = run_cli("-a", "run", str(EXAMPLES / "blink.asm"), "--pins",
                                 "--time", "0.6", "-t")
        self.assertIn("Step 17: interrupt TIMER1_COMPA taken. The return address, "
                      "word hex 0029, label idle, was pushed, interrupts were disabled, "
                      "and the CPU jumped to the vector at word hex 0016.", err)
        self.assertIn("sbi PINB, 5. Toggle bit 5 of PORTB.", err)
        self.assertIn("waited 7999978 cycles for an interrupt", err)
        self.assertIn("the high byte is held in the TEMP register", err)

    def test_held_output_follows_its_step(self):
        # stdout and stderr are captured separately here, so check that the
        # console holds lines during a narrated step and releases them after.
        import io as _io
        from atmega328p.cli import Console
        buf = _io.StringIO()
        c = Console(buf, accessible=True)
        c.hold()
        c.message("pin went high")
        self.assertEqual(buf.getvalue(), "")
        c.release()
        self.assertEqual(buf.getvalue(), "pin went high\n")

    def test_pwm_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.asm"
            path.write_text("sbi DDRD, 6\nldi r16, 127\nout OCR0A, r16\n"
                            "ldi r16, (1<<COM0A1)|(1<<WGM01)|(1<<WGM00)\nout TCCR0A, r16\n"
                            "ldi r16, 1\nout TCCR0B, r16\nbreak\n")
            _, _, err = run_cli("run", str(path))
            self.assertIn("pwm: PD6 (OC0A) 50.0% at 62500 Hz", err)
            _, _, err = run_cli("-a", "run", str(path))
            self.assertIn("Pin PD6 carries PWM from OC0A: high 50.0 percent of the "
                          "time at 62500 hertz.", err)


class AnalogAndWatchdog(unittest.TestCase):
    def test_analog_example(self):
        code, out, err = run_cli("run", str(EXAMPLES / "analog.asm"), "--adc", "A0=2.5",
                                 "-q")
        self.assertEqual(code, 0)
        self.assertEqual(out, "A0 = 512\r\n")

    def test_bad_adc_option(self):
        code, out, err = run_cli("run", str(EXAMPLES / "analog.asm"), "--adc", "A9=1")
        self.assertEqual(code, 1)
        self.assertIn("ADC channel must be 0 to 7", err)

    def test_watchdog_reset_is_announced(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "wd.asm"
            src.write_text("ldi r17, 8\nsts WDTCSR, r17\nidle: rjmp idle\n")
            code, out, err = run_cli("-a", "run", str(src), "--time", "0.02")
        self.assertIn("The chip was reset by the watchdog at 0.016000 seconds.", out)
        self.assertIn("The watchdog reset the chip once.", err)


class Debugger(unittest.TestCase):
    def test_session(self):
        script = "\n".join([
            "b done", "c", "r", "u 0 2", "m 100 4", "w 120", "s 2", "reset", "s", "q"])
        code, out, _ = run_cli("debug", str(EXAMPLES / "hello_debug.asm"),
                               "--debug-console", stdin=script)
        self.assertEqual(code, 0)
        self.assertIn("breakpoint set at 0007", out)
        self.assertIn("Hello from the ATmega328P!", out)
        self.assertIn("-- breakpoint", out)
        self.assertIn("next 0007  done: rjmp done", out)
        self.assertIn(" 0001               ldi r31, 0x00", out)
        self.assertIn("watchpoint set at 0120", out)

    def test_step_over_and_finish(self):
        src = ("rcall sub\nldi r17, 1\nh: rjmp h\n"
               "sub: ldi r16, 5\nrcall inner\nret\ninner: inc r16\nret\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.asm"
            path.write_text(src)
            _, out, _ = run_cli("debug", str(path), stdin="n\nq\n")
            self.assertIn("next 0001  ldi r17, 0x01", out)
            self.assertIn("R16-R23: 06", out)
            _, out, _ = run_cli("debug", str(path), stdin="s\ns\nfin\nq\n")
            self.assertIn("-- returned", out)
            self.assertIn("next 0001  ldi r17, 0x01", out)

    def test_pin_and_send(self):
        _, out, _ = run_cli("debug", str(EXAMPLES / "echo.asm"),
                            stdin="pin PD2 1\npin\nsend hi.\\n\nc\nq\n")
        self.assertIn("PD2: input 1", out)
        self.assertIn("port D: pins=04", out)
        self.assertIn("queued 4 bytes", out)
        self.assertIn("HI.", out)

    def test_irq_and_timers(self):
        _, out, _ = run_cli("debug", str(EXAMPLES / "blink.asm"),
                            stdin="b idle\nc\nirq\ntimers\nq\n")
        self.assertIn("I=1", out)
        self.assertIn("11 TIMER1_COMPA   enabled", out)
        self.assertIn("Timer 1: CTC, clk/256", out)
        _, out, _ = run_cli("-a", "debug", str(EXAMPLES / "blink.asm"),
                            stdin="b idle\nc\nirq\ntimers\nq\n")
        self.assertIn("TIMER1_COMPA, vector 11 at word hex 0016: enabled, flag clear.", out)
        self.assertIn("Timer 1 is running in CTC mode at clock divided by 256.", out)

    def test_accessible_session(self):
        _, out, _ = run_cli("-a", "debug", str(EXAMPLES / "hello_debug.asm"),
                            stdin="s\nb zz\nq\n")
        self.assertIn("ATmega328P debugger. Type h for help.", out)
        self.assertIn("Step 1, at word hex 0000: ldi r30, 0x10.", out)
        self.assertIn("Bad arguments:", out)


if __name__ == "__main__":
    unittest.main()
