; analog.asm -- read analog input A0 and print the reading over serial.
;
; The ADC compares A0 with the 5 V supply and gives a number from 0 to
; 1023. The program prints it in decimal, then stops.
;
; Run it:   python -m atmega328p run examples/analog.asm --adc A0=2.5
; Prints:   A0 = 512

.include "m328Pdef.inc"

.equ    F_CPU = 16000000
.equ    BAUD  = 9600
.equ    UBRR  = F_CPU / (16 * BAUD) - 1

        .org  0
        rjmp  reset

reset:  ldi   r16, high(RAMEND)
        out   SPH, r16
        ldi   r16, low(RAMEND)
        out   SPL, r16

        ldi   r16, high(UBRR)                ; serial port, as in hello.asm
        sts   UBRR0H, r16
        ldi   r16, low(UBRR)
        sts   UBRR0L, r16
        ldi   r16, (1 << TXEN0)
        sts   UCSR0B, r16

        ldi   r16, (1 << REFS0)              ; reference AVCC, channel 0 (A0)
        sts   ADMUX, r16
        ldi   r16, (1 << ADEN) | (1 << ADSC) | 7   ; on, start, clock / 128
        sts   ADCSRA, r16
wait:   lds   r16, ADCSRA                    ; ADSC stays 1 until it is done
        sbrc  r16, ADSC
        rjmp  wait
        lds   r24, ADCL                      ; low byte first: it locks the
        lds   r25, ADCH                      ; result until ADCH is read

        ldi   ZL, low(2*label)
        ldi   ZH, high(2*label)
        rcall puts
        rcall putdec                         ; r25:r24 in decimal
        ldi   r16, 13
        rcall putc
        ldi   r16, 10
        rcall putc
done:   rjmp  done

; puts: send the zero-terminated text at byte address Z in flash.
puts:   lpm   r16, Z+
        tst   r16
        breq  puts_end
        rcall putc
        rjmp  puts
puts_end:
        ret

; putdec: send r25:r24 (0 to 65535) in decimal, without leading zeros.
; Divides by 10000, 1000, 100 and 10 by repeated subtraction.
putdec: clr   r19                            ; 0 until a digit has been sent
        ldi   r22, low(10000)
        ldi   r23, high(10000)
        rcall digit
        ldi   r22, low(1000)
        ldi   r23, high(1000)
        rcall digit
        ldi   r22, 100
        clr   r23
        rcall digit
        ldi   r22, 10
        rcall digit
        ldi   r16, '0'                       ; the last digit is always sent
        add   r16, r24
        rjmp  putc

; digit: send r25:r24 / r23:r22 as one digit, and leave the remainder.
digit:  ldi   r16, '0'
dloop:  cp    r24, r22
        cpc   r25, r23
        brlo  dsend
        sub   r24, r22
        sbc   r25, r23
        inc   r16
        rjmp  dloop
dsend:  cpi   r16, '0'
        brne  dput
        tst   r19                            ; a leading zero: skip it
        breq  dret
dput:   ser   r19
        rcall putc
dret:   ret

; putc: send r16 when the port is free.
putc:   lds   r17, UCSR0A
        sbrs  r17, UDRE0
        rjmp  putc
        sts   UDR0, r16
        ret

label:  .db   "A0 = ", 0
