# VNPT 040-NS — Cross-Compile & Dev Notes

**Collected**: 2026-04-21  
**Model**: VNPT 040-NS  
**Access**: SSH `admin@YOUR_MODEM_IP` port 22 (dropbear 2020.81)  
**SSH auth**: Password via PTY — requires pexpect (sshpass/paramiko fail due to dropbear non-PTY close)

---

## 1. Hardware

| Field          | Value |
|----------------|-------|
| CPU            | ARM Cortex-A53 **AArch32 mode** (CPU implementer 0x41, part 0xD03) |
| Cores          | 2 (SMP, 50 BogoMIPS/core) |
| Platform       | MediaTek ECONET (Device Tree), likely EN7523 class |
| RAM            | 480 MB (480044 kB total, ~197 MB available at idle) |
| Kernel         | Linux 4.4.115 #4 SMP armv7l |
| Kernel builder | gcc 4.9.3 (Buildroot 2015.08.1-gd814875) |
| Build date     | 2025-03-05 |
| glibc          | 2.22 (`ld-linux.so.3`) |
| BusyBox        | v1.00 (2025-03-06) — stripped (no sort/tail/find) |
| Shell          | /bin/sh → busybox ash, hostname: `tc` |
| WiFi           | ra0 (2.4 GHz) + rai0 (5 GHz) — high traffic interfaces |
| WAN            | PPPoE ppp8, IPv4 assigned by ISP, IPv6 dual-stack |

---

## 2. Toolchain (CRITICAL — READ CAREFULLY)

### Target triple
```
arm-linux-gnueabi
```
**NOT** `arm-linux-gnueabihf`. Using the `hf` toolchain will produce binaries that request  
`ld-linux-armhf.so.3` as interpreter, but the device only has `ld-linux.so.3` → **not found**.

### ⚠️ CRITICAL: VFP/NEON is NOT available on NS

```
/proc/cpuinfo Features: half thumb fastmult edsp tls idiva idivt lpae evtstrm crc32
```
`vfp`, `vfpv4`, `neon` are **absent** — the kernel (Linux 4.4.115) was built without
`CONFIG_VFP`. Any binary that emits VFP/NEON/FPU instructions gets **SIGILL**.

This means:
- **`-mfloat-abi=softfp` is WRONG for this device** — it generates VFP compute instructions
- **`-mfloat-abi=soft` is REQUIRED** — uses libgcc software float, no hardware FP
- Do not specify `-mfpu=...` (irrelevant without VFP)

### Confirmed from ELF analysis
```
ELF e_flags = 0x05000202
  Bits 27-24 = 0x05 → EABI version 5
  Bit  9     = SET  → EF_ARM_ABI_FLOAT_SOFT (soft-float calling convention)
  Bit 10     = CLEAR → EF_ARM_ABI_FLOAT_HARD NOT set
```
`file` output: `ELF 32-bit LSB executable, ARM, EABI5 version 1 (SYSV)`
Note: EF_ARM_ABI_FLOAT_SOFT bit appears with BOTH `-soft` and `-softfp` flags —
the bit only describes the calling convention, NOT whether hardware FP is used.
In practice only `-mfloat-abi=soft` is safe here.

### Dynamic linker on device
```
/lib/ld-2.22.so
/lib/ld-linux.so.3        ← required interpreter for all ARM binaries
```
No `ld-linux-armhf.so.3` on device.

### Recommended compile flags
```bash
arm-linux-gnueabi-gcc \
  -march=armv7-a \
  -mtune=cortex-a53 \
  -mfloat-abi=soft \
  -O2 -Wall \
  -o output source.c
```
- `-mfloat-abi=soft`: **required** — all FP via software (libgcc). VFP NOT available.
- `-mtune=cortex-a53`: A53 integer pipeline scheduling tuning (no VFP impact).
  Use `-mtune` (not `-mcpu`) to avoid conflicts with the explicit `-march=armv7-a`.
  The A53 runs in AArch32 (armv7l) mode — `uname -m` = `armv7l`, silicon = A53.
  Part 0xD03 confirmed via SSH.
- Do NOT use `-mfloat-abi=hard` or `-mfloat-abi=softfp` on this device.
- Do NOT specify `-mfpu=vfpv4` or `-mfpu=neon-vfpv4` — VFP unavailable.

### Still available hardware accelerations
Even without VFP, NS has meaningful hardware features:
- `idiva`/`idivt`: hardware SDIV/UDIV integer divide. GCC uses automatically with `-march=armv7-a`.
- `crc32`: hardware CRC32 (`__crc32b`, `__crc32w`). Enable with `-march=armv7-a+crc`.
- `edsp`: Enhanced DSP instructions (SIMD integer operations on byte/halfword pairs).
  Available in ARMv6 and ARMv7-A ISA. GCC may use automatically.

