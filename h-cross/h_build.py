#!/usr/bin/env python3
"""
h_build.py — Cross-compile & deploy tool for VNPT HG1040-H
Target: mips-linux-uclibc · uClibc 0.9.33.2 · Linux 2.6.36 · BusyBox 1.00
CPU:    MIPS 34Kc V5.8 (big-endian) · EcoNet EN751221 · quad-core
Static: STRONGLY RECOMMENDED — uClibc 0.9.33.2 dynamic ABI is hard to match

Upload: echo-hex over telnet (primary — like NS, no external server needed)
        TFTP from host server (secondary — faster, set H_TFTP_IP)
FTP:    PROHIBITED — bftpd on device triggers flash write + reboot on PUT

Usage
-----
  python h_build.py setup                     # install cross-compiler
  python h_build.py build hello.c             # static, stripped (default)
  python h_build.py build hello.c -d          # dynamic (needs uclibc toolchain)
  python h_build.py build hello.c -g -O0      # debug
  python h_build.py build hello.c -l m -D PI=3.14
  python h_build.py build hello.c --run       # build + upload + run
  python h_build.py deploy hello.c            # build + upload + run (alias)
  python h_build.py upload ./hello            # upload existing binary
  python h_build.py run hello                 # run binary already on device
  python h_build.py info                      # uname/cpu/mem via telnet
  python h_build.py shell                     # interactive telnet shell
  python h_build.py config                    # show / save device config

Device options (override config file / env vars / defaults):
  -H / --host HOST      device hostname or IP
  -U / --user USER      login username
  -P / --password PASS  login password

Config priority: CLI flag > env (H_HOST / H_USER / H_PASS) > .hm file > built-in default

Upload env vars:
  H_TFTP_IP   public/reachable IP for TFTP server fallback
              (auto-detected LAN IP if not set; WAN devices need explicit IP)

NOTES:
  - FTP upload to device is PROHIBITED (triggers flash write + reboot via bftpd).
  - echo-hex: encodes binary as \\xNN hex escapes, sends via 'echo -ne' chunks over telnet.
  - TFTP fallback: host serves file via tftpd, device 'tftp -g -r FILE -l DEST HOST PORT'.
  - Device has NO wget/curl — HTTP download is not available.
  - Default build: -static (recommended; avoids uClibc 0.9.33.2 ABI compatibility issues).
  - Device temp dir: /tmp/var/tmp and /tmp (both tmpfs, writable, no persistence).
  - MIPS big-endian: uname -m = 'mips'; use mips-* (not mipsel-*) toolchain.
  - uClibc dynamic linker: /lib/ld-uClibc.so.0 (not ld-linux.so.3).
"""

import argparse
import configparser
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

# ─── Built-in defaults ────────────────────────────────────────────────────────
_DEFAULT_HOST        = "YOUR_MODEM_IP"
_DEFAULT_USER        = "admin"
_DEFAULT_PASS        = "YOUR_PASSWORD"
_DEFAULT_PORT_TELNET = 23
_DEFAULT_PORT_FTP    = 21

CONFIG_FILE = Path(".hm")

# ─── Target / toolchain ───────────────────────────────────────────────────────
TARGET_TRIPLE = "mips-linux-uclibc"

# MIPS 34Kc is MIPS32 Release 2, big-endian.
# Big-endian is default for all mips-linux-* targets; no -meb flag needed.
# -march=mips32r2 enables full ISA available on the 34Kc core.
# -msoft-float is REQUIRED: EN751221 kernel has no CONFIG_CPU_HAS_FPU — FPU instructions
# cause SIGILL. Confirmed by testing and firmware binary analysis (zero FPU instructions).
MARCH = "mips32r2"

COMPILER_CANDIDATES = [
    "mips-linux-uclibc-gcc",            # ideal: uClibc toolchain (dynamic OK)
    "mips-buildroot-linux-uclibc-gcc",  # Buildroot uClibc (Bootlin, etc.)
    "mips-linux-gnu-gcc",               # glibc toolchain (Ubuntu; -static only)
    "mips-linux-muslsf-gcc",            # musl soft-float (macOS LLVM/muslsf sysroot)
    "mips-linux-musl-gcc",              # musl hard-float (needs -msoft-float override)
    "mips-unknown-linux-musl-gcc",      # musl variant
]
STRIP_CANDIDATES = [
    "mips-linux-uclibc-strip",
    "mips-buildroot-linux-uclibc-strip",
    "mips-unknown-linux-musl-strip",
    "mips-linux-gnu-strip",
    "mips-linux-musl-strip",
]
OBJDUMP_CANDIDATES = [
    "mips-linux-uclibc-objdump",
    "mips-buildroot-linux-uclibc-objdump",
    "mips-unknown-linux-musl-objdump",
    "mips-linux-gnu-objdump",
]
READELF_CANDIDATES = [
    "mips-linux-uclibc-readelf",
    "mips-buildroot-linux-uclibc-readelf",
    "mips-unknown-linux-musl-readelf",
    "mips-linux-gnu-readelf",
]

# Device writable tmpfs directories
DEVICE_TMP  = "/tmp/var/tmp"
DEVICE_TMP2 = "/tmp"         # fallback if /tmp/var/tmp not writable
TFTP_PORT   = 19193


# ─── Colors ───────────────────────────────────────────────────────────────────
def _color_ok():
    if os.name == "nt":
        os.system("")
        return True
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()

_C = _color_ok()

class C:
    R  = "\033[91m" if _C else ""
    G  = "\033[92m" if _C else ""
    Y  = "\033[93m" if _C else ""
    B  = "\033[94m" if _C else ""
    M  = "\033[95m" if _C else ""
    BL = "\033[1m"  if _C else ""
    RS = "\033[0m"  if _C else ""

