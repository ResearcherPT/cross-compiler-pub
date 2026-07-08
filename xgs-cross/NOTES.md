# VNPT 050-XGS — Cross-Compile & Dev Notes

**Collected**: 2026-04-21  
**Model**: VNPT XSW240-N (050-XGS)  
**Access**: Telnet `admin@YOUR_MODEM_IP` port 23  
**Telnet auth**: Standard login: prompt, send username, then password

---

## 1. Hardware

| Field          | Value |
|----------------|-------|
| CPU            | ARM Cortex-A53 (CPU implementer 0x41, part 0xD03) |
| Cores          | 4 (SMP, 50 BogoMIPS/core) |
| SoC            | **Airoha/MediaTek EN7572** (confirmed via `en7572.ko` in lsmod) |
| Platform       | MediaTek ECONET AArch64 (Device Tree) |
| RAM            | **444 MB** (454324 kB total, ~128 MB free under load) |
| Kernel         | Linux 5.4.55 #2 SMP aarch64 |
| Kernel builder | gcc 10.3.0 (Buildroot) |
| Build date     | **2026-03-12** (recently updated firmware!) |
| glibc          | **2.32** (confirmed: `ld-2.32.so`, `ld-linux-aarch64.so.1`) |
| BusyBox        | v1.00 (2026-03-06) |
| busybox2       | v1.26.2 (2026-03-12) — 578 KB, full-featured |
| Shell          | /bin/sh → busybox ash, hostname: `tc` |
| WiFi chip      | **MediaTek MT7916** (`mt7916_ap.ko`) — WiFi 6 |
| WAN            | PPPoE ppp8, WAN IP assigned by ISP |

---

## 2. Toolchain

### Target triple
```
aarch64-linux-gnu
```
Also accepted: `aarch64-unknown-linux-gnu`, `aarch64-none-linux-gnu`

### Architecture / ABI
- AArch64 (64-bit ARM, ARMv8-A)
- No explicit float ABI setting needed — AArch64 always uses hardware FP by default
- CPU features: `fp asimd evtstrm crc32 cpuid` (has NEON/ASIMD ✓)
- Linker: `/lib/ld-linux-aarch64.so.1`

### Recommended compile flags
```bash
aarch64-linux-gnu-gcc \
  -march=armv8-a+crc \
  -mcpu=cortex-a53 \
  -fomit-frame-pointer -fno-strict-aliasing \
  -O2 -Wall \
  -o output source.c
```
- `-march=armv8-a+crc`: ARMv8 + hardware CRC32 intrinsics
- `-mcpu=cortex-a53`: enables Cortex-A53 pipeline scheduling (dual-issue)
- No `-mfloat-abi` needed — AArch64 always uses hardware FP (IEEE 754 in silicon)

### Install toolchain

**macOS**:
```bash
brew install aarch64-unknown-linux-gnu
# compiler: aarch64-unknown-linux-gnu-gcc
```

**Linux (Ubuntu/Debian)**:
```bash
sudo apt-get install gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu libc6-dev-arm64-cross
# compiler: aarch64-linux-gnu-gcc
```

**Windows**: WSL2 + Ubuntu → use Linux instructions above.

---

## 3. Connection & Upload

### Telnet login
```
telnet YOUR_MODEM_IP 23
# Wait for: Login: / login:
# Send: YOUR_USERNAME
# Wait for: Password:
# Send: YOUR_PASSWORD
```
Access via `xgs_build.py shell` or `make shell`.

### Upload methods (NO FTP to device — triggers bftpd flash write + reboot)
| Priority | Method | How |
|----------|--------|-----|
| 1 | HTTP server + wget | Host starts HTTP server, device `wget -O dest URL` |
| 2 | base64 over telnet | Send b64 chunks, decode with `/bin/busybox2 base64 -d` |

**FTP restriction**: device bftpd WRITES to flash → reboot. Never use FTP to upload.  
FTP download from external server is fine: `busybox ftpget -u user -p pass HOST local remote`.

### Writable temp directory
```
/tmp/var/tmp/    ← tmpfs, survives processes, reset on reboot
```

---

## 4. Available Binaries on Device

