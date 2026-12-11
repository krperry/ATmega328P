/* Counts how many times it has run, in EEPROM, and remembers a word. */
#include <avr/eeprom.h>
#include "uart.h"

uint8_t EEMEM boots;
char EEMEM word[8];

int main(void)
{
    char buf[8];
    uart_init();
    uint8_t n = eeprom_read_byte(&boots);
    if (n == 0xFF)
        n = 0;                     /* erased EEPROM */
    eeprom_read_block(buf, word, sizeof buf);
    buf[sizeof buf - 1] = 0;
    printf("run %u, word '%s'\n", n + 1, n ? buf : "");
    eeprom_write_byte(&boots, n + 1);
    eeprom_write_block("avr", word, 4);
    return 0;
}