def info(m):  print(f"{C.B}[*]{C.RS} {m}")
def ok(m):    print(f"{C.G}[+]{C.RS} {m}")
def warn(m):  print(f"{C.Y}[!]{C.RS} {m}")
def err(m):   print(f"{C.R}[-]{C.RS} {m}", file=sys.stderr)
def step(m):  print(f"{C.M}[>]{C.RS} {C.BL}{m}{C.RS}")
def die(m, code=1):
    err(m)
    sys.exit(code)


# ─── Config resolution ────────────────────────────────────────────────────────
def load_config() -> dict:
    cfg = {}
    if CONFIG_FILE.exists():
        p = configparser.ConfigParser()
        p.read(CONFIG_FILE)
        if "device" in p:
            s = p["device"]
            cfg["host"]     = s.get("host",     "")
            cfg["user"]     = s.get("user",     "")
            cfg["password"] = s.get("password", "")
    return cfg


def save_config(host: str, user: str, password: str):
    p = configparser.ConfigParser()
    p["device"] = {"host": host, "user": user, "password": password}
    with open(CONFIG_FILE, "w") as f:
        p.write(f)
    ok(f"Saved to {CONFIG_FILE}")


def resolve_device(args) -> tuple:
    file_cfg = load_config()
    host = (getattr(args, "host", None)
            or os.environ.get("H_HOST")
            or file_cfg.get("host")
            or _DEFAULT_HOST)
    user = (getattr(args, "user", None)
            or os.environ.get("H_USER")
            or file_cfg.get("user")
            or _DEFAULT_USER)
    pwd  = (getattr(args, "password", None)
            or os.environ.get("H_PASS")
            or file_cfg.get("password")
            or _DEFAULT_PASS)
    return host.strip(), user.strip(), pwd.strip()


# ─── Platform detection ───────────────────────────────────────────────────────
class Platform:
    system  = platform.system()
    machine = platform.machine()
    is_mac  = (system == "Darwin")
    is_linux= (system == "Linux")
    is_win  = (system == "Windows")
    _mgr    = None

    @classmethod
    def pkg_mgr(cls):
        if cls._mgr:
            return cls._mgr
        for m in ("apt-get", "apt", "dnf", "yum", "pacman", "zypper"):
            if shutil.which(m):
                cls._mgr = m
                return m
        return None


# ─── Toolchain ────────────────────────────────────────────────────────────────
# macOS LLVM/muslsf sysroot detection — paths used when clang is the compiler
_MUSLSF_ROOT_CANDIDATES = [
    "/opt/homebrew/opt/mips-linux-muslsf-cross",
    str(Path.home() / "opt/mips-linux-muslsf-cross"),
    "/usr/local/opt/mips-linux-muslsf-cross",
]
_LLD_BREW_BASE = "/opt/homebrew/Cellar/lld@20"


def _find_lld() -> str:
    """Return path to ld.lld from Homebrew lld@20."""
    base = Path(_LLD_BREW_BASE)
    if base.exists():
        for ver in sorted(base.iterdir(), reverse=True):
            lld = ver / "bin" / "ld.lld"
            if lld.exists():
                return str(lld)
    # fallback: check PATH
    return shutil.which("ld.lld") or ""


def _find_muslsf_root() -> str:
    for p in _MUSLSF_ROOT_CANDIDATES:
        if Path(p).exists():
            return p
    return ""


class Toolchain:
    def __init__(self):
        self.cc        = None
        self.strip     = None
        self.objdump   = None
        self.readelf   = None
        self.is_uclibc = False
        self.is_musl   = False
        self.is_llvm_muslsf = False  # macOS: clang + mips-linux-muslsf sysroot
        self._muslsf_root   = ""
        self._lld_path      = ""
        self._gcc_lib       = ""

    def find(self) -> bool:
        # 1. Check regular cross-compilers in PATH
        for name in COMPILER_CANDIDATES:
            if shutil.which(name):
                self.cc        = name
                self.strip     = next((n for n in STRIP_CANDIDATES   if shutil.which(n)), None)
                self.objdump   = next((n for n in OBJDUMP_CANDIDATES if shutil.which(n)), None)
                self.readelf   = next((n for n in READELF_CANDIDATES if shutil.which(n)), None)
                self.is_uclibc = "uclibc" in name
                self.is_musl   = "musl"   in name
                return True

        # 2. macOS LLVM/clang + mips-linux-muslsf-cross sysroot
        if Platform.is_mac:
            clang = shutil.which("/opt/homebrew/opt/llvm/bin/clang") or shutil.which("clang")
            root  = _find_muslsf_root()
            lld   = _find_lld()
            if clang and root and lld:
                sysroot  = f"{root}/mips-linux-muslsf"
                # find GCC lib dir for libgcc_eh / libgcc
                gcc_base = Path(root) / "lib" / "gcc" / "mips-linux-muslsf"
                gcc_lib  = ""
                if gcc_base.exists():
                    for ver in sorted(gcc_base.iterdir(), reverse=True):
                        if (ver / "libgcc.a").exists():
                            gcc_lib = str(ver)
                            break
                # Use Homebrew llvm-strip — the muslsf-strip binary is a Linux x86 ELF
                llvm_bin = Path(clang).parent
                self.cc      = clang
                self.strip   = str(llvm_bin / "llvm-strip") \
                               if (llvm_bin / "llvm-strip").exists() else None
                self.objdump = str(llvm_bin / "llvm-objdump") \
                               if (llvm_bin / "llvm-objdump").exists() \
                               else shutil.which("llvm-objdump")
                self.is_llvm_muslsf = True
                self.is_musl        = True
                self._muslsf_root   = root
                self._sysroot       = sysroot
                self._lld_path      = lld
                self._gcc_lib       = gcc_lib
                return True
        return False

    def build_cmd(self, flags: list, output: str, src: str) -> list:
        """Return the full compiler invocation as a list."""
        if self.is_llvm_muslsf:
            cmd = [
                self.cc,
                "-target", "mips-linux-muslsf",
                f"--sysroot={self._sysroot}",
                f"-fuse-ld={self._lld_path}",
                "-Wno-unused-command-line-argument",  # suppress -mtune clang warning
            ]
            if self._gcc_lib:
                cmd += [f"-L{self._gcc_lib}", f"-B{self._gcc_lib}"]
            cmd += flags + ["-o", output, src]
            return cmd
        return [self.cc] + flags + ["-o", output, src]

    def version(self) -> str:
        try:
            r = subprocess.run([self.cc, "--version"], capture_output=True, text=True)
            first = r.stdout.splitlines()[0] if r.returncode == 0 else "unknown"
            if self.is_llvm_muslsf:
                return f"{first} [LLVM/muslsf sysroot]"
            return first
        except Exception:
            return "unknown"

    def dynamic_warning(self):
        if self.is_musl or self.is_llvm_muslsf:
            warn("Toolchain is musl-based. Dynamic builds will NOT run on device (uClibc ABI mismatch).")
            warn("  → Use -s/--static (default) to build self-contained binaries.")
        elif not self.is_uclibc and self.cc and "gnu" in self.cc:
            warn("Toolchain is glibc-based. Dynamic builds will NOT run on device (glibc vs uClibc).")
            warn("  → Use -s/--static (default) to build self-contained binaries.")