> **AArch32 vs AArch64 note**: The same Cortex-A53 silicon runs in 32-bit ARMv7
> compatibility mode on NS (armv7l). This means NO AArch64 register file, NO 64-bit
> arithmetic acceleration, NO VFP in kernel, but integer pipeline improvements still apply.
> Compile as ARMv7, tune for A53, use `-mfloat-abi=soft`.

### Install toolchain

**macOS**:
```bash
brew tap messense/macos-cross-toolchains
brew install arm-unknown-linux-gnueabi
# compiler: arm-unknown-linux-gnueabi-gcc
```
Or download Linaro arm-linux-gnueabi from:
https://releases.linaro.org/components/toolchain/binaries/

**Linux (Ubuntu/Debian)**:
```bash
sudo apt-get install gcc-arm-linux-gnueabi binutils-arm-linux-gnueabi libc6-dev-armel-cross
# compiler: arm-linux-gnueabi-gcc
```

**Windows**: WSL2 + Ubuntu → use Linux instructions above.

---

## 3. Connection & Upload

### SSH login (pexpect required)
```python
# Plain ssh / sshpass fail because dropbear closes non-PTY connections before auth.
# pexpect works because it allocates a pseudo-terminal.
import pexpect
child = pexpect.spawn('ssh -o StrictHostKeyChecking=no admin@YOUR_MODEM_IP')
child.expect(r'[Pp]assword:')
child.sendline('YOUR_PASSWORD')
child.expect([r'# ', r'\$ '])
```

### Upload methods (NO FTP to device — triggers bftpd flash write + reboot)
| Priority | Method | How |
|----------|--------|-----|
| 1 | SCP via pexpect | `scp file admin@IP:/tmp/var/tmp/` — pexpect handles password |
| 2 | HTTP server + wget/curl | Host starts `python3 -m http.server`, device `wget`s |
| 3 | TFTP server + busybox tftp | `tftpy` server on host, device `busybox tftp -g -r FILE -l DEST HOST PORT` |

**FTP restriction**: device FTP (bftpd) WRITES to flash → reboot. Never PUT files via FTP.  
FTP **download** from our own FTP server is OK: `busybox ftpget -u user -p pass HOST local remote`.

### Writable directories
```
/tmp/var/tmp/         ← tmpfs (RAM), confirmed writable, volatile (reset on reboot)
/tmp/                 ← tmpfs (RAM), writable, volatile (reset on reboot)
/tmp/userdata/        ← jffs2 on mtdblock9 (10 MB) — PERSISTENT across reboots!
/tmp/etc/safegate/    ← jffs2 on mtdblock10 (10 MB) — PERSISTENT across reboots!
```
**Key**: `/tmp/userdata/` is a 10 MB jffs2 flash partition — files survive reboots.
Use this for tools and configs you want to keep across reboots.
`/tmp/var/tmp/` is within ramfs and is the default upload target for ns_build.py.

---

## 4. Available Binaries on Device

### /bin/ (BusyBox v1.00 applets)
`addgroup adduser arp ash busybox busybox2 cat chmod chown cp crond crontab cut date dd delgroup deluser dirname dmesg echo egrep env expr false fgrep free ftpget ftpput getty grep gunzip gzip head hexdump hostname ifconfig init insmod ip iwpriv kill killall klogd ln login ls lsmod mkdir mknod more mount mv netstat nslookup passwd pidof ping ping6 ps pwd reboot renice rm rmdir rmmod route sed sh sleep su sulogin sync sysctl syslogd tar taskset test tftp top traceroute true udhcpc udhcpd umount uname uptime usleep vlock yes zcat`

### /bin/busybox2 (stripped-down busybox, 281 KB)
`ash bash cat chmod cp cut date dd dirname dmesg echo egrep env expr false fgrep free getty grep gunzip gzip head hostname ifconfig init insmod ip kill killall klogd ln login ls mkdir more mount mv netstat nslookup passwd pidof ping ping6 ps pwd reboot rm rmdir rmmod route sed sh sleep sysctl syslogd tar taskset test tftp top traceroute true udhcpc udhcpd umount uname uptime usleep yes`
> **Note**: busybox2 on NS does NOT have `base64`. Use wget/curl for file transfers instead.

### /usr/bin/ (from userfs)
`LogFileParser [ accesslimitcmd algcmd ated atmcmdd awk backuprestorecmd basename br2684ctl brctl bridge cmp cpu cputemp crontab curl cut dbgmgr dirname ebtables env epon ethtool expr firewallcmd free ftpget ftpput head hexdump ip ip6tables iptables killall mpstat nslookup passwd portbindcmd pppd prolinecmd racoon renice setkey sifm smuxctl sys tce tcwdog test tftp top traceroute utelnetd vlock w wan wget wlanphxcmd wscd yes`