### /bin/busybox v1.00
`addgroup adduser arp ash busybox busybox2 cat chmod chown cp crond crontab cut date dd delgroup deluser dirname dmesg echo egrep env expr false fgrep free ftpget ftpput getty grep gunzip gzip head hexdump hostname ifconfig init insmod ip kill killall klogd ln login ls lsmod mkdir mknod more mount mv netstat nslookup passwd pidof ping ping6 ps pwd reboot renice rm rmdir rmmod route sed sh sleep su sulogin sync sysctl syslogd tar taskset test tftp top traceroute true udhcpc udhcpd umount uname uptime usleep vlock yes zcat`

### /bin/busybox2 v1.26.2 (full-featured, 578 KB)
Includes everything above PLUS:
`acpid base64 beep blkdiscard blkid blockdev brctl bzcat bzip2 chpasswd chpst chrt cksum comm diff dnsd echo ed ether-wake expand fatattr flock fsck fstrim fsync ftpd fuser groups i2cdetect i2cdump i2cget i2cset ifdown ifenslave ifplugd ifup ionice iostat ipcrm ipcs ipneigh iprule kbd_mode killall5 less lsattr lsof lspci lsusb lzcat lzma lzop makemime man mdev microcom mkdosfs mke2fs mkfs.ext2 mkfs.vfat mkpasswd modinfo mountpoint mpstat nanddump nandwrite nice nmeter nohup ntpd pgrep pkill pmap powertop printenv pstree pwdx readprofile reformime resize rev runlevel script scriptreplay sha256sum sha512sum shuf stat sum sysctl tac timeout truncate tunctl ubiattach ubidetach udhcpc udpsvd uevent unexpand unix2dos unlink unlzma unlzop unshare unxz users wall whois xz xzcat zcip ...`

> **Key**: `base64` is available in busybox2: `/bin/busybox2 base64 -d FILE`  
> This enables the base64-over-telnet upload fallback.

### wget on device
```
GNU Wget 1.11.2  (at /usr/bin/wget or busybox wget)
Supports: -O, -q, --timeout, -t (retries)
```

### Tools NOT available
- `nc` / `netcat` in busybox v1.00 (applet not found)
- `python`, `python3`
- `readelf`, `objdump`, `file`, `strings` (no devtools)
- `sort`, `tail` in busybox v1.00

---

## 5. Libraries in /lib/

### Standard glibc 2.32
```
/lib/ld-2.32.so
/lib/ld-linux-aarch64.so.1      ← AArch64 dynamic linker
/lib/libc-2.32.so               /lib/libc.so.6
/lib/libm-2.32.so               /lib/libm.so.6
/lib/libpthread-2.32.so         /lib/libpthread.so.0
/lib/libdl-2.32.so              /lib/libdl.so.2
/lib/librt-2.32.so              /lib/librt.so.1
/lib/libcrypt-2.32.so           /lib/libcrypt.so.1
/lib/libanl-2.32.so             /lib/libanl.so.1
/lib/libBrokenLocale-2.32.so    /lib/libBrokenLocale.so.1
/lib/libSegFault.so
/lib/libmemusage.so
/lib/libatomic.so               /lib/libatomic.so.1
/lib/libatomic.so.1.2.0
/lib/libgcc_s.so                /lib/libgcc_s.so.1
```
Link with: `-lm` `-lpthread` `-ldl` `-lrt` `-lcrypt` etc.

**glibc 2.32 capability notes:**
- Full C11, C17, POSIX.1-2017 support.
- `getentropy`, `explicit_bzero`, `reallocarray`, `pthread_mutex_consistent` all present.
- `clock_gettime(CLOCK_MONOTONIC)`, `clock_nanosleep`, timerfd, eventfd all work.
- `close_range` syscall available (Linux 5.4.55 supports it).

### Crypto / TLS

#### OpenSSL 1.0.x and 1.1.x
```
/lib/libcrypto.so.1.0.0         ← OpenSSL 1.0 (older API)
/lib/libcrypto_1_0.so           ← alias
/lib/libcrypto.so.1.1           ← OpenSSL 1.1 (newer API, preferred)
/lib/libssl.so.1.1
/lib/libssl.so
```
**XGS advantage**: both 1.0 and 1.1 available — use 1.1 for new code.
**Link**: `-lssl -lcrypto` (links to default, usually 1.1)  
**Explicit 1.0**: `-l:libcrypto.so.1.0.0`  
**Explicit 1.1**: `-l:libcrypto.so.1.1`  
**Docs OpenSSL 1.1**: https://www.openssl.org/docs/man1.1.1/

