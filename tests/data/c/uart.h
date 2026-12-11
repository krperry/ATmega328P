/* Serial port as stdin/stdout at 9600 baud, for the test programs. */
#include <avr/io.h>
#include <stdio.h>

static int uart_putchar(char c, FILE *stream)
{
    (void)stream;
    loop_until_bit_is_set(UCSR0A, UDRE0);
    UDR0 = c;
    return 0;
}

static int uart_getchar(FILE *stream)
{
    (void)stream;
    loop_until_bit_is_set(UCSR0A, RXC0);
    return UDR0;
}

static FILE uart = FDEV_SETUP_STREAM(uart_putchar, uart_getchar, _FDEV_SETUP_RW);

static void uart_init(void)
{
    UBRR0 = F_CPU / 16 / 9600 - 1;
    UCSR0B = _BV(TXEN0) | _BV(RXEN0);
    stdout = stdin = &uart;
}
