/*
 * hello.c — minimal test binary for VNPT HG1040-H (MIPS 34Kc, uClibc)
 * Build: mips-linux-uclibc-gcc -march=mips32r2 -O2 -static -o hello hello.c
 *     or: make
 */
#include <stdio.h>
#include <string.h>
#include <sys/utsname.h>

int main(void)
{
    struct utsname u;

    printf("Hello from MIPS!\n");

    if (uname(&u) == 0) {
        printf("sysname  : %s\n", u.sysname);
        printf("nodename : %s\n", u.nodename);
        printf("release  : %s\n", u.release);
        printf("machine  : %s\n", u.machine);
    }

    /* Check byte order (H modem is big-endian MIPS) */
    unsigned int x = 0x12345678;
    unsigned char *b = (unsigned char *)&x;
    printf("endian   : %s (%02x %02x %02x %02x)\n",
           (b[0] == 0x12) ? "big-endian" : "little-endian",
           b[0], b[1], b[2], b[3]);

    /* Pointer size confirms 32-bit */
    printf("ptr size : %zu bytes (%d-bit)\n",
           sizeof(void *), (int)(sizeof(void *) * 8));

    return 0;
}
