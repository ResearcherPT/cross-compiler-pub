# VNPT HG1040-H — Cross-Compile & Dev Notes

**Collected**: 2026-04-21  
**Model**: VNPT HG1040-H  
**SoC**: EcoNet EN751221 (MIPS 34Kc, big-endian)  
**Access**: Telnet `admin@YOUR_MODEM_IP` port 23  
**Telnet auth**: Standard login:/Password: prompts

---

## 1. Hardware

| Field          | Value |
|----------------|-------|
| CPU            | MIPS 34Kc V5.8 (big-endian) |
| Cores          | 4 |
| Platform       | EcoNet EN751221 SOC |
| CPU ASEs       | mips16, dsp, mt (MultiThread) — **NO fpu** in ASE list |
| BogoMIPS       | 598.01 (core 0) / 448.92 (cores 1–3) |
| RAM            | 255 MB (255464 kB total, ~180 MB free at idle) |
| Kernel         | Linux 2.6.36 #3 SMP |
| Kernel builder | gcc 4.3.6 (Buildroot 2012.05) |
| Build date     | 2020-11-10 |
| C library      | uClibc 0.9.33.2 (NOT glibc!) |
| BusyBox        | v1.00 (2020-11-10) — very old, minimal applets |
| Shell          | /bin/sh → busybox ash, hostname: `tc` |
| WiFi chip      | MediaTek MT7615 (`mt7615_ap.ko`) |
| Dropbear       | SSH server present |
| Flash layout   | squashfs root (RO) + dual-bank tclinux A/B + yaffs2 data partitions |

---

## 2. Toolchain (CRITICAL — READ CAREFULLY)

### Target triple
```
mips-linux-uclibc
```
The device uses **uClibc 0.9.33.2** (not glibc). The dynamic linker is:
```
/lib/ld-uClibc.so.0
```
Binaries compiled against glibc (e.g. `mips-linux-gnu`) will fail at runtime with
"not found" or "no such file" because the interpreter path won't match.

### Endianness — CONFIRMED BIG-ENDIAN
`uname -m` returns `mips` (not `mipsel`). On Linux/MIPS:
- `mips`   = big-endian 32-bit
- `mipsel` = little-endian 32-bit

**Do NOT use `mipsel-*` toolchains** — the binaries will crash immediately.

### MIPS variant
MIPS 34Kc supports **MIPS32 Release 2** ISA:
- `-march=mips32r2` (recommended — uses full instruction set)
- Has DSP R2 extensions (`-mdspr2` if needed)
- Has MIPS16e (compressed instructions, not recommended for general use)

### uClibc vs glibc — key difference
- **Static builds**: Use any MIPS big-endian compiler (musl, glibc, uclibc) — `-static` eliminates the libc dependency entirely. **This is the recommended approach on macOS.**
- **Dynamic builds**: Must use `mips-linux-uclibc` (Buildroot / crosstool-ng) — glibc and musl have incompatible ABI with uClibc 0.9.33.2.

### ⚠️ CRITICAL: No hardware FPU on H modem

The EN751221 kernel does NOT have `CONFIG_CPU_HAS_FPU` enabled.
`/proc/cpuinfo` ASEs: `mips16 dsp mt` — **no `fpu` entry**.

Any binary that generates FPU/CP1 instructions (e.g. `-mhard-float` or default clang)
will get **SIGILL** on double-precision operations. Single-precision may occasionally
survive constant-folding but must not be relied on.

**Always compile with `-msoft-float`** — all float/double operations use libgcc software emulation.
No `-mfpu`, no `-mhard-float`, no `-msingle-float`.

Device binary analysis confirms: zero FPU instructions in downloaded firmware binaries.

### Recommended compile flags
```bash
mips-linux-uclibc-gcc \
  -march=mips32r2 -mtune=34kc \
  -msoft-float \
  -fomit-frame-pointer -fno-strict-aliasing \
  -O2 -Wall \
  -static \
  -o output source.c
```
- `-msoft-float`: **required** — all float/double via software (libgcc). No FPU.
- `-march=mips32r2`: full MIPS32r2 ISA; 34Kc supports `ext`/`ins`/`seb`/`seh`/`wsbh`
- `-mtune=34kc`: 34Kc pipeline scheduling (dual-issue, DSP)
- `-static`: avoids uClibc ABI mismatch entirely (see above)
- Big-endian is the default for `mips-linux-*` targets, no `-meb` needed
- `-fomit-frame-pointer`: frees `$fp` register (O32 ABI uses it for frame pointer)
- `-fno-strict-aliasing`: prevents broken opts on type-punning (network code)

### For dynamic builds (Linux host only)
```bash
# Requires mips-linux-uclibc toolchain (Buildroot or Bootlin)
mips-linux-uclibc-gcc \
  -march=mips32r2 -mtune=34kc \
  -msoft-float \
  -fomit-frame-pointer -fno-strict-aliasing \
  -O2 -Wall \
  -o output source.c
```
Dynamic binaries work only with a uClibc 0.9.33.2-compatible toolchain.