### Key tools available
| Tool | Path | Notes |
|------|------|-------|
| `wget` | `/userfs/bin/wget` | GNU Wget 1.11.2, supports `-O` flag |
| `curl` | `/userfs/bin/curl` | Available, useful fallback |
| `tftp` | busybox built-in | Get mode: `tftp -g -r FILE -l LOCAL HOST [PORT]` |
| `ftpget` | busybox built-in | `ftpget -u USER -p PASS HOST local remote` |
| `hexdump` | busybox built-in | Options: `-bcdefnosvx` (no `-C`) |
| `iptables` | `/usr/bin/iptables` | Can open ports if needed |

### Tools NOT available
- `base64` (neither busybox nor busybox2 on NS)
- `readelf`, `objdump`, `file`, `strings`, `nm`
- `python`, `python3`
- `openssl` binary
- `nc` / `netcat`
- `ldd`, `strace`
- `sort`, `tail` (busybox v1.00 is very stripped)

---

## 5. Libraries in /lib/

### Standard glibc 2.22
```
/lib/ld-2.22.so
/lib/ld-linux.so.3              ← ARM EABI dynamic linker
/lib/libc-2.22.so               /lib/libc.so.6
/lib/libm-2.22.so               /lib/libm.so.6
/lib/libpthread-2.22.so         /lib/libpthread.so.0
/lib/libdl-2.22.so              /lib/libdl.so.2
/lib/librt-2.22.so              /lib/librt.so.1
/lib/libcrypt-2.22.so           /lib/libcrypt.so.1
/lib/libanl-2.22.so             /lib/libanl.so.1
/lib/libcidn-2.22.so            /lib/libcidn.so.1
/lib/libBrokenLocale-2.22.so    /lib/libBrokenLocale.so.1
/lib/libSegFault.so
/lib/libmemusage.so
```
Link with: `-lm` `-lpthread` `-ldl` `-lrt` `-lcrypt` etc.

**glibc 2.22 capability notes:**
- Missing functions added after 2.22: `getentropy`, `explicit_bzero`, `reallocarray`,
  `pthread_mutex_consistent`, many C11 optional features.
- Has: `clock_gettime`, `epoll`, `inotify`, `timerfd`, `signalfd`, `eventfd`, all POSIX.1-2008 basics.
- Compile with `-D_GNU_SOURCE` to unlock GNU extensions (AF_NETLINK, etc.).

### Crypto / TLS

#### OpenSSL 1.0.x — `libcrypto.so.1.0.0`, `libssl.so.1.0.0`
**What it does**: Full OpenSSL 1.0.x cryptography suite — symmetric ciphers (AES, 3DES),
asymmetric (RSA, EC, DH), hash (SHA-1/256/512, MD5), HMAC, TLS/SSL client+server,
random number generation, X.509 certificate parsing/verification.
**Link**: `-lssl -lcrypto`  
**Docs**: https://www.openssl.org/docs/man1.0.2/  
**Caveat**: OpenSSL 1.0 API differs from 1.1 (`EVP_MD_CTX` is a struct not pointer, `ERR_remove_state` instead of `ERR_remove_thread_state`). NS has 1.0 ONLY — no 1.1.
```c
#include <openssl/ssl.h>
#include <openssl/err.h>
SSL_library_init();
SSL_load_error_strings();
```

#### MatrixSSL — `libmatrixssl.so`
**What it does**: Lightweight TLS/DTLS stack targeting embedded systems. Smaller footprint
than OpenSSL, supports TLS 1.2 with a subset of cipher suites. Used by the device's
own HTTPS management services.
**Link**: `-lmatrixssl`  
**Docs**: https://github.com/matrixssl/matrixssl (open-source version mirrors the embedded API)  
**Note**: No public header files on device. Headers must match the exact version shipped.

### Networking / HTTP

#### libcurl 4.4.0 — `libcurl.so.4.4.0`
**What it does**: Multi-protocol file transfer library. On this device: HTTP/HTTPS, FTP,
FTPS. Supports async multi-handle, cookie handling, keep-alive, proxy.
**Link**: `-lcurl`  
**Docs**: https://curl.se/libcurl/c/  
```c
#include <curl/curl.h>
CURL *h = curl_easy_init();
curl_easy_setopt(h, CURLOPT_URL, "http://...");
curl_easy_perform(h);
curl_easy_cleanup(h);
```
**Note**: Version 4.4.0 is the SONAME; actual cURL release is ~7.x. Check feature flags
with `curl_version_info()` before using newer options.