**OpenSSL 1.1 API differences from 1.0:**
```c
// 1.1: contexts are opaque (use new/free functions)
EVP_MD_CTX *ctx = EVP_MD_CTX_new();    // not EVP_MD_CTX_create
EVP_MD_CTX_free(ctx);                  // not EVP_MD_CTX_destroy
// 1.1: no SSL_library_init() needed (auto-init)
```

#### MatrixSSL — `libmatrixssl.so`
Lightweight TLS/DTLS for embedded. Smaller footprint than OpenSSL.
Docs: https://github.com/matrixssl/matrixssl

### Networking / HTTP

#### libcurl 4.5.0 — `libcurl.so.4.5.0`
Full-featured HTTP/HTTPS/FTP client library. Supports async multi-handle,
cookies, keep-alive, proxy, HTTP/2 (if compiled in).
**Link**: `-lcurl`  
**Docs**: https://curl.se/libcurl/c/  
Version 4.5.0 SONAME = cURL 7.57+ range. Check `curl_version_info(CURLVERSION_NOW)`
for actual capabilities.

#### c-ares — `libcares.so.2.3.0`
Non-blocking async DNS resolver. Used internally by libcurl.
**Link**: `-lcares`  
**Docs**: https://c-ares.org/docs.html

#### libmnl — `libmnl.so.0.2.0`
Minimalistic Netlink helper library for kernel communication.
**Link**: `-lmnl`  
**Docs**: https://netfilter.org/projects/libmnl/

### JSON

#### cJSON — `libcJSON.so`
Lightweight JSON parser/emitter. Simple DOM API.
**Link**: `-lcJSON`  
**Docs**: https://github.com/DaveGamble/cJSON  
```c
#include <cJSON.h>
cJSON *root = cJSON_Parse(json_str);
cJSON *val  = cJSON_GetObjectItem(root, "key");
cJSON_Delete(root);
```

#### json-c — `libjson-c.so.2.0.2` + `libjson-c.a`
Full-featured JSON library. **Static archive available on XGS** (not on NS) — can
link statically without shipping a .so.
**Link**: `-ljson-c` (dynamic) or `libjson-c.a` (static archive)  
**Docs**: https://json-c.github.io/json-c/  

#### libblobmsg_json — `libblobmsg_json.so`
**What it does**: OpenWrt blobmsg + JSON bridge. Converts between blobmsg binary
format (used by `ubus`/OpenWrt IPC) and JSON. Indicates the firmware has some
OpenWrt lineage for its IPC subsystem.

### XML

#### Mini-XML — `libmxml.so.1.4` + `libmxml.a`
**Static archive also available on XGS** (unlike NS).  
Full SAX and DOM XML parsing. Commonly used for TR-069 (CWMP) config and firmware
XML provisioning data.
**Link**: `-lmxml` (dynamic) or `libmxml.a` (static)  
**Docs**: https://www.msweet.org/mxml/

### System / Platform

#### libadam — `libadam.so` (XGS only, not on NS)
**What it does**: VNPT "ADAM" platform abstraction layer. Name suggests it is the
foundational platform library for XGS-series firmware. Likely provides:
device identity, provisioning state, persistent config access, and system event hooks.
No public documentation. Discover API via: `nm -D /lib/libadam.so | grep ' T '`

#### libcharset / libiconv
Character encoding conversion. Rarely needed for network code but useful for
config parsing with non-ASCII data.

#### libcompileoption / libcompileoption_bsp
Runtime-queryable compile-time feature flags. Lets platform daemons check
which optional features were compiled into the firmware image.

### MediaTek / ECNT platform

#### libmtkswitch — `libmtkswitch.so.1.0`
MediaTek Ethernet switch management. Controls VLAN, port state, MIB counters.
No public API. Discover with `strings /lib/libmtkswitch.so`.

#### libecb3 — `libecb3.so.1.4`
EcoNet ECB3 hardware abstraction — DMA descriptors and hardware ring buffer
between CPU and the network acceleration engine.

#### libecnt_env — `libecnt_env.so.1.0.0`
ECNT platform environment variables and configuration state.

### VNPT API wrappers (libapi_*)
All in `/lib/`, each as `.so`, `.so.1`, `.so.1.0.0`.  
No public docs — proprietary VNPT/EcoNet SDK. Discover API:
```bash
nm -D /lib/libapi_lib_wifimgr.so | grep ' T '
strings /lib/libapi_lib_switchmgr.so | grep -E '^[a-z][a-z_]{5,}\('
```