### macOS: LLVM/clang + muslsf sysroot (verified working)
No macOS-native MIPS big-endian GCC exists in Homebrew (only mipsel). Use LLVM clang
with the `mips-linux-muslsf` (soft-float musl) sysroot from musl.cc:
```bash
# One-time setup
brew install llvm lld@20
curl -L https://musl.cc/mips-linux-muslsf-cross.tgz | tar xz -C /opt/homebrew/opt/

CLANG="/opt/homebrew/opt/llvm/bin/clang"
SYSROOT="/opt/homebrew/opt/mips-linux-muslsf-cross/mips-linux-muslsf"
LD_LLD="/opt/homebrew/Cellar/lld@20/$(ls /opt/homebrew/Cellar/lld@20)/bin/ld.lld"
GCC_LIB="/opt/homebrew/opt/mips-linux-muslsf-cross/lib/gcc/mips-linux-muslsf/11.2.1"

$CLANG -target mips-linux-muslsf \
  -march=mips32r2 -mtune=34kc \
  -msoft-float \
  -fomit-frame-pointer -fno-strict-aliasing \
  --sysroot="$SYSROOT" \
  -fuse-ld="$LD_LLD" \
  -L"$GCC_LIB" -B"$GCC_LIB" \
  -O2 -static \
  -o output source.c -lm
```
> **IMPORTANT**: use `mips-linux-muslsf` (soft-float `sf` variant), NOT `mips-linux-musl`
> (which uses hard double-float and will cause linker FP ABI mismatch error).

---

## 3. Install Toolchain

### macOS — LLVM/clang + muslsf sysroot (recommended, verified)
No native macOS MIPS big-endian GCC exists in Homebrew (`messense/macos-cross-toolchains`
only has `mipsel`, little-endian). Use LLVM clang with the soft-float musl sysroot:
```bash
brew install llvm
brew install lld@20
curl -L https://musl.cc/mips-linux-muslsf-cross.tgz | tar xz -C /opt/homebrew/opt/
```
Then compile with the flags shown in section 2 "macOS: LLVM/clang + muslsf sysroot".

### macOS — Alternative: download Bootlin toolchain for Linux (Docker only)
Bootlin pre-built MIPS toolchains are Linux x86_64 binaries — unusable directly on macOS:
- https://toolchains.bootlin.com/releases_mips.html
  Requires Docker or a Linux VM to use.

### Linux (Ubuntu/Debian — static or dynamic)
```bash
# Option A: glibc-based (static builds only)
sudo apt-get install gcc-mips-linux-gnu binutils-mips-linux-gnu
# compiler: mips-linux-gnu-gcc

# Option B: musl-based (static builds only)
# apt does not have mips-linux-musl; use Bootlin or crosstool-ng

# Option C: uClibc toolchain (dynamic builds)
# Download from https://toolchains.bootlin.com/releases_mips.html
# Select: mips, uclibc-ng (ABI-compatible with 0.9.33.2)
# Extract and add to PATH
```

### Docker (cross-platform, uClibc dynamic builds)
```bash
docker run --rm -v "$PWD":/work -w /work \
  buildroot/base \
  mips-linux-uclibc-gcc -march=mips32r2 -O2 -static -o hello hello.c
```

### Windows
WSL2 + Ubuntu → use Linux instructions above.

---

## 4. Connection & Upload

### Telnet login
```
telnet YOUR_MODEM_IP 23
# Wait for: login:
# Send: YOUR_USERNAME
# Wait for: Password:
# Send: YOUR_PASSWORD
```
Access via `h_build.py shell` or `make shell`.

### Upload methods (FTP PROHIBITED — triggers bftpd flash write + reboot)
| Priority | Method | How |
|----------|--------|-----|
| 1 | echo-hex over telnet | `echo -ne '\xNN...' > /tmp/var/tmp/FILE` in chunks via telnet |
| 2 | TFTP from host | Host runs `tftpd`, device: `tftp -g -r FILE -l DEST HOST PORT` |

**FTP restriction**: bftpd on device writes to flash → reboot. **Never PUT files via FTP.**  
FTP download from your own server: `ftpget -u user -p pass HOST local remote` is OK.

**HTTP**: No `wget` or `curl` on this device. HTTP download is NOT available.

**echo-hex details**:
- Uses `echo -ne '\xNN\xNN...'` chunks (~512 bytes each)
- Appends to file with `>>` operator
- Works through any NAT/firewall (no server on host needed)
- Slow for large binaries (~5-10 KB/s)
- Static binaries ≈ 300 KB typical; dynamic ≈ 10-30 KB typical