#### c-ares — `libcares.so.2.3.0`
**What it does**: Asynchronous, non-blocking DNS resolver. Used by libcurl internally
for non-blocking name resolution. Can be used standalone for async DNS queries.
**Link**: `-lcares`  
**Docs**: https://c-ares.org/docs.html  
```c
#include <ares.h>
ares_channel ch;
ares_init(&ch);
ares_gethostbyname(ch, "hostname", AF_INET, callback, data);
```

#### libmnl — `libmnl.so.0.2.0`
**What it does**: Minimalistic Netlink library. Provides helpers to build/parse Netlink
messages for kernel communication (routing table, interface stats, netfilter, etc.).
**Link**: `-lmnl`  
**Docs**: https://netfilter.org/projects/libmnl/  

### JSON

#### cJSON — `libcJSON.so`
**What it does**: Ultra-lightweight JSON parser/emitter in a single C file. Simple DOM-style
API. Objects/arrays/strings/numbers as `cJSON` struct tree.
**Link**: `-lcJSON`  
**Docs**: https://github.com/DaveGamble/cJSON  
```c
#include <cJSON.h>
cJSON *root = cJSON_Parse(json_str);
cJSON *name = cJSON_GetObjectItem(root, "key");
printf("%s\n", name->valuestring);
cJSON_Delete(root);
```

#### json-c — `libjson-c.so.2.0.2`
**What it does**: Full-featured JSON library with DOM and streaming parsing. More complete
than cJSON — supports 64-bit integers, tokener for streaming input.
**Link**: `-ljson-c`  
**Docs**: https://json-c.github.io/json-c/  
```c
#include <json-c/json.h>
struct json_object *obj = json_tokener_parse(str);
```

### XML

#### Mini-XML — `libmxml.so.1.4`
**What it does**: Small XML library (mxmlLoadString, mxmlFindElement, mxmlNewXML).
Supports SAX-style callbacks and DOM-style tree. Used by device config/provisioning
for TR-069 and proprietary XML formats.
**Link**: `-lmxml`  
**Docs**: https://www.msweet.org/mxml/  (v2.x documentation matches `.so.1.4`)
```c
#include <mxml.h>
mxml_node_t *tree = mxmlLoadString(NULL, xml_str, MXML_TEXT_CALLBACK);
mxml_node_t *node = mxmlFindElement(tree, tree, "tag", NULL, NULL, MXML_DESCEND);
mxmlDelete(tree);
```

#### libixml — `libixml.so.2.0.8`
**What it does**: Part of the libupnp stack — wraps DOM XML operations using
ixml_* functions. Used internally by UPnP services on the device.
**Link**: `-lixml`

### System / Platform

#### libgcc_s, libatomic
- `libgcc_s.so.1`: GCC runtime support (unwinding, soft-float helpers if needed).
- `libatomic.so.1.1.0`: C11 `_Atomic` / GCC `__atomic_*` builtins for types the CPU
  cannot lock-free guarantee (e.g. 64-bit on 32-bit ARM). Link: `-latomic`.

#### libiconv — `libiconv.so.2.5.0`
**What it does**: Character set conversion (iconv_open/iconv/iconv_close). Converts
between UTF-8, ISO-8859-x, GBK, Big5, etc. Useful for handling multi-byte locale data.
**Link**: `-liconv`  
**Docs**: https://www.gnu.org/software/libiconv/

### MediaTek / ECNT platform

#### libmtkswitch — `libmtkswitch.so.1.0`
**What it does**: MediaTek Ethernet switch management API. Controls VLAN configuration,
port enable/disable, MIB counters, link status for the MT76xx/EN75xx integrated Ethernet
switch. No public documentation — reverse-engineer via `strings libmtkswitch.so`.

#### libecb3 — `libecb3.so.1.4`
**What it does**: EcoNet/ECNT "ECB3" hardware abstraction layer. Manages DMA descriptors,
packet buffers, and the hardware ring buffer between CPU and the network acceleration engine.
Used internally by the Ethernet driver userspace component.

#### libecnt_env / libecnt_lib_dbg / libecntevent / libecntutility
**What they do**: ECNT platform environment variables, debug utilities, event notification
bus, and general utility functions for ECNT (EcoNet) platform daemons.
- `libecntevent.so`: publish/subscribe event system used by platform daemons.
- `libecntutility.so`: string helpers, config file parsing, logging utilities.
No public docs — internal SDK libraries.