| Library | What it does |
|---------|-------------|
| `libapi_igmpmgr` | IGMP snooping/proxy manager — multicast group table management |
| `libapi_lib_cpu_interrupt` | CPU interrupt affinity and IRQ routing control |
| `libapi_lib_cputempmgr` | CPU thermal sensor read, throttle threshold access |
| `libapi_lib_fe` | Fast Entry forwarding — hardware-accelerated L3 route shortcut table |
| `libapi_lib_flowmgr` | Flow tracker — active TCP/UDP/IP sessions in hardware accelerator |
| `libapi_lib_ifc` | Interface control — WAN/LAN/VLAN logical interface management |
| `libapi_lib_meshmgr` | EasyMesh/Multi-AP mesh backhaul link management |
| `libapi_lib_pcie` | PCIe root complex and endpoint management |
| `libapi_lib_portbind` | LAN port → WAN service VLAN binding rules |
| `libapi_lib_ppe` | Packet Processing Engine — hardware QoS and NAT offload configuration |
| `libapi_lib_prolinecmd` | **XGS-only**: Proline/custom management command interface |
| `libapi_lib_qdmamgr` | QDMA DMA engine ring allocation and management |
| `libapi_lib_qosmgr` | QoS policy manager — bandwidth shaping, priority queues |
| `libapi_lib_qosrule` | QoS classification rules — match patterns to queues |
| `libapi_lib_switchmgr` | Higher-level switch control (wraps libmtkswitch) |
| `libapi_lib_utility` | Hex dump, string helpers, debug log wrappers |
| `libapi_lib_wifimgr` | WiFi management — scan, AP config, band steering |
| `libapi_lib_xdslmgr` | xDSL line stats and sync management |
| `libapi_oam_lib` | GPON/EPON OAM (Operations, Administration, Maintenance) |
| `libapi_omci_adpt` | OMCI adapter — GPON ONT Management and Control Interface |
| `libapi_omci_lib` | OMCI ME (Managed Entity) encode/decode library (ITU-T G.988) |

**OMCI docs**: https://www.itu.int/rec/T-REC-G.988

### BLAPI (Board-Level API)
```
/lib/libblapi_example.so        ← example/template BLAPI module
/lib/libblapi_os.so             ← OS abstraction (timers, locks, memory)
/lib/libblapi_perform.so        ← Performance counters
/lib/libblapi_system.so         ← System operations (reboot/factory reset — use carefully!)
/lib/libblapi_tc_partition.so   ← Flash partition access abstraction
/lib/libblapi_traffic.so        ← Per-interface byte/packet counter access
/lib/libblapi_xdsl.so           ← xDSL PHY control
```

### Configuration / CLI
```
/lib/libcfg_clisvc.so           ← Config CLI service — IPC to CLI daemon via UNIX socket
/lib/libcentral_ctrl_svc.so     ← Central control bus between platform daemons
```

### ebtables modules
Match/target modules for `ebtables` bridge-level firewall (Layer 2).
Docs: https://ebtables.netfilter.org/
```
/lib/libebt_802_3.so  libebt_among.so  libebt_arp.so  libebt_arpreply.so
/lib/libebt_ftos.so   libebt_ip.so     libebt_ip6.so  libebt_limit.so
/lib/libebt_log.so    libebt_mark.so   libebt_mark_m.so  libebt_nat.so
/lib/libebt_pkttype.so  libebt_redirect.so  libebt_standard.so
/lib/libebt_stp.so    libebt_tc.so     libebt_ulog.so    libebt_vlan.so
/lib/libebtable_broute.so  libebtable_filter.so  libebtable_nat.so
/lib/libebtc.so
```

---

## 6. Key Differences vs NS Modem

| Feature | 050-XGS (this) | 040-NS |
|---------|----------------|--------|
| Architecture | AArch64 64-bit | ARMv7-A 32-bit |
| Triple | aarch64-linux-gnu | arm-linux-gnueabi |
| Float ABI | hard (AArch64 default, hardware FP in silicon) | **soft** (VFP NOT in kernel — SIGILL!) |
| glibc | 2.32 | 2.22 |
| Kernel | 5.4.55 | 4.4.115 |
| Linker | ld-linux-aarch64.so.1 | ld-linux.so.3 |
| Cores | 4 | 2 |
| Connection | Telnet port 23 | SSH port 22 (pexpect) |
| Upload primary | HTTP+wget | SCP / HTTP+wget |
| Upload fallback | base64 over telnet | TFTP |
| busybox2 base64 | YES (v1.26.2) | NO |
| OpenSSL | 1.0 + 1.1 | 1.0 only |
| libadam.so | YES | NO |
| libapi_lib_prolinecmd | YES | NO |
| libmxml.a (static) | YES | NO |