**TFTP details**:
```bash
# On host (Python):
pip3 install tftpy
python3 -c "import tftpy; tftpy.TftpServer('/tmp/serve').listen('0.0.0.0', 19193)"

# On device:
tftp -g -r hello -l /tmp/var/tmp/hello 192.168.X.X 19193
```
Note: host must have a public IP reachable from the device. Set `H_TFTP_IP` env var.

### Writable directories
```
/tmp/var/tmp/    ← tmpfs (RAM), confirmed writable, volatile (reset on reboot)
/tmp/            ← tmpfs (RAM), confirmed writable, volatile (reset on reboot)
/tmp/userdata/   ← yaffs2 on mtdblock8 (~30 MB) — PERSISTENT across reboots!
/tmp/yaffs/      ← yaffs2 on mtdblock9 (~21 MB) — PERSISTENT across reboots!
```
**Key**: `/tmp/userdata/` and `/tmp/yaffs/` are yaffs2 flash partitions — data survives reboots.
Use these for tools/configs you want to keep. `/tmp/` has more free space for temporary work.
**WARNING**: Do NOT fill yaffs2 partitions — limited erase cycles and no wear leveling info.

---

## 5. Available Binaries on Device

### /bin/ (BusyBox v1.00 applets)
`ash busybox cat chmod cp date dd dmesg echo egrep false fgrep grep gunzip gzip hostname ip kill ln login ls mkdir more mount mv netstat pidof ping ping6 ps pwd rm rmdir sed sh sleep tar true umount uname usleep zcat`

> **Note**: This BusyBox v1.00 is much more stripped than NS/XGS — many applets missing.
> Notable absences: `hexdump`, `wget`, `curl`, `base64`, `awk`, `sort`, `tail`, `find` (in /bin/).

### /usr/bin/ (from userfs)
`LogFileParser [ algcmd basename br2684ctl brctl cpu crontab cut dbgmgr dirname dropbear ebtables env eponcmd eponmapcmd epon expr find firewallcmd free gponmapcmd head hwnat ip ip6tables iptables killall mpstat nslookup passwd ponmacfiltercmd ponvlancmd portbindcmd pppd prolinecmd qoscmd racoon renice setkey sifm smuxctl sys taskset tcci tce tcwdog test tftp top traceroute uptime utelnetd w wan wlanphxcmd wscd yes`

### /userfs/bin/ (service daemons)
`ated bftpd bndstrg2 boa cfg_manager dbgmgr devstats dhcp6c dhcp6s dhcrelay dnsmasq dropbear ecmh epon_oam etherd ethphxcmd ez-ipupdate fe gponmgr hw_nat igmpproxy inetd iwpriv mtd ntpclient omci openssl pcie ponmgr ppe pppoe-relay qdmamgr_lan qdmamgr_wan radvd ripd siproxd skbmgr switchmgr tcapi tftpd tr69 traceroute6 vconfig vnptt_acsd vnptt_mond zebra`

### Key tools
| Tool | Path | Notes |
|------|------|-------|
| `tftp` | `/usr/bin/tftp` | BusyBox tftp client: `-g -r FILE -l LOCAL HOST [PORT]` |
| `tftpd` | `/userfs/bin/tftpd` | TFTP server daemon |
| `openssl` | `/userfs/bin/openssl` | OpenSSL CLI |
| `find` | `/usr/bin/find` | Find files |
| `head` | `/usr/bin/head` | First N lines |
| `cut` | `/usr/bin/cut` | Cut fields |
| `top` | `/usr/bin/top` | Process monitor |
| `killall` | `/usr/bin/killall` | Kill by name |
| `iptables` | `/usr/bin/iptables` | v1.4.10, can open ports |

### Tools NOT available
- `wget`, `curl` (no HTTP download!)
- `hexdump` (not compiled into BusyBox on this device)
- `base64` (not compiled)
- `sort`, `tail`, `awk` (BusyBox v1.00 stripped)
- `python`, `python3`
- `nc` / `netcat`
- `strace`, `gdb`, `ldd`, `readelf`, `file`
- `printf` as shell builtin (ash on v1.00)

---

## 6. Libraries in /lib/

### uClibc 0.9.33.2 (C runtime)
```
/lib/ld-uClibc-0.9.33.2.so
/lib/ld-uClibc.so.0              ← dynamic linker (NOT ld-linux.so.3!)
/lib/libuClibc-0.9.33.2.so
/lib/libc.so.0                   ← uClibc main library (NOT libc.so.6!)
/lib/libm-0.9.33.2.so            /lib/libm.so.0
/lib/libpthread-0.9.33.2.so      /lib/libpthread.so.0
/lib/libdl-0.9.33.2.so           /lib/libdl.so.0
/lib/librt-0.9.33.2.so           /lib/librt.so.0
/lib/libcrypt-0.9.33.2.so        /lib/libcrypt.so.0
/lib/libresolv-0.9.33.2.so       /lib/libresolv.so.0
/lib/libnsl-0.9.33.2.so          /lib/libnsl.so.0
/lib/libutil-0.9.33.2.so         /lib/libutil.so.0
/lib/libthread_db-0.9.33.2.so    /lib/libthread_db.so.1
/lib/libgcc_s.so                 /lib/libgcc_s.so.1
```