### VNPT API wrappers (libapi_*)
All in `/lib/`, each available as `.so`, `.so.1`, `.so.1.0.0`.
**No public documentation.** These are VNPT/EcoNet proprietary wrappers around
kernel drivers and netlink interfaces. Function names can be discovered via:
```bash
strings /lib/libapi_lib_wifimgr.so | grep -E '^[A-Za-z][A-Za-z0-9_]{5,}$'
```

| Library | What it does |
|---------|-------------|
| `libapi_igmpmgr` | IGMP snooping/proxy manager — add/remove multicast groups, query IGMP table |
| `libapi_lib_cpu_interrupt` | CPU interrupt controller interface — affinity, IRQ routing |
| `libapi_lib_cputempmgr` | Read CPU temperature sensor; may expose thermal throttle thresholds |
| `libapi_lib_fe` | Fast Entry forwarding engine — hardware-accelerated L3 routing shortcut table |
| `libapi_lib_flowmgr` | Flow manager — track active TCP/UDP/IP sessions in hardware accelerator |
| `libapi_lib_ifc` | Interface control — bring up/down logical interfaces (WAN, LAN, VLAN) |
| `libapi_lib_meshmgr` | Mesh WiFi management — EasyMesh/Multi-AP backhaul link management |
| `libapi_lib_pcie` | PCIe root complex management (internal to SoC) |
| `libapi_lib_portbind` | Port binding — map LAN port to WAN service (VLAN tag rules) |
| `libapi_lib_ppe` | Packet Processing Engine — configure hardware QoS, NAT offload |
| `libapi_lib_qdmamgr` | QDMA ring manager — TX/RX descriptor ring allocation for the QDMA DMA engine |
| `libapi_lib_qosmgr` | QoS policy manager — bandwidth policies, shaper, priority queues |
| `libapi_lib_qosrule` | QoS classification rules — match patterns to QoS queues |
| `libapi_lib_switchmgr` | Ethernet switch manager — higher-level than libmtkswitch; VLAN/port config |
| `libapi_lib_utility` | Misc utilities — hex dump, string manipulation, debug log wrappers |
| `libapi_lib_wifimgr` | WiFi management — scan, connect, AP config, band steering |
| `libapi_lib_xdslmgr` | xDSL line manager — DSL sync, line stats (not used on pure fiber/GPON) |
| `libapi_oam_lib` | OAM (Operations, Administration, Maintenance) — GPON/EPON OAM frames |
| `libapi_omci_adpt` | OMCI adapter — GPON ONT Management and Control Interface message handler |
| `libapi_omci_lib` | OMCI protocol library — encode/decode OMCI MEs (Managed Entities) |

**OMCI/OAM note**: NS is a GPON device. `libapi_omci_lib` and `libapi_oam_lib` are
active. OMCI is the ITU-T G.988 protocol between OLT and ONT — these libs handle
the control plane. Docs: https://www.itu.int/rec/T-REC-G.988

### BLAPI (Board-Level API)
```
/lib/libblapi_example.so        ← example/template BLAPI module
/lib/libblapi_os.so             ← OS abstraction (timers, locks, memory alloc wrappers)
/lib/libblapi_perform.so        ← Performance counters / benchmarking helpers
/lib/libblapi_system.so         ← System-level operations (reboot, factory reset triggers)
/lib/libblapi_tc_partition.so   ← TrendChip/EcoNet flash partition access abstraction
/lib/libblapi_traffic.so        ← Traffic statistics (byte/packet counters per interface)
/lib/libblapi_xdsl.so           ← xDSL board-level interface (DSL PHY control)
```
**Note**: `libblapi_system.so` can trigger reboots — do not call blindly.

### Configuration / CLI
```
/lib/libcfg_clisvc.so           ← Config CLI service — IPC channel to the CLI daemon
/lib/libcentral_ctrl_svc.so     ← Central control service — message bus between daemons
/lib/libcompileoption.so        ← Compile-time feature flags exposed at runtime
/lib/libcompileoption_bsp.so    ← BSP-specific compile options
```
**Usage**: `libcfg_clisvc.so` and `libcentral_ctrl_svc.so` communicate via UNIX domain
sockets. The protocol is proprietary. Use `netstat -lx` to see the socket paths.

### ebtables modules
```
/lib/libebt_802_3.so  libebt_among.so  libebt_arp.so  libebt_arpreply.so
/lib/libebt_ftos.so   libebt_ip.so     libebt_ip6.so  libebt_limit.so
/lib/libebt_log.so    libebt_mark.so   libebt_mark_m.so  libebt_nat.so
/lib/libebt_pkttype.so  libebt_redirect.so  libebt_standard.so
/lib/libebt_stp.so    libebt_tc.so     libebt_ulog.so    libebt_vlan.so
/lib/libebtable_broute.so  libebtable_filter.so  libebtable_nat.so
/lib/libebtc.so
```
**What they do**: loadable match/target modules for the `ebtables` bridge-level firewall,
equivalent to iptables extensions but for Layer 2. `libebtc.so` is the core ebtables
library. Docs: https://ebtables.netfilter.org/

