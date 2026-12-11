; hello.asm -- print a message on the serial port (USART0) at 9600 baud.
;
; Run it:      python -m atmega328p run examples/hello.asm
; Real Uno:    python -m atmega328p asm examples/hello.asm --target uno
;              avrdude -p m328p -c arduino -P COM3 -b 115200 -U flash:w:examples/hello.hex
;              then open a serial monitor at 9600 baud.

.include "m328Pdef.inc"

.equ    F_CPU = 16000000
.equ    BAUD  = 9600
.equ    UBRR  = F_CPU / (16 * BAUD) - 1     ; 103: the baud-rate divider

        .org  0
        rjmp  reset

reset:  ldi   r16, high(RAMEND)             ; set up the stack
        out   SPH, r16
        ldi   r16, low(RAMEND)
        out   SPL, r16

        ldi   r16, high(UBRR)               ; serial port: 9600 baud,
        sts   UBRR0H, r16                   ; 8 data bits, no parity,
        ldi   r16, low(UBRR)                ; 1 stop bit (the reset default)
        sts   UBRR0L, r16
        ldi   r16, (1 << TXEN0)             ; turn on the transmitter
        sts   UCSR0B, r16

        ldi   ZL, low(2*message)            ; Z = byte address of the text
        ldi   ZH, high(2*message)
next:   lpm   r16, Z+                       ; next character
        tst   r16                           ; zero ends the text
        breq  done
        rcall putc
        rjmp  next

done:   rjmp  done                          ; stop here (there is no HALT)

; putc: send the character in r16, waiting until the port is free.
putc:   lds   r17, UCSR0A
        sbrs  r17, UDRE0                    ; data register empty?
        rjmp  putc                          ; no: keep waiting
        sts   UDR0, r16
        ret

message: .db  "Hello from the ATmega328P!", 13, 10, 0
