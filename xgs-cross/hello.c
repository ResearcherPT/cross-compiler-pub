/*
 * hello.c — minimal test binary for VNPT XSW240-N (050-XGS) (AArch64, glibc)
 * Build: aarch64-linux-gnu-gcc -march=armv8-a+crc -mcpu=cortex-a53 -O2 -o hello hello.c
 *     or: make
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/utsname.h>

int main(void) {
    struct utsname uts;
    uname(&uts);

    printf("=== XGS Cross-Compile Test ===\n");
    printf("Hello from aarch64!\n");
    printf("Sysname:  %s\n", uts.sysname);
    printf("Nodename: %s\n", uts.nodename);
    printf("Release:  %s\n", uts.release);
    printf("Machine:  %s\n", uts.machine);
    printf("PID:      %d\n", (int)getpid());
    printf("UID:      %d\n", (int)getuid());

    /* Check byte order (XGS modem is little-endian ARM AArch64) */
    unsigned int x = 0x12345678;
    unsigned char *b = (unsigned char *)&x;
    printf("endian  : %s (%02x %02x %02x %02x)\n",
           (b[0] == 0x12) ? "big-endian" : "little-endian",
           b[0], b[1], b[2], b[3]);

    /* Pointer size confirms 64-bit */
    printf("ptr size: %zu bytes (%d-bit)\n",
           sizeof(void *), (int)(sizeof(void *) * 8));

    printf("==============================\n");
    return 0;
}