# ─── Setup ────────────────────────────────────────────────────────────────────
def cmd_setup(args):
    info(f"Host OS  : {Platform.system} {Platform.machine}")
    info(f"Target   : {TARGET_TRIPLE}  (MIPS 34Kc · big-endian · uClibc 0.9.33.2 · Linux 2.6.36)")
    print()
    tc = Toolchain()
    if tc.find():
        ok(f"Compiler : {tc.cc}")
        ok(f"Version  : {tc.version()}")
        ok(f"Strip    : {tc.strip or 'not found'}")
        if tc.is_uclibc:
            ok("ABI type : uClibc (dynamic builds OK)")
        elif tc.is_musl:
            warn("ABI type : musl (static builds only — use -s flag)")
        else:
            warn("ABI type : unknown (recommend -s/--static for safety)")
        print()
        ok("Toolchain ready. Run 'build' to compile.")
        print()
        _print_toolchain_guide()
        return

    warn("Cross-compiler not found — installing…")
    _install_toolchain()
    tc2 = Toolchain()
    if tc2.find():
        ok(f"Installed: {tc2.cc}  ({tc2.version()})")
    else:
        die("Installation may have succeeded but compiler not in PATH.\n"
            "  Restart your terminal and try again.")


def _print_toolchain_guide():
    print(f"{C.Y}Toolchain guide for -H modem:{C.RS}")
    print("  mips-unknown-linux-musl  → brew (macOS), static only → always add -s")
    print("  mips-linux-gnu           → apt (Linux), static only  → always add -s")
    print("  mips-linux-uclibc        → Bootlin/Buildroot, dynamic OK")
    print()
    print("  Bootlin pre-built toolchain (Linux x86_64):")
    print("    https://toolchains.bootlin.com/releases_mips.html")
    print("    → mips · uclibc-ng → extract + add bin/ to PATH")


def _install_toolchain():
    if Platform.is_mac:
        if not shutil.which("brew"):
            die("Homebrew not found. Install from https://brew.sh first.")
        print(f"\n{C.Y}macOS — installing MIPS big-endian cross-toolchain (musl, static builds){C.RS}")
        print("  Using messense/macos-cross-toolchains:\n")
        _run_die(["brew", "tap", "messense/macos-cross-toolchains"])
        _run_die(["brew", "install", "mips-unknown-linux-musl"])
        print()
        warn("Installed musl toolchain. For H modem, ALWAYS use -s/--static:")
        warn("  python h_build.py build hello.c -s")
        print()
        print(f"{C.Y}For dynamic uClibc builds, use the Bootlin toolchain (Linux x86_64):{C.RS}")
        print("  https://toolchains.bootlin.com/releases_mips.html")
        print("  → mips · uclibc-ng · extract · add bin/ to PATH")

    elif Platform.is_linux:
        mgr = Platform.pkg_mgr()
        if mgr in ("apt-get", "apt"):
            _run_die(["sudo", mgr, "update", "-qq"])
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-mips-linux-gnu",
                      "binutils-mips-linux-gnu"])
            warn("Installed glibc-based mips toolchain. Use -s/--static for H modem.")
            warn("For dynamic uClibc builds: https://toolchains.bootlin.com/releases_mips.html")
        elif mgr in ("dnf", "yum"):
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-mips-linux-gnu", "binutils-mips-linux-gnu"])
            warn("Use -s/--static for H modem (glibc toolchain, uclibc device).")
        elif mgr == "pacman":
            warn("AUR package 'mips-linux-gnu-gcc' may be available.")
            warn("Alternatively: https://toolchains.bootlin.com/releases_mips.html")
            die("Install manually then re-run: python h_build.py setup")
        else:
            die("Unsupported package manager.\n"
                "  Download from https://toolchains.bootlin.com/releases_mips.html\n"
                "  (mips · uclibc-ng) or install gcc-mips-linux-gnu manually.")

    elif Platform.is_win:
        print(f"\n{C.Y}Windows — choose one:{C.RS}\n")
        print("  1. WSL2 (recommended):")
        print("       wsl --install -d Ubuntu")
        print("       wsl -- sudo apt-get install -y gcc-mips-linux-gnu binutils-mips-linux-gnu\n")
        print("  2. Bootlin MIPS toolchain (Linux x86_64, run via WSL2):")
        print("       https://toolchains.bootlin.com/releases_mips.html\n")
        die("Install one of the above, then re-run: python h_build.py setup")
    else:
        die(f"Unsupported OS: {Platform.system}")


