#include <stdio.h>
#include <unistd.h>

int main() {
    printf("[+] Hello from ARM modem\n");

    printf("[+] PID: %d\n", getpid());

    FILE *f = fopen("/proc/version", "r");
    if (f) {
        char buf[256];
        fgets(buf, sizeof(buf), f);
        printf("[+] Kernel: %s\n", buf);
        fclose(f);
    } else {
        printf("[-] Cannot read /proc/version\n");
    }

    return 0;
}
