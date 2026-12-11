; blink.asm -- blink the Uno's LED (PB5, Arduino pin 13) once a second.
;
; Timer 1 runs in CTC mode and raises an interrupt every half second;
; the interrupt routine toggles the LED. The main program just waits.
;
; Run it:     python -m atmega328p run examples/blink.asm --pins --time 3
; Real Uno:   python -m atmega328p asm examples/blink.asm --target uno
;             avrdude -p m328p -c arduino -P COM3 -b 115200 -U flash:w:examples/blink.hex

.include "m328Pdef.inc"

.equ    F_CPU    = 16000000
.equ    PRESCALE = 256
.equ    TICKS    = F_CPU / PRESCALE / 2      ; 31250 timer clocks = 0.5 s

        .org  0
        rjmp  reset
        .org  OC1Aaddr                       ; Timer 1 compare match A
        rjmp  toggle

reset:  ldi   r16, high(RAMEND)              ; stack
        out   SPH, r16
        ldi   r16, low(RAMEND)
        out   SPL, r16

        sbi   DDRB, DDB5                     ; LED pin is an output

        ldi   r16, high(TICKS - 1)           ; count 0 .. TICKS-1, then match
        sts   OCR1AH, r16                    ; (high byte first: it goes
        ldi   r16, low(TICKS - 1)            ;  through the TEMP register)
        sts   OCR1AL, r16
        ldi   r16, (1 << WGM12) | (1 << CS12)  ; CTC mode, clock / 256
        sts   TCCR1B, r16
        ldi   r16, (1 << OCIE1A)             ; interrupt on compare match A
        sts   TIMSK1, r16
        sei

idle:   rjmp  idle                           ; everything happens in toggle

toggle: sbi   PINB, PINB5                    ; writing 1 to PINB5 flips PB5
        reti