def _run_die(cmd, **kw):
    step(" ".join(str(c) for c in cmd))
    if subprocess.run(cmd, **kw).returncode != 0:
        die(f"Command failed: {' '.join(str(c) for c in cmd)}")


# ─── Build ────────────────────────────────────────────────────────────────────
def build_binary(src: Path, output: Path, opts) -> Path:
    tc = Toolchain()
    if not tc.find():
        die("Cross-compiler not found. Run: python h_build.py setup")

    # Default to static unless -d/--dynamic explicitly given
    use_static = opts.static or (not getattr(opts, "dynamic", False))

    flags = [f"-march={MARCH}", "-mtune=34kc", "-msoft-float", f"-O{opts.optimize}"]
    if getattr(opts, "Wall",   True):  flags.append("-Wall")
    if getattr(opts, "Wextra", False): flags.append("-Wextra")
    if not opts.debug:
        flags += ["-fomit-frame-pointer", "-fno-strict-aliasing"]
    if opts.debug:
        flags += ["-g", "-DDEBUG"]
    if use_static:
        flags.append("-static")
    elif not opts.static:
        # explicit dynamic: warn about ABI
        tc.dynamic_warning()
    for d in (opts.define  or []): flags.append(f"-D{d}")
    for i in (opts.include or []): flags.append(f"-I{i}")
    for lp in (opts.libpath or []): flags.append(f"-L{lp}")
    for lb in (opts.lib    or []): flags.append(f"-l{lb}")
    if opts.extra_flags:
        flags += opts.extra_flags.split()

    step(f"Compiling  : {src.name}")
    info(f"Compiler   : {tc.version()}")
    info(f"Flags      : {' '.join(flags)}")

    cmd = tc.build_cmd(flags, str(output.resolve()), str(src.resolve()))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        die(f"Compilation failed (exit {r.returncode})")

    if not opts.debug and not getattr(opts, "no_strip", False) and tc.strip:
        step("Stripping…")
        strip_path = tc.strip if Path(tc.strip).exists() else shutil.which(tc.strip or "")
        if strip_path:
            subprocess.run([strip_path, str(output.resolve())], capture_output=True)

    size_kb = output.stat().st_size / 1024
    link    = "static" if use_static else "dynamic"
    ok(f"Output     : {output}  ({size_kb:.1f} KB · {link})")

    if not use_static and tc.objdump:
        _show_glibc_deps(output, tc)

    return output


def _show_glibc_deps(binary: Path, tc: Toolchain):
    try:
        r = subprocess.run([tc.objdump, "-p", str(binary)],
                           capture_output=True, text=True)
        vers = sorted({w for line in r.stdout.splitlines()
                         for w in line.split() if w.startswith(("GLIBC_", "UCLIBC_"))})
        if vers:
            info(f"libc need  : {', '.join(vers)}  (device has uClibc 0.9.33.2)")
    except Exception:
        pass


def cmd_build(args):
    src = Path(args.source)
    if not src.exists():
        die(f"Source not found: {src}")

    out    = Path(args.output or src.stem)
    binary = build_binary(src, out, args)

    if args.run or getattr(args, "upload", False):
        h, u, p = resolve_device(args)
        _upload(binary, binary.name, h, u, p)
        if args.run:
            _telnet_run(binary.name, getattr(args, "run_args", "") or "", h, u, p)


# ─── Telnet client ────────────────────────────────────────────────────────────
class Telnet:
    IAC  = 255; DONT = 254; DO = 253; WONT = 252; WILL = 251
    SB   = 250; SE   = 240

    def __init__(self, host: str, port: int = 23, timeout: int = 15):
        self._s   = socket.socket()
        self._s.settimeout(timeout)
        self._s.connect((host, port))
        self._s.settimeout(0.4)
        self._buf = b""

    # ── internal ──────────────────────────────────────────────────────────────
    def _recv(self):
        try:
            raw = self._s.recv(4096)
        except (socket.timeout, BlockingIOError):
            return
        if not raw:
            return
        out = bytearray()
        i = 0
        while i < len(raw):
            b = raw[i]
            if b == self.IAC and i + 1 < len(raw):
                cmd = raw[i + 1]
                if cmd in (self.DO, self.DONT, self.WILL, self.WONT) and i + 2 < len(raw):
                    opt = raw[i + 2]
                    self._s.sendall(bytes([
                        self.IAC,
                        self.WONT if cmd == self.DO else self.DONT,
                        opt
                    ]))
                    i += 3; continue
                elif cmd == self.SB:
                    i += 2
                    while i < len(raw) and raw[i] != self.SE:
                        i += 1
                    i += 1; continue
                else:
                    i += 2; continue
            out.append(b); i += 1
        self._buf += bytes(out)

    def _read_until(self, *pats, timeout=20):
        enc = [p.encode() if isinstance(p, str) else p for p in pats]
        dl  = time.monotonic() + timeout
        while time.monotonic() < dl:
            lo = self._buf.lower()
            for p in enc:
                lp = p.lower()
                if lp in lo:
                    idx  = lo.index(lp) + len(lp)
                    text = self._buf[:idx].decode("utf-8", errors="replace")
                    self._buf = self._buf[idx:]
                    return text
            self._recv()
        raise TimeoutError(
            f"Timeout ({timeout}s) waiting for {list(pats)!r}\n"
            f"  last buffer: {self._buf[-200:].decode('utf-8','replace')!r}"
        )

    def _send(self, line: str):
        self._s.sendall((line + "\r\n").encode())

    def _drain(self, secs=0.4):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            self._recv(); time.sleep(0.05)

    # ── public ────────────────────────────────────────────────────────────────
    def login(self, user: str, pwd: str):
        self._drain(0.6)
        self._read_until("login:", "Login:", "Username:", timeout=20)
        self._drain(0.15)
        self._send(user)
        self._read_until("Password:", "password:", timeout=10)
        self._drain(0.15)
        self._send(pwd)
        self._read_until("# ", "$ ", timeout=15)

    def prompt(self, timeout=10):
        return self._read_until("# ", "$ ", timeout=timeout)

    def run(self, cmd: str, timeout=30) -> str:
        """
        Send command over telnet, return stdout/stderr output.

        Sentinel trick (same as XGS): send 'echo S; CMD; echo E', consume
        the terminal echo of 'S', then capture CMD output until 'E'.
        """
        ts    = int(time.monotonic() * 1000) % 999999
        s_beg = f"__HB{ts}__"
        s_end = f"__HE{ts}__"
        self._send(f"echo '{s_beg}'; {cmd}; echo '{s_end}'")

        # Step 1: consume terminal echo up to first s_beg
        self._read_until(s_beg, timeout=timeout)
        # Step 2: consume real output of echo s_beg
        try:
            self._read_until(s_beg, timeout=4)
        except TimeoutError:
            pass
        # Step 3: capture CMD output
        text = self._read_until(s_end, timeout=timeout)
        if s_end in text:
            text = text[:text.index(s_end)]
        try:
            self.prompt(timeout=5)
        except TimeoutError:
            pass
        return text.strip()

    def close(self):
        try:  self._s.sendall(b"exit\r\n")
        except Exception: pass
        try:  self._s.close()
        except Exception: pass