**uClibc**: Lightweight embedded C library. Key differences vs glibc:
- Soname `.so.0` (glibc uses `.so.6`) — dynamic linker is `ld-uClibc.so.0`
- Missing: `backtrace()`, `getentropy()`, many GNU extensions, some POSIX.1-2008 APIs
- `pthread_cancel()` behavior slightly different (more POSIX strict)
- `printf` lacks some glibc format extensions (`%a`, `%m`)
- `regex.h` available but limited (no `REG_ENHANCED`)
- Version 0.9.33.2 is the last stable release (Dec 2012); succeeded by uClibc-ng
- Online: https://uclibc.org/ (old) / https://uclibc-ng.org/ (maintained fork)

Link: `-lm`, `-lpthread`, `-ldl`, `-lrt`, `-lcrypt` etc. (**Note `.so.0` not `.so.6`!**)

### Crypto / TLS
```
/lib/libcrypto.so                ← OpenSSL 1.0.x
/lib/libcrypto.so.1.0.0
/lib/libssl.so                   /lib/libssl.so.1.0.0
/lib/libmatrixssl.so
```

**libcrypto / libssl (OpenSSL 1.0.x)**:
- Full OpenSSL 1.0.x cryptographic library + SSL/TLS layer
- AES, RSA, DH, DSA, SHA-*, MD5, HMAC, X.509, etc.
- **EOL since Dec 2019** — has known unpatched CVEs (e.g. Heartbleed was 1.0.1 era)
- API differs from OpenSSL 1.1.x: must use old init APIs (`SSL_library_init()` instead of auto-init)
- NO OpenSSL 1.1 on this device (unlike XGS which has both)
- Online: https://www.openssl.org/docs/man1.0.2/
- Link: `-lssl -lcrypto`

**libmatrixssl.so**:
- Embedded TLS library optimized for constrained devices — much smaller than OpenSSL
- Supports TLS 1.0–1.2, ECDHE, RSA, AES, ChaCha
- Commercial + open-source versions exist; device version is likely customized
- Open-source version: https://github.com/matrixssl/matrixssl
- API differs significantly from OpenSSL; not a drop-in replacement
- Primarily used internally by the modem's TR-069/web server
- Link: `-lmatrixssl`

### XML
```
/lib/libmxml.so                  /lib/libmxml.so.1
/lib/libmxml.so.1.4              ← Mini-XML 1.x
```

**libmxml (Mini-XML)**:
- Lightweight XML parsing/writing library
- Provides DOM-like tree API + SAX-like streaming via callbacks
- Well-documented open-source library
- Online docs: https://www.msweet.org/mxml/ (note: 1.x API, not the newer 3.x)
- Include: `#include <mxml.h>`, Link: `-lmxml`
- Example: `mxml_node_t *tree = mxmlLoadString(NULL, xml, MXML_TEXT_CALLBACK);`
- **Version on device**: 1.4 — `mxmlSaveString()`, `mxmlFindElement()` etc. are available
- Note: version 1.4 API differs from 3.x in node type constants and callback signatures

### Networking (platform)
```
/lib/libmtkswitch.so             /lib/libmtkswitch.so.1
/lib/libmtkswitch.so.1.0         ← MediaTek switch driver API
/lib/libecnt_lib_dbg.so          ← EcoNet debug library
```

**libmtkswitch**:
- MediaTek/EcoNet internal Ethernet switch management
- Allows setting VLAN, port state, link speed, QoS via ioctl
- Proprietary: no public header or documentation
- Used by `switchmgr`, `hw_nat`, `ebtables` support

**libecnt_lib_dbg**:
- EcoNet platform debug/logging utility
- Used by other platform daemons for trace output
- Proprietary, no public documentation

### VNPT API — PON platform (libapi_*)
All in `/lib/`, each as `.so`, `.so.1`, `.so.1.0.0`:
```
libapi_lib_eponmgr     ← EPON (802.3ah) ONU manager
libapi_lib_fe          ← Fast Entry / hardware forwarding engine
libapi_lib_gponmgr     ← GPON (G.984) ONU manager
libapi_lib_pcie        ← PCIe peripheral interface
libapi_lib_ppe         ← Packet Processing Engine
libapi_lib_qdmamgr_lan ← QDMA DMA controller (LAN side)
libapi_lib_qdmamgr_wan ← QDMA DMA controller (WAN side)
libapi_lib_switchmgr   ← Ethernet switch manager
libapi_lib_utility     ← Platform utility functions
```

