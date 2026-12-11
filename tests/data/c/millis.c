/* Arduino-style millis() from a Timer 0 interrupt: toggles the LED every
 * 250 ms by polling millis(), then busy-waits 10 ms with _delay_ms and
 * prints the count. Tests compiled ISR code (register saving, SREG,
 * a volatile 32-bit counter read with interrupts off). */
#include <avr/interrupt.h>
#include <util/atomic.h>
#include <util/delay.h>
#include "uart.h"

static volatile uint32_t ms;

ISR(TIMER0_COMPA_vect)
{
    ms++;
}

static uint32_t millis(void)
{
    uint32_t m;
    ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { m = ms; }
    return m;
}

int main(void)
{
    uart_init();
    OCR0A = 249;                          /* 16 MHz / 64 / 250 = 1 kHz */
    TCCR0A = _BV(WGM01);                  /* CTC */
    TCCR0B = _BV(CS01) | _BV(CS00);       /* clock / 64 */
    TIMSK0 = _BV(OCIE0A);
    DDRB |= _BV(PB5);
    sei();

    for (uint8_t i = 0; i < 4; i++) {
        uint32_t start = millis();
        while (millis() - start < 250)
            ;
        PINB = _BV(PB5);                  /* toggle the LED */
    }
    _delay_ms(10);
    printf("ms=%lu\n", millis());
    return 0;
}
