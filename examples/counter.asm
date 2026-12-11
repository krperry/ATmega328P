; counter.asm -- count seconds on the serial port, using a timer
; interrupt and sleep mode.
;
; Timer 0 interrupts every millisecond. The interrupt routine counts the
; milliseconds and, every 1000 of them, sets a flag. The main program
; sleeps until an interrupt wakes it, then prints the count when the
; flag is set. It stops after 5 seconds.
;
; Run it:  python -m atmega328p run examples/counter.asm

.include "m328Pdef.inc"

.equ    UBRR = 16000000 / (16 * 9600) - 1
.def    ms_lo   = r24                        ; milliseconds this second
.def    ms_hi   = r25
.def    seconds = r20
.def    flag    = r21                        ; set by the ISR each second

        .org  0
        rjmp  reset
        .org  OC0Aaddr                       ; Timer 0 compare match A
        rjmp  tick

reset:  ldi   r16, high(RAMEND)
        out   SPH, r16
        ldi   r16, low(RAMEND)
        out   SPL, r16
        ldi   r16, low(UBRR)                 ; serial port, 9600 baud
        sts   UBRR0L, r16
        ldi   r16, (1 << TXEN0)
        sts   UCSR0B, r16

        ldi   r16, 249                       ; 16 MHz / 64 / 250 = 1 kHz
        out   OCR0A, r16
        ldi   r16, (1 << WGM01)              ; CTC mode
        out   TCCR0A, r16
        ldi   r16, (1 << CS01) | (1 << CS00) ; clock / 64
        out   TCCR0B, r16
        ldi   r16, (1 << OCIE0A)
        sts   TIMSK0, r16

        clr   seconds
        clr   flag
        clr   ms_lo
        clr   ms_hi
        ldi   r16, (1 << SE)                 ; idle sleep mode
        out   SMCR, r16
        sei

main:   sleep                                ; wait for an interrupt
        tst   flag
        breq  main
        clr   flag
        inc   seconds
        mov   r16, seconds                   ; print "N s"
        subi  r16, -'0'
        rcall putc
        ldi   r16, ' '
        rcall putc
        ldi   r16, 's'
        rcall putc
        ldi   r16, 10
        rcall putc
        cpi   seconds, 5
        brne  main
        cli                                  ; done: sleep for good
        sleep

; tick: runs every millisecond.
tick:   push  r16
        in    r16, SREG                      ; an ISR must save SREG
        adiw  ms_lo, 1
        cpi   ms_lo, low(1000)
        brne  tick_done
        cpi   ms_hi, high(1000)
        brne  tick_done
        clr   ms_lo
        clr   ms_hi
        ldi   flag, 1
tick_done:
        out   SREG, r16
        pop   r16
        reti

putc:   lds   r17, UCSR0A
        sbrs  r17, UDRE0
        rjmp  putc
        sts   UDR0, r16
        ret