**libapi_lib_eponmgr**: EPON (IEEE 802.3ah) ONU management API — register ONU, LLID management, OAM messaging. Wraps the `epon_oam` daemon interface. Proprietary.

**libapi_lib_gponmgr**: GPON (ITU-T G.984) ONU management — PLOAM/OMCI state machine, T-CONT/GEM port allocation. Wraps `gponmgr` daemon. Proprietary.

**libapi_lib_fe**: Hardware fast-path forwarding engine. Manages hardware NAT/routing table entries directly in the EN751221 NPU. Used by `hw_nat`. Proprietary.

**libapi_lib_ppe**: Packet Processing Engine API — traffic classification, QoS marking, hardware acceleration. Proprietary.

**libapi_lib_qdmamgr_lan/wan**: Queue DMA manager for LAN and WAN data paths. Handles DMA ring configuration for the hardware packet engine. Proprietary.

**libapi_lib_switchmgr**: High-level switch management (VLAN tables, port mirroring, STP). Used by `switchmgr` daemon. Proprietary.

**libapi_lib_utility**: Common platform utilities (string helpers, config file access, IPC with other daemons). Proprietary.

All `libapi_*` libs: no public headers or documentation. CLI commands like `eponcmd`, `qoscmd`, `sys`, `wan` act as thin shells calling these APIs.

### PON stack libraries
```
/lib/libepon.so          /lib/libepon.so.1      ← EPON OAM/MPCP stack
/lib/libeponmap.so       /lib/libeponmap.so.1   ← EPON LLID→GEMPORT map
/lib/libgponmap.so       /lib/libgponmap.so.1   ← GPON T-CONT/GEM map
/lib/libpon_mac_filter.so /lib/libpon_mac_filter.so.1  ← PON MAC ACL
/lib/libpon_vlan.so      /lib/libpon_vlan.so.1  ← PON VLAN translation
/lib/libxpon_igmp.so     /lib/libxpon_igmp.so.1 ← xPON IGMP snooping
```

**libepon**: EPON MAC/OAM/MPCP (Multi-Point Control Protocol) implementation. Handles discovery, link registration, OAM heartbeat. Used by `epon_oam` and `ponmgr`. Proprietary.

**libeponmap / libgponmap**: Map PON logical channels (LLID/T-CONT) to upstream data queues. Proprietary.

**libpon_mac_filter**: MAC-based access control at the PON level (whitelist/blacklist). Used by `ponmacfiltercmd`. Proprietary.

**libpon_vlan**: VLAN translation rules applied to PON frames (Customer → Service VLAN). Used by `ponvlancmd`. Proprietary.

**libxpon_igmp**: Hardware-assisted IGMP snooping for both EPON and GPON (xPON = either). Routes multicast groups through PON uplink. Used by `xponigmpcmd`. Proprietary.

### TC API (libtcapi)
```
/lib/libtcapi.so         /lib/libtcapi.so.1
/lib/libtcapi.so.1.4     ← TrendChip/EcoNet configuration API
```

**libtcapi**: TrendChip (later EcoNet, then MediaTek) board-level configuration API. Provides key-value access to the device's NVRAM/flash configuration store (similar to UCI on OpenWRT). Used by virtually every daemon on the device for reading/writing modem settings. Proprietary; accessed from CLI via `tcapi` command. Example via shell: `tcapi get Wan_Entry0 WanEnable`.

### Other platform libraries
```
/lib/libopensource.so    /lib/libopensource.so.1
/lib/libopensource.so.1.4                         ← OpenSource wrappers
/lib/libvnptt.so                                  ← VNPT-specific utilities
/lib/libcompileoption.so /lib/libcompileoption.so.1
/lib/libcompileoption.so.1.4                      ← Compile-time option flags
```

**libopensource**: Thin wrapper around open-source components integrated into the firmware (OpenSSL, Mini-XML, etc.). Provides version-check and init helpers. Proprietary.

**libvnptt**: VNPT-specific functions — network activation, VNPT provisioning, hardware ID. Used by `vnptt_acsd` and `vnptt_mond`. Proprietary.

**libcompileoption**: Exposes which firmware features were compiled in, at runtime. Used by daemons to check feature availability without recompiling. Proprietary.

### PPP libraries
```
/lib/libpppoe.so         ← PPPoE (RFC 2516) client library
/lib/libpppoatm.so       ← PPPoATM (RFC 2364) over DSL ATM
```

**libpppoe**: PPP over Ethernet implementation. Provides session establishment (PADI/PADO/PADR/PADS), LCP/IPCP negotiation hooks. Used by `pppd`. Not identical to Roaring Penguin pppoe — this is EcoNet's embedded variant. Link: `-lpppoe`.

**libpppoatm**: PPP over ATM (for ADSL/VDSL lines using ATM transport). Used with `br2684ctl` for bridge/routed mode. Link: `-lpppoatm`.

