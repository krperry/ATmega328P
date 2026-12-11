/* Greets the user by name: printf, fgets and string handling. */
#include <string.h>
#include "uart.h"

int main(void)
{
    char name[32];
    uart_init();
    printf("Hello from C!\n");
    printf("Name? ");
    if (fgets(name, sizeof name, stdin)) {
        name[strcspn(name, "\n")] = 0;
        printf("Hi, %s. Your name has %u letters.\n", name, (unsigned)strlen(name));
    }
    return 0;
}