### Network / misc
```
/lib/libhyficommon.so   ← Hy-Fi (Hybrid Wi-Fi / EasyMesh) common library
/lib/libieee1905.so     ← IEEE 1905.1 multi-AP networking abstraction layer
/lib/libiw.so.28        ← Wireless tools library (iwlib) — used by iwpriv/iwconfig
/lib/libhostservice.so  ← Host service IPC (device management daemon interface)
/lib/libhal_itf_wan.so  ← Hardware Abstraction Layer for WAN interfaces
```
**libiw.so.28**: iwlib API for wireless interface control (scan, set SSID, channel, etc.).
Docs: https://hewlettpackard.github.io/wireless-tools/Tools.html  
```c
#include <iwlib.h>
int skfd = iw_sockets_open();
struct wireless_info info;
iw_get_basic_config(skfd, "wlan0", &(info.b));
iw_sockets_close(skfd);
```

---

## 6. Key Differences vs XGS Modem

| Feature | 040-NS (this) | 050-XGS |
|---------|---------------|---------|
| Architecture | ARMv7-A 32-bit (armv7l) | AArch64 64-bit |
| Triple | arm-linux-gnueabi | aarch64-linux-gnu |
| Float ABI | **soft** (VFP NOT in kernel — `-mfloat-abi=soft` required!) | hard (AArch64 default) |
| glibc | 2.22 | 2.32 |
| Kernel | 4.4.115 | 5.4.55 |
| Linker | ld-linux.so.3 | ld-linux-aarch64.so.1 |
| Cores | 2 | 4 |
| Connection | SSH (dropbear 2020.81) | Telnet port 23 |
| Upload primary | SCP / HTTP+wget | HTTP+wget |
| Upload fallback | TFTP | base64 over telnet (busybox2) |
| busybox2 base64 | NO | YES (busybox2 v1.26.2) |
| OpenSSL | 1.0 only | 1.0 + 1.1 |
| libadam.so | NO | YES |
| libapi_lib_prolinecmd | NO | YES |

---

## 7. C Coding Notes

### Binary size limits
- `/tmp/var/tmp` is tmpfs — no persistent storage, lost on reboot.
- RAM is ~480 MB, tmpfs typically ~240 MB max. Keep binaries reasonable.
- Static binaries are large but self-contained. Dynamic is preferred for small tools.

### glibc 2.22 restrictions
- Missing functions added after 2.22: `getentropy`, `explicit_bzero`, `reallocarray`,
  many C11/POSIX.1-2008 extensions.
- Compile with `-D_GNU_SOURCE` for GNU extensions (sockets, etc.).

### Float ABI
- **MUST use `-mfloat-abi=soft`** — VFP/NEON is NOT enabled in the kernel.
  `-mfloat-abi=softfp` generates VFP instructions for computations → SIGILL.
- Do NOT specify `-mfpu=vfpv4` or `-mfpu=neon-vfpv4` — irrelevant without VFP.
- Software float is slow for intensive computations but the only correct choice.
- **NEVER link against gnueabihf libraries** — ABI mismatch (wrong dynamic linker).

### Stack and memory
- Default stack is 8 MB (ulimit). BusyBox shell may have lower limits.
- Use `malloc`/`free` for large buffers; avoid large stack allocations.

### Threading
- pthreads work fine (`-lpthread`).
- Thread stack size may need adjustment on embedded: `pthread_attr_setstacksize`.

### Signal handling
- Standard POSIX signals available.
- `SIGKILL`/`SIGTERM` work as expected.

### Network programming
- Standard BSD sockets work (AF_INET, AF_INET6).
- `AF_NETLINK` works for netlink communication.
- `iptables` / `ebtables` manipulation: use system() or netfilter libs.

### File system
- `/tmp` is tmpfs (in RAM), no persistence.
- `/userfs` is the persistent user filesystem (JFFS2 or similar).
- **Do NOT write to /userfs arbitrarily** — it can fill up or corrupt config.
- `/etc` is read-only overlayfs or flash mount.

### Debugging without tools
- No `strace`, `gdb`, `valgrind` on device.
- Use `fprintf(stderr, ...)` and check `/proc/PID/status`, `/proc/PID/maps`.
- Check `/proc/PID/maps` to verify library loading.
- Test with static binary first to rule out missing library issues.