def _connect(host: str, user: str, pwd: str) -> Telnet:
    info(f"Connecting : telnet {host}")
    t = Telnet(host, _DEFAULT_PORT_TELNET, timeout=15)
    t.login(user, pwd)
    ok("Logged in")
    return t


# ─── Upload ───────────────────────────────────────────────────────────────────
# FTP PROHIBITED: bftpd on H modem flashes device + reboots on PUT.
#
# Methods (in priority order):
#   1. echo-hex over telnet — like NS, no server needed, works through any NAT
#   2. TFTP from host server — faster, requires H_TFTP_IP (reachable host)

def _local_ip_toward(host: str) -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(3)
        s.connect((host, 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


# ── Method 1: echo-hex over telnet ────────────────────────────────────────────
def _upload_echo_hex(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """Upload binary using echo -ne \\xNN hex encoding over telnet.

    Identical in principle to ns_build.py's echo-hex method, but uses
    the Telnet class instead of pexpect SSH.

    Works through any NAT/firewall — no external server needed.
    BusyBox ash echo -ne is confirmed available on H modem.

    Chunk size: 512 bytes → 2048 chars of \\xNN per line.
    """
    data     = binary.read_bytes()
    total    = len(data)
    dest     = f"{DEVICE_TMP}/{rname}"
    CHUNK    = 512
    n_chunks = max(1, (total + CHUNK - 1) // CHUNK)

    if total > 500_000:
        warn(f"Binary is {total/1024:.0f} KB — echo-hex will be slow "
             f"({n_chunks} chunks, ~{n_chunks*2}s). "
             "Set H_TFTP_IP for faster TFTP upload.")

    info(f"Echo-hex   : {total} bytes → {n_chunks} chunk(s) of {CHUNK} B")

    try:
        t = _connect(host, user, pwd)

        # Ensure destination directory exists
        t.run(f"mkdir -p {DEVICE_TMP} 2>/dev/null; rm -f {dest}", timeout=10)

        for idx, offset in enumerate(range(0, total, CHUNK)):
            chunk   = data[offset: offset + CHUNK]
            hex_str = "".join(f"\\x{b:02x}" for b in chunk)
            redir   = ">" if idx == 0 else ">>"
            t.run(f"echo -ne '{hex_str}' {redir} {dest}", timeout=20)
            if (idx + 1) % 10 == 0 or (idx + 1) == n_chunks:
                info(f"  {idx+1}/{n_chunks} chunks sent")

        out         = t.run(f"ls -la {dest} 2>&1", timeout=10)
        remote_size = _parse_ls_size(out, rname)
        t.close()

        if remote_size == total:
            return True
        if remote_size:
            warn(f"Size mismatch: local={total} remote={remote_size}")
        else:
            warn(f"Upload verify failed. ls output: {out!r}")
        return False

    except Exception as e:
        warn(f"Echo-hex upload failed: {e}")
        return False


# ── Method 2: TFTP server → device tftp -g ────────────────────────────────────
def _upload_tftp(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """Start TFTP server on host → device downloads via tftp -g.

    Device has /usr/bin/tftp (BusyBox tftp client).
    Host IP must be reachable from device; set H_TFTP_IP for WAN.
    Requires: pip3 install tftpy
    """
    try:
        import tftpy
    except ImportError:
        warn("tftpy not installed. Install with: pip3 install tftpy")
        return False

    host_ip = os.environ.get("H_TFTP_IP") or _local_ip_toward(host)
    if not host_ip:
        warn("Cannot determine host IP for TFTP (set H_TFTP_IP env var)")
        return False

    dest     = f"{DEVICE_TMP}/{rname}"
    serve_dir = str(binary.parent.resolve())
    info(f"TFTP serve : {host_ip}:{TFTP_PORT}/{binary.name}")

    server = tftpy.TftpServer(serve_dir)
    srv_thread = threading.Thread(
        target=server.listen,
        args=("0.0.0.0", TFTP_PORT),
        daemon=True
    )
    srv_thread.start()
    time.sleep(0.5)

    try:
        t = _connect(host, user, pwd)
        t.run(f"mkdir -p {DEVICE_TMP} 2>/dev/null; rm -f {dest}", timeout=10)
        cmd = (
            f"tftp -g -r {binary.name} -l {dest} {host_ip} {TFTP_PORT} 2>&1 && "
            f"ls -la {dest} 2>&1"
        )
        out = t.run(cmd, timeout=60)
        t.close()

        remote_size = _parse_ls_size(out, rname)
        local_size  = binary.stat().st_size
        if remote_size and abs(remote_size - local_size) < 10:
            return True
        if remote_size:
            warn(f"Size mismatch: local={local_size} remote={remote_size}")
        else:
            warn(f"TFTP verify failed. Device output:\n  {out}")
        return False
    except Exception as e:
        warn(f"TFTP upload failed: {e}")
        return False
    finally:
        try:
            server.stop()
        except Exception:
            pass


# ── Helpers ───────────────────────────────────────────────────────────────────
def _parse_ls_size(ls_output: str, filename: str) -> int:
    for line in ls_output.splitlines():
        if filename in line:
            parts = line.split()
            if len(parts) >= 5:
                try:
                    return int(parts[4])
                except ValueError:
                    pass
    return 0


def _upload(binary: Path, rname: str, host: str, user: str, pwd: str):
    step(f"Uploading  : {binary.name}  ({binary.stat().st_size/1024:.1f} KB)")
    step(f"Destination: {host}:{DEVICE_TMP}/{rname}")

    for label, fn in [
        ("echo-hex over telnet", _upload_echo_hex),
        ("TFTP server → device tftp -g", _upload_tftp),
    ]:
        step(f"Trying: {label}")
        try:
            if fn(binary, rname, host, user, pwd):
                ok(f"Upload OK → {DEVICE_TMP}/{rname}")
                try:
                    t = _connect(host, user, pwd)
                    t.run(f"chmod +x {DEVICE_TMP}/{rname}", timeout=5)
                    t.close()
                except Exception:
                    pass
                return
        except Exception as e:
            warn(f"  {label}: {e}")

    die(
        "All upload methods failed.\n"
        "  • echo-hex : check telnet connectivity\n"
        "  • TFTP     : device is on WAN — set H_TFTP_IP to a public IP\n"
        "               reachable from the device:\n"
        "               H_TFTP_IP=<ip> python h_build.py deploy ...\n"
        "               Also: pip3 install tftpy"
    )


# ─── Download (host fetches URL, relays to device) ────────────────────────────
def cmd_download(args):
    """Fetch URL on host then relay to H modem via echo-hex/TFTP.

    H modem has NO wget or curl. Instead: host downloads the file, then
    uploads it to the device using the same echo-hex/TFTP upload pipeline.
    """
    import urllib.request
    import tempfile

    url       = args.url
    dest_name = (args.dest
                 or url.rstrip("/").split("/")[-1].split("?")[0]
                 or "downloaded")

    step(f"Host fetch     : {url}")
    info(f"H modem has no wget/curl — downloading on host then relaying to device")

    tmp_path = Path(tempfile.mktemp(suffix=f"_{dest_name}"))
    try:
        def _reporthook(count, block, total):
            if total > 0 and count % 20 == 0:
                done = min(count * block, total)
                pct  = done * 100 // total
                print(f"\r  fetching: {done//1024} KB / {total//1024} KB ({pct}%)  ",
                      end="", flush=True)

        urllib.request.urlretrieve(url, tmp_path, reporthook=_reporthook)
        print()
        ok(f"Fetched        : {tmp_path.stat().st_size/1024:.1f} KB")

        h, u, p = resolve_device(args)
        _upload(tmp_path, dest_name, h, u, p)
    except Exception as e:
        die(f"Download failed: {e}")
    finally:
        tmp_path.unlink(missing_ok=True)


def cmd_upload(args):
    binary = Path(args.binary)
    if not binary.exists():
        die(f"Binary not found: {binary}")
    h, u, p = resolve_device(args)
    rname = getattr(args, "remote_name", None) or binary.name
    _upload(binary, rname, h, u, p)


# ─── Run on device ────────────────────────────────────────────────────────────
def _telnet_run(rname: str, run_args: str, host: str, user: str, pwd: str):
    path = f"{DEVICE_TMP}/{rname}"
    step(f"Running    : {path} {run_args}".strip())
    try:
        t = _connect(host, user, pwd)
        t.run(f"chmod +x {path}", timeout=5)
        out = t.run(f"{path} {run_args}".strip(), timeout=30)
        t.close()
        print(f"\n{C.G}{'─'*52}{C.RS}")
        print(out)
        print(f"{C.G}{'─'*52}{C.RS}\n")
        ok("Execution complete")
    except TimeoutError as e:
        die(f"Telnet timeout: {e}")
    except (ConnectionRefusedError, OSError) as e:
        die(f"Connection error: {e}")


def cmd_run(args):
    h, u, p = resolve_device(args)
    _telnet_run(
        Path(args.binary).name,
        getattr(args, "run_args", "") or "",
        h, u, p
    )


# ─── Deploy ───────────────────────────────────────────────────────────────────
def cmd_deploy(args):
    src = Path(args.source)
    if not src.exists():
        die(f"Source not found: {src}")
    out    = Path(args.output or src.stem)
    binary = build_binary(src, out, args)
    h, u, p = resolve_device(args)
    _upload(binary, binary.name, h, u, p)
    _telnet_run(binary.name, getattr(args, "run_args", "") or "", h, u, p)


# ─── open-ftp (iptables only — DO NOT USE bftpd PUT) ─────────────────────────
def cmd_open_ftp(args):
    """Unblock FTP port 21 in iptables so external FTP GET works.

    WARNING: This does NOT enable FTP upload to the device.
    Uploading via bftpd (PUT/STOR) will trigger flash write + reboot.
    Use this only if you need to run an FTP server elsewhere and have
    the device download from it (RETR/GET direction only).
    """
    h, u, p = resolve_device(args)
    step("Unblocking FTP port 21 in iptables (download only — no upload!)…")
    try:
        t = _connect(h, u, p)
        for rule in [
            "iptables -I INPUT 1 -p tcp --dport 21 -j ACCEPT",
            "iptables -I INPUT 1 -p tcp --dport 20 -j ACCEPT",
        ]:
            t.run(rule, timeout=5)
        check = t.run("iptables -L INPUT -n 2>/dev/null | grep dpt:21", timeout=5)
        t.close()
        ok("FTP port 21 is now open (input direction)")
        if check:
            print(f"  {check}")
        warn("REMINDER: Never PUT files via bftpd — it writes to flash and reboots the device.")
    except (TimeoutError, ConnectionRefusedError, OSError) as e:
        die(f"Connection error: {e}")


# ─── Info ─────────────────────────────────────────────────────────────────────
def cmd_info(args):
    h, u, p = resolve_device(args)
    step(f"Device info: {h}")
    try:
        t = _connect(h, u, p)
        sections = {
            "System" : "uname -a",
            "CPU"    : "cat /proc/cpuinfo | grep -E 'system type|cpu model|BogoMIPS|ASEs' | head -8",
            "Memory" : "free",
            "Storage": "cat /proc/mtd 2>/dev/null | head -8",
            "Network": "ifconfig 2>/dev/null | grep -E 'inet addr|HWaddr|Link encap' | head -12",
            "Uptime" : "uptime",
            "User"   : "id 2>/dev/null || whoami 2>/dev/null || echo root",
            "Tmp"    : "ls -la /tmp/ 2>/dev/null | head -8; echo ---; ls -la /tmp/var/tmp/ 2>/dev/null | head -4",
        }
        print()
        for label, cmd in sections.items():
            try:
                out = t.run(cmd, timeout=8)
                if out:
                    print(f"{C.B}{label}{C.RS}")
                    for line in out.splitlines():
                        print(f"  {line}")
                    print()
            except TimeoutError:
                warn(f"Timeout: {label}")
        t.close()
    except (TimeoutError, ConnectionRefusedError, OSError) as e:
        die(f"Connection error: {e}")


# ─── Shell ────────────────────────────────────────────────────────────────────
def cmd_shell(args):
    h, u, p = resolve_device(args)
    step(f"Shell on {h}  (Ctrl-C or 'exit' to quit)")
    try:
        t = _connect(h, u, p)
        print(f"{C.Y}Type commands below. 'exit' or Ctrl-C to quit.{C.RS}\n")
        while True:
            try:
                line = input(f"{C.G}h#{C.RS} ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if line in ("exit", "quit", "q"):
                break
            if not line:
                continue
            try:
                print(t.run(line, timeout=30))
            except TimeoutError:
                warn("Command timed out")
        t.close()
    except (ConnectionRefusedError, OSError) as e:
        die(f"Connection error: {e}")


# ─── Config ───────────────────────────────────────────────────────────────────
def cmd_config(args):
    if getattr(args, "save", False):
        h, u, p = resolve_device(args)
        save_config(h, u, p)
        info(f"  host     = {h}")
        info(f"  user     = {u}")
        info(f"  password = {'*' * len(p)}")
    else:
        cfg = load_config()
        h, u, p = resolve_device(args)
        print()
        print(f"{C.BL}Current device config{C.RS} (source: CLI > env > .hm > default)")
        print(f"  host     : {C.G}{h}{C.RS}")
        print(f"  user     : {u}")
        print(f"  password : {'*' * len(p)}")
        print()
        if cfg:
            print(f"  .hm file : {CONFIG_FILE.resolve()}")
        else:
            print(f"  .hm file : (not found — using defaults)")
        print()
        print(f"  env vars : H_HOST / H_USER / H_PASS")
        print(f"  TFTP env : H_TFTP_IP   (public/reachable IP for TFTP fallback)")
        print(f"  save cmd : python h_build.py config --save [-H HOST] [-U USER] [-P PASS]")


# ─── CLI ──────────────────────────────────────────────────────────────────────
def _device_args(p):
    g = p.add_argument_group("device (overrides env/config/default)")
    g.add_argument("-H", "--host",     default=None, metavar="HOST",
                   help="device IP / hostname  (env: H_HOST)")
    g.add_argument("-U", "--user",     default=None, metavar="USER",
                   help="login user            (env: H_USER)")
    g.add_argument("-P", "--password", default=None, metavar="PASS",
                   help="login password        (env: H_PASS)")


def _build_args(p, *, include_deploy=False):
    p.add_argument("source", help="C/C++ source file (.c / .cpp)")
    p.add_argument("-o", "--output", default=None, metavar="NAME",
                   help="output binary name (default: source stem)")

    g = p.add_argument_group("link mode")
    me = g.add_mutually_exclusive_group()
    me.add_argument("-s", "--static",  action="store_true",
                    help="static — self-contained (DEFAULT for H modem)")
    me.add_argument("-d", "--dynamic", action="store_true",
                    help="dynamic — needs matching uClibc 0.9.33.2 ABI on device")

    g2 = p.add_argument_group("optimization / debug")
    g2.add_argument("-O", "--optimize", default="2",
                    choices=["0","1","2","3","s","g"], metavar="LEVEL",
                    help="optimization level (default: 2)")
    g2.add_argument("-g", "--debug",    action="store_true",
                    help="debug symbols (-g -DDEBUG), disables strip")
    g2.add_argument("--no-strip",       action="store_true",
                    help="keep symbols on release builds")

    g3 = p.add_argument_group("warnings")
    g3.add_argument("--Wall",    dest="Wall",   action="store_true", default=True)
    g3.add_argument("--no-Wall", dest="Wall",   action="store_false")
    g3.add_argument("--Wextra",  dest="Wextra", action="store_true",
                    help="add -Wextra")

    g4 = p.add_argument_group("preprocessor / libraries")
    g4.add_argument("-D", "--define",  action="append", metavar="NAME[=V]",
                    help="preprocessor define (repeatable)")
    g4.add_argument("-I", "--include", action="append", metavar="DIR",
                    help="include directory (repeatable)")
    g4.add_argument("-L", "--libpath", action="append", metavar="DIR",
                    help="library search path (repeatable)")
    g4.add_argument("-l", "--lib",     action="append", metavar="NAME",
                    help="link library, e.g. -l m  (repeatable)")
    g4.add_argument("-X", "--extra-flags", default=None, metavar="'FLAGS'",
                    help="extra raw compiler flags (quoted)")

    if include_deploy:
        g5 = p.add_argument_group("deploy")
        g5.add_argument("-u", "--upload",    action="store_true",
                        help="upload to device after build")
        g5.add_argument("-r", "--run",       action="store_true",
                        help="upload and run (implies --upload)")
        g5.add_argument("--run-args",        default=None, metavar="ARGS",
                        help="arguments passed to binary on device")
        g5.add_argument("--remote-name",     default=None, metavar="NAME",
                        help="filename on device (default: same as output)")
        _device_args(p)
    else:
        g5 = p.add_argument_group("deploy")
        g5.add_argument("--run-args",    default=None, metavar="ARGS")
        g5.add_argument("--remote-name", default=None, metavar="NAME")
        _device_args(p)


def main():
    parser = argparse.ArgumentParser(
        prog="h_build",
        description=(
            f"{C.BL}H Cross-Compile Tool{C.RS}  —  "
            "VNPT HG1040-H · MIPS 34Kc big-endian · uClibc 0.9.33.2 · Linux 2.6.36"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python h_build.py setup
  python h_build.py config --save -H YOUR_MODEM_IP -U admin -P YOUR_PASSWORD
  python h_build.py build   hello.c               # static (default)
  python h_build.py build   hello.c -O2           # static, optimized
  python h_build.py build   hello.c -g -O0        # debug symbols
  python h_build.py build   hello.c -d            # dynamic (uclibc toolchain needed)
  python h_build.py build   hello.c -l m          # link libm
  python h_build.py build   hello.c --run         # build + upload + run
  python h_build.py deploy  hello.c               # same as build --run
  python h_build.py download https://example.com/tool   # fetch URL → relay to device
  python h_build.py upload  ./hello
  python h_build.py run     hello --run-args "-v"
  python h_build.py info
  python h_build.py shell

device config (checked in order):
  1. CLI flags: -H / --host,  -U / --user,  -P / --password
  2. Env vars:  H_HOST,       H_USER,       H_PASS
  3. File:      .hm  (in current directory)
  4. Default:   YOUR_MODEM_IP / admin / YOUR_PASSWORD

IMPORTANT:
  H modem uses uClibc 0.9.33.2 (NOT glibc). Default build is STATIC (-static).
  Dynamic builds require a mips-linux-uclibc toolchain (not glibc/musl).
  FTP upload is PROHIBITED — bftpd writes to flash and reboots on PUT.
  Upload: echo-hex over telnet (primary), TFTP (fallback, set H_TFTP_IP).
  No wget/curl on device — HTTP download is NOT available.
        """,
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.required = True

    s = sub.add_parser("setup", help="check/install cross-compiler")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("config", help="show or save device connection config")
    s.add_argument("--save", action="store_true", help="write config to .hm file")
    _device_args(s)
    s.set_defaults(func=cmd_config)

    s = sub.add_parser("build",
                       help="compile .c for the H device",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=True)
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("deploy",
                       help="build + upload + run (one shot)",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=False)
    s.set_defaults(func=cmd_deploy)

    s = sub.add_parser("download",
                       help="fetch URL on host then relay to device (H has no wget/curl)")
    s.add_argument("url",  help="URL to download")
    s.add_argument("--dest", default=None, metavar="NAME",
                   help="destination filename on device (default: URL basename)")
    _device_args(s)
    s.set_defaults(func=cmd_download)

    s = sub.add_parser("upload", help="upload existing binary to device")
    s.add_argument("binary", help="local binary file")
    s.add_argument("--remote-name", default=None, metavar="NAME",
                   help="filename on device (default: same as local)")
    _device_args(s)
    s.set_defaults(func=cmd_upload)

    s = sub.add_parser("run", help="run binary on device via telnet")
    s.add_argument("binary", help="binary name as uploaded to device")
    s.add_argument("--run-args", default=None, metavar="ARGS",
                   help="arguments to pass to the binary")
    _device_args(s)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("open-ftp",
                       help="unblock FTP port 21 in iptables (download direction only!)")
    _device_args(s)
    s.set_defaults(func=cmd_open_ftp)

    s = sub.add_parser("info", help="print device sys info via telnet")
    _device_args(s)
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("shell", help="interactive telnet shell session")
    _device_args(s)
    s.set_defaults(func=cmd_shell)

    args = parser.parse_args()
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)


if __name__ == "__main__":
    main()