---

## 7. C Coding Notes

### 64-bit awareness
- All pointers are 64-bit (`sizeof(void*) == 8`).
- `long` and `size_t` are 64-bit.
- `int` is still 32-bit.
- Use `stdint.h` types (`uint32_t`, `uint64_t`) for portability.

### glibc 2.32 features
- Full C11 support, most POSIX.1-2017 functions available.
- `getentropy`, `explicit_bzero`, `reallocarray` all available.
- `clock_gettime(CLOCK_MONOTONIC)` works.

### Upload: base64 over telnet
The XGS tool's fallback upload encodes the binary as base64, sends 1800-char chunks
via `printf '%s' 'CHUNK' >> /tmp/b64file`, then decodes with:
```bash
/bin/busybox2 base64 -d /tmp/b64file > /tmp/var/tmp/binary
```
This works on XGS because busybox2 v1.26.2 has `base64`. On NS, use different method.

### NEON / ASIMD
XGS has `asimd` (Advanced SIMD / NEON equivalent for AArch64) in CPU features.
Can use NEON intrinsics or `-mfpu=neon` equivalent in aarch64 (enabled by default with `-march=armv8-a`).

### AArch64-specific notes
- Stack is 16-byte aligned at function calls.
- No Thumb mode (AArch64 is always 64-bit fixed-width instructions).
- Use `aarch64-linux-gnu-objdump -d` to disassemble.

### glibc versions check
```bash
# On host, after building:
aarch64-linux-gnu-objdump -p ./binary | grep GLIBC_
# Should show GLIBC_2.17 or similar — device has 2.32
```
Any GLIBC version ≤ 2.32 is fine on this device.

### Debugging without tools
- `busybox2 lsof` — list open files
- `busybox2 pmap PID` — show process memory map  
- `busybox2 stat FILE` — file statistics
- `/proc/PID/maps` — memory mappings
- `/proc/PID/status` — process status
- `busybox2 strace` — NOT available (not compiled in busybox2 on this device)

### OpenSSL 1.1 availability
Unlike NS, XGS has both OpenSSL 1.0 and 1.1:
- `-lcrypto` links the default (usually 1.1 if .so symlink points there)
- Explicit: `libcrypto.so.1.0.0` or `libcrypto.so.1.1`
- Use `OPENSSL_VERSION_NUMBER` to check at compile time.

---

## 8. Cortex-A53 AArch64 Optimization Guide

### Cortex-A53 AArch64 characteristics
- 8-stage in-order dual-issue pipeline
- 32 KB L1 I-cache + 32 KB L1 D-cache per core (4 cores)
- 256 KB–1 MB L2 shared cache (SoC dependent)
- ASIMD (Advanced SIMD = NEON equivalent) enabled by default in AArch64
- Hardware CRC32 (`crc32` in /proc/cpuinfo)
- Hardware integer divide (AArch64 always has UDIV/SDIV — no flag needed)
- AArch64 is always 64-bit instructions, no Thumb mode

### Compiler flags for maximum performance
```bash
# Tuned release build for Cortex-A53 AArch64
aarch64-linux-gnu-gcc \
  -march=armv8-a+crc \
  -mcpu=cortex-a53 \
  -O2 \
  -fomit-frame-pointer \
  -ffunction-sections -fdata-sections \
  -Wl,--gc-sections \
  source.c -o output

# Size-optimized
aarch64-linux-gnu-gcc \
  -march=armv8-a+crc \
  -mcpu=cortex-a53 \
  -Os \
  -fomit-frame-pointer \
  source.c -o output
```
- `-mcpu=cortex-a53`: activates A53 scheduling model (pipeline latencies, dual-issue slots).
  Significant improvement over generic `-march=armv8-a` for tight loops.
- `-march=armv8-a+crc`: enables hardware CRC32 intrinsics.