### OpenSSL
- Only OpenSSL 1.0.x (`libcrypto.so.1.0.0`) is available.
- NO OpenSSL 1.1 (unlike XGS which has both 1.0 and 1.1).
- Include: link with `-lcrypto` or `-lssl -lcrypto`.

### Device interaction
- No `id` binary — use `whoami` or read `/proc/self/status`.
- No `df` in busybox v1.00 — check `/proc/mounts` and `statfs()`.
- No `sort`, `tail` in busybox v1.00.
- `hexdump` options: `-b`, `-c`, `-d`, `-o`, `-s`, `-n`, `-v`, `-x` (no `-C`).

---

## 8. Cortex-A53 AArch32 Optimization Guide

### Why AArch32 on Cortex-A53 matters (and its limitations)
The Cortex-A53 runs in AArch32 (armv7l) mode on NS. Kernel 4.4.115 was compiled
**without `CONFIG_VFP`** — VFP/NEON is absent from CPU features.

Available accelerations:
- A53's in-order dual-issue integer pipeline (better than A7's single-issue)
- Larger L1 caches (32 KB I + 32 KB D per core)
- Hardware integer divide (`idiva`/`idivt` — SDIV/UDIV instructions)
- Hardware CRC32 (`crc32` in /proc/cpuinfo)
- Enhanced DSP (`edsp` — SIMD integer on byte/halfword)

NOT available on NS:
- VFP / VFPv4 / NEON — kernel lacks CONFIG_VFP → SIGILL on any FP instruction

### Compiler flags for maximum performance
```bash
# Maximum tuned release build (NO VFP — software float only)
arm-linux-gnueabi-gcc \
  -march=armv7-a+crc \
  -mtune=cortex-a53 \
  -mfloat-abi=soft \
  -O2 \
  -fomit-frame-pointer \
  -ffunction-sections -fdata-sections \
  -Wl,--gc-sections \
  source.c -o output

# Size-sensitive
arm-linux-gnueabi-gcc \
  -march=armv7-a+crc \
  -mtune=cortex-a53 \
  -mfloat-abi=soft \
  -Os \
  -fomit-frame-pointer \
  source.c -o output
```

### Hardware CRC32
```c
#include <arm_acle.h>   // ARM C Language Extensions
// Requires: -march=armv7-a+crc

uint32_t crc = 0xFFFFFFFF;
crc = __crc32b(crc, byte_value);   // CRC32 of one byte
crc = __crc32w(crc, word_value);   // CRC32 of one word (4 bytes)
crc = __crc32h(crc, half_value);   // CRC32 of halfword (2 bytes)
crc ^= 0xFFFFFFFF;                 // finalize
```
Roughly 4–8x faster than software CRC32 table. Hardware unit confirmed via `crc32`
in /proc/cpuinfo CPU features. Use `-march=armv7-a+crc` to enable.

### Integer divide acceleration
`idiva`/`idivt` = SDIV/UDIV instructions available. GCC emits these automatically
at `-march=armv7-a` — no special code needed. Division is ~10 cycles (hardware)
instead of ~30+ cycles on softdiv path.

### Software float performance
With `-mfloat-abi=soft`, float operations go through libgcc:
- Addition/subtraction: ~5–15 cycles (software emulation)
- Multiplication: ~20–30 cycles
- Division: ~50–100 cycles
Avoid heavy floating-point in hot loops. Use integer arithmetic where possible.
For fixed-point math: scale by 1000 or 65536 and use integer ops.

### Memory access patterns
- Cortex-A53 has a hardware prefetcher; sequential access is well-optimized.
- Avoid random pointer chasing in hot loops (cache miss = ~100 cycles L2, ~300 DRAM).
- Alignment: ARM still benefits from aligned access (4-byte align for `int`, 8-byte for `double`).
  Unaligned access works (no SIGBUS unlike MIPS) but incurs a pipeline penalty.
- Prefer `__builtin_prefetch(ptr, 0, 3)` ahead of large sequential reads.

### Timing
```c
#include <time.h>
struct timespec t0, t1;
clock_gettime(CLOCK_MONOTONIC, &t0);
// ... work ...
clock_gettime(CLOCK_MONOTONIC, &t1);
long ns = (t1.tv_sec - t0.tv_sec) * 1000000000L + (t1.tv_nsec - t0.tv_nsec);
```
Do NOT use BogoMIPS (50.00) or `gettimeofday` for precise timing.

### Thread/core affinity
CPU features show 2 cores. Pin threads with:
```c
#include <sched.h>
cpu_set_t cs; CPU_ZERO(&cs); CPU_SET(0, &cs);
sched_setaffinity(0, sizeof(cs), &cs);
```
Or from shell: `taskset -p 0x3 PID` (both cores). Available on device: `/bin/taskset`.

