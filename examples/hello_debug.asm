; hello_debug.asm -- print a string through the emulator's debug console.
; Run with:  python -m atmega328p run examples/hello_debug.asm --debug-console
;
; The debug console is an emulator feature: every byte written to the
; spare register GPIOR0 is printed. A real chip just stores the byte, so
; use examples/hello.asm (which uses the serial port) on real hardware.

.include "m328Pdef.inc"

        .org  0
        ldi   ZL, low(2*message)    ; Z = byte address of the message
        ldi   ZH, high(2*message)
next:   lpm   r16, Z+               ; read one character from flash
        tst   r16                   ; zero marks the end
        breq  done
        out   GPIOR0, r16           ; print it
        rjmp  next
done:   rjmp  done                  ; no HALT on the AVR: loop forever

message: .db  "Hello from the ATmega328P!", 10, 0