### Hardware CRC32 (AArch64)
```c
#include <arm_acle.h>
// Requires -march=armv8-a+crc

uint32_t crc = 0xFFFFFFFF;
crc = __crc32b(crc, byte_val);    // 1 byte
crc = __crc32h(crc, half_val);    // 2 bytes
crc = __crc32w(crc, word_val);    // 4 bytes
crc = __crc32d(crc, dword_val);   // 8 bytes (AArch64 only, not on NS!)
crc ^= 0xFFFFFFFF;
```
`__crc32d` (64-bit operand) is AArch64-exclusive — use this on XGS for faster CRC over large buffers.

### ASIMD / NEON vectorization
AArch64 ASIMD is always present (no `-mfpu` flag needed — it's mandatory in AArch64).
GCC auto-vectorizes with `-O2 -ftree-vectorize` (included in `-O2`).
```c
#include <arm_neon.h>
// XOR 16 bytes at a time
void xor_buf(uint8_t *dst, const uint8_t *a, const uint8_t *b, size_t n) {
    while (n >= 16) {
        vst1q_u8(dst, veorq_u8(vld1q_u8(a), vld1q_u8(b)));
        dst += 16; a += 16; b += 16; n -= 16;
    }
    while (n--) *dst++ = *a++ ^ *b++;
}
```
Enable loop vectorization diagnostics: `-fopt-info-vec -fopt-info-vec-missed`.

### 64-bit advantages over NS AArch32
| Operation | NS AArch32 | XGS AArch64 |
|-----------|-----------|------------|
| 64-bit add/sub | 2 instructions (ADC) | 1 instruction |
| 64-bit multiply | 2 instructions | 1 instruction (MUL 64) |
| CRC32 per iter | 4 bytes | 8 bytes (`__crc32d`) |
| Register file | 13 GP regs | 31 GP regs (less spill) |
| Stack alignment | 8-byte | 16-byte (function calls) |

### Memory alignment (AArch64)
- AArch64 supports unaligned accesses natively (no SIGBUS unlike MIPS).
- But: unaligned ASIMD loads/stores still incur a performance penalty.
- Align structs shared with hardware to at least 8 bytes; 16-byte for SIMD buffers.
- Use `__attribute__((aligned(16)))` for SIMD buffers.

### Timing
```c
#include <time.h>
struct timespec t0, t1;
clock_gettime(CLOCK_MONOTONIC_RAW, &t1);  // MONOTONIC_RAW available (kernel 5.4)
```
Alternatively, read the system counter directly (AArch64):
```c
static inline uint64_t read_cntvct(void) {
    uint64_t v;
    asm volatile("mrs %0, cntvct_el0" : "=r"(v));
    return v;
}
// Frequency: read_cntfrq_el0 — typically 50 MHz or 100 MHz on Cortex-A53
```

### Thread/core affinity (4 cores)
```c
#include <sched.h>
cpu_set_t cs;
CPU_ZERO(&cs);
CPU_SET(0, &cs); CPU_SET(1, &cs);  // pin to cores 0+1
sched_setaffinity(0, sizeof(cs), &cs);
```
From shell: `taskset -p 0xf PID` (all 4 cores) or `0x3` (cores 0-1).

### glibc 2.32 GLIBC version symbols
When building dynamically, GCC may reference newer GLIBC_2.x symbols.
Verify compatibility:
```bash
aarch64-linux-gnu-objdump -p ./binary | grep GLIBC_
# All versions must be ≤ 2.32 for this device
```
To cap the minimum version use: `-include compat.h` with `__asm__(".symver ...")` wrappers,
or build with an older sysroot (glibc 2.17 sysroot produces widely-compatible binaries).

---

## 9. System Parameters (confirmed via /proc/sys)

### Socket / TCP buffers
```
net.core.rmem_max    = 1600000    (~1.5 MB)
net.core.wmem_max    = 311296     (~304 KB)
net.core.somaxconn   = 4096       ← MUCH higher than H/NS (128)! Great for servers.
net.ipv4.tcp_wmem    = 4096 16384 3585952
net.ipv4.tcp_rmem    = 4096 131072 3585952
ip_local_port_range  = 32768–60999
```
**XGS standout**: `somaxconn=4096` — can handle thousands of concurrent connections.
Use `setsockopt(SO_REUSEPORT)` with multiple accept threads for high-throughput servers.

### Resource limits
```
stack size      = 8192 KB
max processes   = 1766
max open files  = 1024
file-max        = 45184 (system-wide)
threads-max     = 3533   ← highest of all 3 modems
pid_max         = 32768
overcommit_memory = 0  (heuristic)
swappiness      = 60   (swap aggressiveness — no swap device, just a setting)
```
`threads-max=3533` gives XGS the most headroom for multi-threaded programs.

### Memory
```
MemTotal:    454324 kB  (~444 MB, confirmed)
MemFree:     ~128 MB under normal load
Buffers:      12100 kB
Cached:       51632 kB
Slab:        155844 kB  (large slab — more kernel modules vs H/NS)
SwapTotal:   0
```

### Running services (key daemons — do not kill)
| Process | Binary | Function |
|---------|--------|----------|
| `ubusd` | /userfs/bin/ubusd | ubus IPC daemon |
| `omci` | /userfs/bin/omci | OMCI protocol handler (XGS-PON) |
| `homenas` | /userfs/bin/homenas | NAS/storage service |
| `svchost -c cfg.svc` | /userfs/bin/svchost | Config manager |
| `svchost -c pon.svc` | /userfs/bin/svchost | PON (XGS-PON) manager |
| `svchost -c wan.svc` | /userfs/bin/svchost | WAN manager |
| `svchost -c wlan.svc` | /userfs/bin/svchost | WiFi (MT7916) manager |
| `tr69` | /userfs/bin/tr69 | TR-069 CWMP |
| `boa` | /userfs/bin/boa | HTTP/HTTPS web (port 80/443) |
| `bftpd` | /userfs/bin/bftpd | FTP server — **DO NOT PUT** files! |
| `inetd` | /userfs/bin/inetd | Super-server |
| `one_agent` | /userfs/bin/one_agent | VNPT provisioning agent |
| `vnptt_mesh_com` | - | VNPT mesh coordinator |
| `vnptt_seshat` | - | VNPT Seshat analytics/telemetry |
| `pppd` | - | PPPoE WAN (ppp8) |
| `SpeedTestC` | /userfs/bin/SpeedTestC | Built-in speed test binary! |

**Note**: `/userfs/bin/SpeedTestC` and `/userfs/bin/memtester` are available — useful for
performance baseline measurements.

### Open ports (confirmed via netstat -an)
```
TCP  0.0.0.0:21    LISTEN   FTP (bftpd) — DO NOT PUT files!
TCP  0.0.0.0:23    LISTEN   Telnet — our access method
TCP  0.0.0.0:53    LISTEN   DNS
TCP  0.0.0.0:80    LISTEN   HTTP (boa)
TCP  0.0.0.0:443   LISTEN   HTTPS (boa)
TCP  0.0.0.0:7547  LISTEN   TR-069 CWMP
TCP  0.0.0.0:9000  LISTEN   Extended management API (active connections!)
```
**Safe port range for your apps**: 8000–8999 (9000 is in active use — external connection observed!)

### MTD / Flash layout (confirmed)
```
mtd0–mtd11: same layout as NS (dual-bank tclinux + userdata/safegate)
mtd9:  jffs2 → /tmp/userdata   (persistent!)
mtd10: jffs2 → /tmp/etc/safegate (persistent!)
```

### Writable directories
```
/tmp/              ← ramfs (RAM), volatile
/tmp/var/tmp/      ← ramfs (RAM), volatile — default upload target
/tmp/userdata/     ← jffs2 (flash), PERSISTENT across reboots
/tmp/etc/safegate/ ← jffs2 (flash), PERSISTENT across reboots
```

### Loaded kernel modules (selected — from lsmod)
```
mt7916_ap   (WiFi 6 — MT7916)
mt_whnat    (hardware NAT offload for WiFi)
en7572      (confirms SoC: Airoha/MediaTek EN7572)
hw_nat      (hardware NAT acceleration)
xpon        (XGS-PON protocol stack)
xpon_10g    (XGS-PON 10G PHY)
gpon_flow   (GPON flow classifier)
qdma_lan    (LAN DMA engine)
qdma_wan    (WAN DMA engine)
ipsec       (hardware IPsec offload)
usb_storage (USB storage support)
urlfilter   (URL filtering module)
attackprotector (DDoS/attack protection)
thermal     (CPU thermal management)
```
XGS has the most advanced acceleration modules — hardware IPsec, hardware NAT, XGS-PON 10G.