### Wireless tools
```
/lib/libiw.so.28         ← Wireless Tools library (libiw 28)
```

**libiw**: Wireless Extensions (WEXT) library. Provides `iw_*` functions for scanning, setting channel, SSID, key, etc. via SIOCGIWXXXX/SIOCSIWXXXX ioctls. Used by `iwpriv` and `wlanphxcmd`. Online: https://hewlettpackard.github.io/wireless-tools/Tools.html — **Note**: WEXT is deprecated in Linux 3.x+ in favor of nl80211/cfg80211 (still works on 2.6.36). Include: `<iwlib.h>`, Link: `-liw`.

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
Ethernet bridge table (ebtables) match/target extension modules. Loaded dynamically by the `ebtables` tool. Same as in NS/XGS — standard ebtables plugin ABI. Online: https://ebtables.netfilter.org/

---

## 7. Key Differences vs NS and XGS

| Feature | HG1040-H (this) | 040-NS | 050-XGS |
|---------|-----------------|--------|---------|
| Architecture | MIPS 32-bit big-endian | ARMv7-A 32-bit | AArch64 64-bit |
| Triple | mips-linux-uclibc | arm-linux-gnueabi | aarch64-linux-gnu |
| C library | uClibc 0.9.33.2 | glibc 2.22 | glibc 2.32 |
| Dynamic linker | ld-uClibc.so.0 | ld-linux.so.3 | ld-linux-aarch64.so.1 |
| Kernel | 2.6.36 | 4.4.115 | 5.4.55 |
| Cores | 4 (MIPS MT) | 2 | 4 |
| RAM | 255 MB | 480 MB | 444 MB |
| Connection | Telnet port 23 | SSH port 22 | Telnet port 23 |
| Upload primary | echo-hex over telnet | echo-hex over SSH | HTTP+wget |
| Upload fallback | TFTP | HTTP+wget | base64 over telnet |
| wget/curl | NO | YES | YES |
| base64 | NO | NO | YES (busybox2) |
| busybox2 | NO | NO | YES (v1.26.2) |
| hexdump | NO | YES | YES |
| sort/tail | NO | NO | NO |
| OpenSSL 1.0 | YES | YES | YES |
| OpenSSL 1.1 | NO | NO | YES |
| libcurl | NO | YES | YES |
| somaxconn | 128 | 128 | 4096 |
| tcp_wmem max | 992000 | 3805184 | 3585952 |
| rmem_max | 137216 | 1600000 | 1600000 |
| Max processes | 997 | 1874 | 1766 |
| threads-max | 1994 | ~1000 | 3533 |
| PON type | EPON + GPON (hybrid) | GPON | XGS-PON |
| WiFi chip | MT7615 | MT7615 class | MT7916 (WiFi 6) |
| SoC | EcoNet EN751221 | MediaTek EN7523 (likely) | Airoha/MediaTek EN7572 |
| Static build | STRONGLY RECOMMENDED | optional | optional |

---

## 8. C Coding Notes

### Use `-static` by default
With uClibc 0.9.33.2, the safest and most portable approach is static linking:
```bash
-static   # self-contained, no runtime uClibc needed
```
Dynamic binaries can work if built with a matching uclibc toolchain, but static eliminates all compatibility risks and is preferred for tooling/debugging utilities.

### MIPS 32-bit — size_t is 32-bit
- `sizeof(void*) == 4`, `sizeof(long) == 4`, `sizeof(size_t) == 4`
- Big-endian: byte order matters for binary data parsing/protocol work
- Use `htobe32()`, `be32toh()` etc. from `<endian.h>` (available in uClibc)
- Or use `htonl()` / `ntohl()` from `<arpa/inet.h>`

### uClibc restrictions vs glibc
- No `backtrace()` / `backtrace_symbols()` (no `<execinfo.h>`)
- No `getentropy()` or `getrandom()` — use `/dev/urandom` instead
- No `explicit_bzero()` — use `memset()` + `compiler_barrier`
- No `reallocarray()`, `strlcpy()`, `strlcat()` — implement yourself
- `errno.h` and POSIX error codes work fine
- `<arpa/inet.h>`, `<netinet/in.h>`, `<sys/socket.h>` — fully available
- pthreads work fine (`-lpthread`); `pthread_cancel()` is slightly stricter POSIX
- `printf` no `%a` (hex float) format
- `math.h` available via `-lm` but some functions may be stubs

### Kernel 2.6.36 restrictions
- No `epoll_pwait2()`, `ppoll()` edge cases, `inotify_init1()`
- `sendmmsg()` / `recvmmsg()` NOT available (added in 2.6.33, but may not be in this build)
- `timerfd_*` functions: available (added 2.6.25)
- `eventfd()`: available (added 2.6.22)
- `signalfd()`: available (added 2.6.22)
- `AF_NETLINK` (netlink sockets): available
- No `AF_VSOCK`, no `SOCK_CLOEXEC` on very old 2.6.36
- `inotify`: available (added 2.6.13)
- Kernel modules (insmod/rmmod): available in /bin/busybox

