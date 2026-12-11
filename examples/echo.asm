; echo.asm -- read lines from the serial port and send them back in
; capitals. A full stop ends the program.
;
; Run it:  python -m atmega328p run examples/echo.asm --input "hello.\n"

.include "m328Pdef.inc"

.equ    UBRR = 16000000 / (16 * 9600) - 1

        .org  0
        rjmp  reset

reset:  ldi   r16, high(RAMEND)
        out   SPH, r16
        ldi   r16, low(RAMEND)
        out   SPL, r16
        ldi   r16, low(UBRR)
        sts   UBRR0L, r16
        ldi   r16, (1 << RXEN0) | (1 << TXEN0)
        sts   UCSR0B, r16

loop:   rcall getc
        cpi   r16, '.'                      ; full stop: finish
        breq  finish
        cpi   r16, 'a'                      ; lower-case letter?
        brlo  send
        cpi   r16, 'z' + 1
        brsh  send
        subi  r16, 'a' - 'A'                ; make it a capital
send:   rcall putc
        rjmp  loop

finish: rcall putc
        ldi   r16, 10
        rcall putc
done:   rjmp  done

getc:   lds   r17, UCSR0A                   ; wait for a byte to arrive
        sbrs  r17, RXC0
        rjmp  getc
        lds   r16, UDR0
        ret

putc:   lds   r17, UCSR0A                   ; wait until we can send
        sbrs  r17, UDRE0
        rjmp  putc
        sts   UDR0, r16
        ret
