/* Exercises compiler and library code: recursion, 32- and 64-bit
 * arithmetic, signed division, qsort through function pointers,
 * software floating point, printf formats, strtol and a CRC. */
#include <stdint.h>
#include <stdlib.h>
#include <math.h>
#include <util/crc16.h>
#include "uart.h"

static uint32_t fib(uint8_t n)
{
    return n < 2 ? n : fib(n - 1) + fib(n - 2);
}

static int compare(const void *a, const void *b)
{
    int x = *(const int *)a, y = *(const int *)b;
    return (x > y) - (x < y);
}

int main(void)
{
    char buf[16];
    uart_init();

    printf("fib(20)=%lu\n", fib(20));

    volatile uint32_t a = 123456789UL;
    printf("a*7=%lu a/7=%lu a%%7=%lu\n", a * 7, a / 7, a % 7);

    volatile int32_t s = -1000000L;
    printf("s/7=%ld s%%7=%ld\n", s / 7, s % 7);

    volatile uint64_t x = 0xFFFFFFFFULL;
    uint64_t big = x * x;
    printf("big=%lu:%lu\n", (uint32_t)(big >> 32), (uint32_t)big);

    int v[] = {5, -3, 9, 0, 2, -8, 7};
    qsort(v, 7, sizeof v[0], compare);
    for (uint8_t i = 0; i < 7; i++)
        printf("%d ", v[i]);
    printf("\n");

    volatile float two = 2.0f;
    printf("sqrt2=%s\n", dtostrf(sqrtf(two), 0, 5, buf));
    volatile float t = 22.0f, seven = 7.0f;
    printf("22/7=%s\n", dtostrf(t / seven, 0, 4, buf));

    printf("%x %X %o [%5d] [%-5d]\n", 48879u, 48879u, 8, 42, 42);
    printf("%ld\n", strtol("-12345", 0, 10) * 2);

    uint16_t crc = 0;
    for (const char *p = "123456789"; *p; p++)
        crc = _crc16_update(crc, *p);
    printf("crc=%04X\n", crc);
    return 0;
}