### MIPS big-endian byte order pitfalls
```c
// Reading network data: always use network byte order functions
uint32_t val = ntohl(*(uint32_t*)ptr);

// Writing structs to file/pipe: specify endianness explicitly
// Do NOT assume native byte order matches host (x86) order
struct header { uint32_t magic; uint16_t len; };
// On MIPS BE: magic = 0x12345678 stored as bytes: 12 34 56 78
// On x86 LE:  same int stored as: 78 56 34 12
```

### No hexdump — alternative debug tricks
```bash
# Use dd + od if od is available (or od might be absent too)
dd if=/tmp/binary bs=1 count=16 2>/dev/null | od -A x -t x1z

# Use cat to show file content (raw bytes to terminal)
cat /tmp/file

# Count bytes: ls -la /tmp/file

# Simple hash check via OpenSSL:
/userfs/bin/openssl dgst -md5 /tmp/binary
```

### Echo-hex upload limitation
The BusyBox v1.00 on this device does NOT have `printf` as a standalone applet.
Use `echo -ne '\xNN\xNN...'` (confirmed working) for hex upload.
Chunk size ≤ 512 bytes to avoid command length limits.

### Static binary size
- Typical static Hello World (MIPS musl): ~100-150 KB
- Typical static utility (MIPS musl): ~200-500 KB
- `/tmp/` tmpfs has ~100-200 MB available (device RAM: 255 MB used 72 MB)
- Large static binaries are fine for `/tmp/`

### Debugging without tools
- No `strace`, `gdb`, `valgrind` on device
- Use `fprintf(stderr, "debug: %d\n", val)` and monitor telnet output
- `/proc/PID/status` — process state, VmRSS, etc.
- `/proc/PID/maps` — memory map (verify library loading)
- `top` — shows running processes and CPU load
- `dmesg` — kernel messages (MIPS exceptions show up here on crash)
- MIPS crash: `Unhandled kernel unaligned access` or `SIGBUS` = alignment fault
  - MIPS BE requires natural alignment for multi-byte loads/stores
  - `-mno-unaligned-access` compiler flag adds software alignment fixup

### Alignment (MIPS-specific, IMPORTANT)
MIPS does NOT handle unaligned memory access in hardware (unlike x86):
```c
// BAD — will SIGBUS on MIPS if ptr is not 4-byte aligned:
uint32_t *p = (uint32_t*)(buf + 1);
uint32_t v = *p;

// GOOD — use memcpy for unaligned access:
uint32_t v;
memcpy(&v, buf + 1, sizeof(v));
```
Compile with `-mno-unaligned-access` to trap and handle in software (slower).
Or use `__attribute__((packed))` structs carefully.

### Network programming
- Standard BSD sockets: `AF_INET`, `AF_INET6`, `AF_NETLINK` — all work
- No `AF_PACKET` raw sockets in uClibc 0.9.33.2? Check `SOCK_RAW` + `PF_PACKET`
- `iptables v1.4.10` available: `system("iptables -I INPUT 1 -p tcp --dport 8080 -j ACCEPT")`

---

## 9. tcapi — Reading Device Config from C

`tcapi` is the EcoNet configuration store (key-value via shared memory IPC with `cfg_manager`).

From shell:
```bash
tcapi get Wan_Entry0 WanEnable      # get WAN enable flag
tcapi get Sys Hostname              # device hostname
tcapi get Lan_Entry0 LanIpAddress   # LAN IP
```

From C code (via `libtcapi.so`): headers are not publicly available, but the library uses a simple IPC mechanism. Can be accessed via `system("tcapi get ...")` or reverse-engineering the shared memory protocol.

---

## 10. Flash Layout

| MTD | Size | Name | Notes |
|-----|------|------|-------|
| mtd0 | 256 KB | bootloader | CFE/U-Boot; **DO NOT WRITE** |
| mtd1 | 256 KB | romfile | Factory defaults (MAC, serial) |
| mtd2 | ~1.3 MB | kernel | Primary kernel image |
| mtd3 | ~8.5 MB | rootfs | Primary root filesystem |
| mtd4 | ~30 MB | tclinux | Full primary image (kernel+rootfs) |
| mtd5 | ~1.4 MB | kernel_slave | Backup kernel |
| mtd6 | ~8.7 MB | rootfs_slave | Backup rootfs |
| mtd7 | ~30 MB | tclinux_slave | Full backup image |
| mtd8 | ~30 MB | data | Persistent config (JFFS2/YAFFS) |
| mtd9 | ~21 MB | yaffs | YAFFS2 partition (extended data) |
| mtd10 | 768 KB | reservearea | Reserved |