---

## 9. System Parameters (confirmed via /proc/sys)

### Socket / TCP buffers
```
net.core.rmem_max    = 1600000    (~1.5 MB)
net.core.wmem_max    = 245760     (~240 KB)
net.core.somaxconn   = 128        (max pending connections per listen socket)
net.ipv4.tcp_wmem    = 4096 16384 3805184
net.ipv4.tcp_rmem    = 4096 87380 3805184
```
rmem_max is large (1.5 MB) — NS handles big receive buffers fine.
wmem_max is more modest (240 KB). Use `setsockopt(SO_SNDBUF)` to tune.

### Resource limits
```
stack size      = 8192 KB
max processes   = 1874
max open files  = 1024
file-max        = 47966 (system-wide)
pipe-max-size   = 1048576 (1 MB)
pid_max         = 32768
```

### Memory
```
MemTotal:    480044 kB  (~469 MB)
MemFree:     ~170 MB idle
MemAvailable:~197 MB
Slab:         63444 kB  (large slab — platform drivers using lots of slab memory)
SwapTotal:   0          (no swap)
```

### Running services (key daemons — do not kill)
| Process | Binary | Function |
|---------|--------|----------|
| `ubusd` | /userfs/bin/ubusd | ubus IPC daemon — backbone for svchost services |
| `omci` | /userfs/bin/omci | GPON OMCI protocol handler |
| `homenas` | /userfs/bin/homenas | Home NAS/storage service |
| `svchost -c cfg.svc` | /userfs/bin/svchost | Config manager service |
| `svchost -c pon.svc` | /userfs/bin/svchost | PON manager service |
| `svchost -c wan.svc` | /userfs/bin/svchost | WAN manager service |
| `svchost -c wlan.svc` | /userfs/bin/svchost | WiFi manager service |
| `tr69` | /userfs/bin/tr69 | TR-069 CWMP (ISP management) |
| `boa` | /userfs/bin/boa | HTTP/HTTPS web management |
| `dropbear` | - | SSH server (port 22) — our access method |
| `utelnetd` | - | Telnet server (port 23) |
| `bftpd` | /userfs/bin/bftpd | FTP server — **DO NOT PUT** files! |
| `dnsmasq` | - | DNS/DHCP |
| `dhcp6c` | - | IPv6 DHCP client |
| `crond` | - | Cron scheduler (can schedule your own tasks!) |
| `one_agent` | /userfs/bin/one_agent | VNPT provisioning agent |
| `vnptt_mesh_com` | - | VNPT mesh network coordinator |
| `ez-ipupdate` | - | Dynamic DNS updater |
| `pppd` | - | PPPoE WAN (ppp8) |

### Open ports (confirmed via /proc/net/tcp)
```
TCP  0.0.0.0:21    LISTEN   FTP (bftpd) — DO NOT PUT files!
TCP  0.0.0.0:22    LISTEN   SSH (dropbear) — our access method
TCP  0.0.0.0:23    LISTEN   Telnet (utelnetd)
TCP  0.0.0.0:9000  LISTEN   Extended management (web/API on port 9000)
```
**Safe port range for your apps**: 8000–8999 (9000 is already in use!)

### MTD / Flash layout
```
mtd0:  512 KB   bootloader       ← DO NOT WRITE
mtd1:  256 KB   romfile          ← factory defaults
mtd2:  ~2.57 MB kernel
mtd3:  ~12.4 MB rootfs           ← squashfs, read-only
mtd4:  30 MB    tclinux          ← combined kernel+rootfs A
mtd5:  256 B    kernel_slave
mtd6:  64 KB    rootfs_slave
mtd7:  30 MB    tclinux_slave    ← combined kernel+rootfs B
mtd8:  1 MB     config           → /usr/config/WLan/MAP (jffs2)
mtd9:  10 MB    userdata         → /tmp/userdata (jffs2, PERSISTENT!)
mtd10: 10 MB    safedata         → /tmp/etc/safegate (jffs2, PERSISTENT!)
mtd11: ~2.25 MB reservearea
```
MTD9 (`/tmp/userdata`) is the main persistent writable area (10 MB).
Use this partition for persistent tools and configs.

### df not available
`df` binary is absent on this device. To estimate space usage:
```bash
busybox du -sh /tmp/userdata/
```

### Cron scheduling
`crond` is running and `/usr/bin/crontab` is available:
```bash
crontab -e    # edit crontab (uses vi-like editor)
# Example: run your program every minute
* * * * * /tmp/var/tmp/myapp >> /tmp/myapp.log 2>&1
```
To survive reboots, add your crontab entry to `/tmp/userdata/startup.sh`.