**WARNING**: Never write to mtd0 (bootloader) — brick risk.
Access via `/userfs/bin/mtd` tool or `cat /dev/mtdN` for read.

---

## 11. System Parameters (confirmed via /proc/sys)

### Socket / TCP buffers
```
net.core.rmem_max    = 137216      (~134 KB — very small vs NS/XGS!)
net.core.wmem_max    = 137216
net.core.somaxconn   = 128         (max pending connections per listen socket)
net.ipv4.tcp_wmem    = 4096 16384 992000
net.ipv4.tcp_rmem    = 4096 87380 992000
```
**Important**: rmem_max/wmem_max are only 137 KB here (vs 1600000 on NS/XGS).
If you need larger socket buffers, use `setsockopt(SO_RCVBUF, ...)` + check actual value,
or set via `/proc/sys/net/core/rmem_max` (requires root, which we have).

### Resource limits (ulimit -a)
```
stack size    = 8192 KB
max processes = 997         ← low! (vs 1874 NS, 1766 XGS)
max open files= 1024
threads-max   = 1994        (from /proc/sys/kernel/threads-max)
pid_max       = 32768
file-max      = 25517       (system-wide open file limit)
```
H modem has the lowest process limit (997). If spawning many workers, be careful.

### Memory
```
MemTotal:   255464 kB  (~250 MB)
MemFree:    ~180 MB at idle
SwapTotal:  0          (no swap on any modem)
IMEM:       7652 bytes remaining (SoC internal memory — do not exhaust)
CommitLimit: 127732 kB  (~125 MB)
Committed_AS: 328568 kB  (already overcommitted — kernel allows up to 2x RAM)
```

### Running services (key daemons — do not kill these)
| Process | Binary | Function |
|---------|--------|----------|
| `cfg_manager` | /userfs/bin/cfg_manager | Configuration store (tcapi backend) |
| `omci` | /userfs/bin/omci | GPON/EPON OMCI protocol handler |
| `tcwdog` | - | Watchdog keeper — feeds `/dev/watchdog` |
| `boa` | /userfs/bin/boa | Web management server (HTTP/HTTPS) |
| `dropbear` | /userfs/bin/dropbear | SSH server |
| `utelnetd` | - | Telnet server (port 23) |
| `tr69` | /userfs/bin/tr69 | TR-069 CWMP management |
| `dnsmasq` | /userfs/bin/dnsmasq | DNS/DHCP server |
| `bftpd` | /userfs/bin/bftpd | FTP server — **DO NOT PUT** files via FTP! |
| `pppd` | - | PPPoE WAN connection (ppp1) |
| `dhcp6c/dhcp6s` | - | IPv6 DHCP client/server |
| `siproxd` | - | SIP ALG proxy |
| `vnptt_mond` | - | VNPT monitoring daemon |
| `crond` | /usr/sbin/crond | Cron scheduler |
| `inetd` | /userfs/bin/inetd | Super-server (may launch on-demand services) |

**Note**: All 3 user accounts (admin, operator, customer) are UID 0 (root). `customer` is the third account not found on NS/XGS.

### Open ports (confirmed via netstat -an)
```
TCP  0.0.0.0:21    LISTEN   FTP (bftpd) — DO NOT PUT files!
TCP  0.0.0.0:22    LISTEN   SSH (dropbear)
TCP  0.0.0.0:23    LISTEN   Telnet (utelnetd) — our access method
TCP  0.0.0.0:53    LISTEN   DNS (dnsmasq)
TCP  0.0.0.0:5555  LISTEN   Unknown — likely debug/management (avoid)
TCP  0.0.0.0:7547  LISTEN   TR-069 CWMP
TCP  0.0.0.0:12345 LISTEN   Unknown — avoid using this port!
TCP  :::80/443     LISTEN   HTTP/HTTPS (boa web management)
UDP  0.0.0.0:53    LISTEN   DNS
UDP  0.0.0.0:67    LISTEN   DHCP server
UDP  0.0.0.0:1900  LISTEN   UPnP SSDP (x2)
UDP  0.0.0.0:9876  LISTEN   Unknown
```
**Port selection**: Avoid 5555, 12345, 9876. Safe range for your apps: 8000–8999 (check first).

### WAN / Network
```
WAN: PPPoE on ppp1
LAN: br0 = 192.168.1.1
IPv6: check /proc/net/if_inet6 (may have link-local on ppp1)
```

### lsmod note
`lsmod` returns empty on this device — all kernel modules are compiled directly into
the kernel image (built-in) or loaded at boot before our session. Module files are
in `/lib/modules/2.6.36/` and include: `mt7615_ap.ko` (WiFi), `eth.ko`, `hw_nat.ko`,
`xpon.ko`, `qdma_lan.ko`, `qdma_wan.ko`, `ponvlan.ko` etc.
