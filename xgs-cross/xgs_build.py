#!/usr/bin/env python3
"""
xgs_build.py — Cross-compile & deploy tool for VNPT XSW240-N (050-XGS)
Target: aarch64-linux-gnu · glibc 2.32 · Linux 5.4.55 · BusyBox 1.00

Usage
-----
  python xgs_build.py setup                     # install cross-compiler
  python xgs_build.py build hello.c             # dynamic, stripped (default)
  python xgs_build.py build hello.c -s          # static
  python xgs_build.py build hello.c -g -O0      # debug
  python xgs_build.py build hello.c -l m -D PI=3.14
  python xgs_build.py build hello.c --run       # build + upload + run
  python xgs_build.py deploy hello.c            # build + upload + run (alias)
  python xgs_build.py upload ./hello            # upload existing binary
  python xgs_build.py run hello                 # run binary on device
  python xgs_build.py open-ftp                  # unblock FTP (iptables, if needed)
  python xgs_build.py info                      # uname/cpu/mem via telnet
  python xgs_build.py shell                     # interactive telnet shell
  python xgs_build.py config                    # show / save device config

Device options (override config file / env vars / defaults):
  -H / --host HOST      device hostname or IP
  -U / --user USER      login username
  -P / --password PASS  login password

Config priority: CLI flag > env (XGS_HOST / XGS_USER / XGS_PASS) > .xgs file > built-in default
"""

import argparse
import configparser
import http.server
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

# ─── Built-in defaults (lowest priority) ──────────────────────────────────────
_DEFAULT_HOST = "YOUR_MODEM_IP"
_DEFAULT_USER = "admin"
_DEFAULT_PASS = "YOUR_PASSWORD"
_DEFAULT_PORT_TELNET = 23
_DEFAULT_PORT_FTP    = 21       # only for open-ftp iptables command

# File in CWD for persistent per-project config
CONFIG_FILE = Path(".xgs")

# ─── Target / toolchain ───────────────────────────────────────────────────────
TARGET_TRIPLE = "aarch64-linux-gnu"
# armv8-a+crc enables hardware CRC32 intrinsics (crc32 in /proc/cpuinfo features).
# -mcpu=cortex-a53 activates A53 pipeline scheduling for dual-issue in-order core.
MARCH         = "armv8-a+crc"
MTUNE         = "cortex-a53"
COMPILER_CANDIDATES = [
    "aarch64-linux-gnu-gcc",
    "aarch64-unknown-linux-gnu-gcc",
    "aarch64-none-linux-gnu-gcc",
]
STRIP_CANDIDATES = [
    "aarch64-linux-gnu-strip",
    "aarch64-unknown-linux-gnu-strip",
    "aarch64-none-linux-gnu-strip",
]
OBJDUMP_CANDIDATES = [
    "aarch64-linux-gnu-objdump",
    "aarch64-unknown-linux-gnu-objdump",
]

# Device writable tmpfs — FTP chroot maps here too
DEVICE_TMP  = "/tmp/var/tmp"
HTTP_PORT   = 19191
NC_PORT     = 19192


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
    """Return device config from .xgs file (if it exists)."""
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


def resolve_device(args) -> tuple[str, str, str]:
    """
    Resolve host/user/password with priority:
      CLI arg > env var > .xgs file > built-in default
    """
    file_cfg = load_config()
    host = (getattr(args, "host", None)
            or os.environ.get("XGS_HOST")
            or file_cfg.get("host")
            or _DEFAULT_HOST)
    user = (getattr(args, "user", None)
            or os.environ.get("XGS_USER")
            or file_cfg.get("user")
            or _DEFAULT_USER)
    pwd  = (getattr(args, "password", None)
            or os.environ.get("XGS_PASS")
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

    @classmethod
    def has_wsl_toolchain(cls):
        if not cls.is_win:
            return False
        try:
            r = subprocess.run(
                ["wsl", "which", "aarch64-linux-gnu-gcc"],
                capture_output=True, text=True, timeout=8
            )
            return r.returncode == 0
        except Exception:
            return False


# ─── Toolchain ────────────────────────────────────────────────────────────────
class Toolchain:
    def __init__(self):
        self.cc      = None
        self.strip   = None
        self.objdump = None
        self.wsl     = False

    def find(self) -> bool:
        for name in COMPILER_CANDIDATES:
            if shutil.which(name):
                self.cc      = name
                self.strip   = next((n for n in STRIP_CANDIDATES   if shutil.which(n)), None)
                self.objdump = next((n for n in OBJDUMP_CANDIDATES if shutil.which(n)), None)
                return True
        if Platform.is_win and Platform.has_wsl_toolchain():
            self.cc      = "aarch64-linux-gnu-gcc"
            self.strip   = "aarch64-linux-gnu-strip"
            self.objdump = "aarch64-linux-gnu-objdump"
            self.wsl     = True
            return True
        return False

    def run(self, *args) -> list:
        cmd = list(args)
        return (["wsl"] + cmd) if self.wsl else cmd

    def version(self) -> str:
        try:
            r = subprocess.run(self.run(self.cc, "--version"),
                               capture_output=True, text=True)
            return r.stdout.splitlines()[0] if r.returncode == 0 else "unknown"
        except Exception:
            return "unknown"

    def wsl_path(self, p: str) -> str:
        """Convert Windows path to WSL /mnt/... path."""
        try:
            r = subprocess.run(["wsl", "wslpath", p],
                               capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                return r.stdout.strip()
        except Exception:
            pass
        drive = Path(p).drive.rstrip(":").lower()
        rest  = str(Path(p))[len(Path(p).drive):].replace("\\", "/")
        return f"/mnt/{drive}{rest}"


# ─── Setup ────────────────────────────────────────────────────────────────────
def cmd_setup(args):
    info(f"Host OS : {Platform.system} {Platform.machine}")
    info(f"Target  : {TARGET_TRIPLE}  (aarch64 · glibc 2.32 · Linux 5.4.55)")
    print()
    tc = Toolchain()
    if tc.find():
        ok(f"Compiler : {tc.cc}")
        ok(f"Version  : {tc.version()}")
        ok(f"Strip    : {tc.strip or 'not found'}")
        if tc.wsl:
            ok("Mode     : WSL")
        print()
        ok("Toolchain ready. Run 'build' to compile.")
        return

    warn("Cross-compiler not found — installing…")
    _install_toolchain()
    tc2 = Toolchain()
    if tc2.find():
        ok(f"Installed: {tc2.cc}  ({tc2.version()})")
    else:
        die("Installation may have succeeded but compiler not in PATH.\n"
            "  Restart your terminal and try again.")


def _install_toolchain():
    if Platform.is_mac:
        if not shutil.which("brew"):
            die("Homebrew not found. Install from https://brew.sh first.")
        _run_die(["brew", "install", "aarch64-unknown-linux-gnu"])

    elif Platform.is_linux:
        mgr = Platform.pkg_mgr()
        if mgr in ("apt-get", "apt"):
            _run_die(["sudo", mgr, "update", "-qq"])
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-aarch64-linux-gnu",
                      "binutils-aarch64-linux-gnu",
                      "libc6-dev-arm64-cross"])
        elif mgr in ("dnf", "yum"):
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-aarch64-linux-gnu", "binutils-aarch64-linux-gnu"])
        elif mgr == "pacman":
            _run_die(["sudo", "pacman", "-Sy", "--noconfirm",
                      "aarch64-linux-gnu-gcc"])
        elif mgr == "zypper":
            _run_die(["sudo", "zypper", "install", "-y",
                      "cross-aarch64-linux-gnu-gcc"])
        else:
            die("Unsupported Linux package manager.\n"
                "  Install 'gcc-aarch64-linux-gnu' manually.")

    elif Platform.is_win:
        print(f"\n{C.Y}Windows — choose one:{C.RS}\n")
        print("  1. WSL2 (recommended):")
        print("       wsl --install -d Ubuntu")
        print("       wsl -- sudo apt-get install -y gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu\n")
        print("  2. MSYS2 (pacman):")
        print("       pacman -S mingw-w64-x86_64-aarch64-unknown-linux-gnu-gcc\n")
        print("  3. Arm GNU Toolchain:")
        print("       https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads")
        print("       Download 'aarch64-none-linux-gnu' for Windows x86_64\n")
        die("Install one of the above, then re-run: python xgs_build.py setup")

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
        die("Cross-compiler not found. Run: python xgs_build.py setup")

    flags = [f"-march={MARCH}", f"-mcpu={MTUNE}", f"-O{opts.optimize}"]
    if getattr(opts, "Wall",   True):  flags.append("-Wall")
    if getattr(opts, "Wextra", False): flags.append("-Wextra")
    if not opts.debug:
        flags += ["-fomit-frame-pointer", "-fno-strict-aliasing"]
    if opts.debug:
        flags += ["-g", "-DDEBUG"]
    if opts.static:
        flags.append("-static")
    for d in (opts.define  or []): flags.append(f"-D{d}")
    for i in (opts.include or []): flags.append(f"-I{i}")
    for lp in (opts.libpath or []): flags.append(f"-L{lp}")
    for lb in (opts.lib    or []): flags.append(f"-l{lb}")
    if opts.extra_flags:
        flags += opts.extra_flags.split()

    src_arg = tc.wsl_path(str(src.resolve()))   if tc.wsl else str(src.resolve())
    out_arg = tc.wsl_path(str(output.resolve())) if tc.wsl else str(output.resolve())

    step(f"Compiling  : {src.name}")
    info(f"Compiler   : {tc.cc}" + (" [WSL]" if tc.wsl else ""))
    info(f"Flags      : {' '.join(flags)}")

    r = subprocess.run(tc.run(tc.cc, *flags, "-o", out_arg, src_arg))
    if r.returncode != 0:
        die(f"Compilation failed (exit {r.returncode})")

    if not opts.debug and not getattr(opts, "no_strip", False) and tc.strip:
        step("Stripping…")
        subprocess.run(tc.run(tc.strip, out_arg), capture_output=True)

    size_kb = output.stat().st_size / 1024
    link    = "static" if opts.static else "dynamic"
    ok(f"Output     : {output}  ({size_kb:.1f} KB · {link})")

    if not opts.static and tc.objdump:
        _show_glibc_deps(output, tc)

    return output


def _show_glibc_deps(binary: Path, tc: Toolchain):
    try:
        r = subprocess.run(tc.run(tc.objdump, "-p", str(binary)),
                           capture_output=True, text=True)
        vers = sorted({w for line in r.stdout.splitlines()
                         for w in line.split() if w.startswith("GLIBC_")})
        if vers:
            info(f"glibc need : {', '.join(vers)}  (device has 2.32 ✓)")
    except Exception:
        pass


def cmd_build(args):
    src = Path(args.source)
    if not src.exists():
        die(f"Source not found: {src}")

    out    = Path(args.output or src.stem)
    binary = build_binary(src, out, args)

    if args.run or args.upload:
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
        self._s.settimeout(0.4)      # short recv timeout after connect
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
        enc    = [p.encode() if isinstance(p, str) else p for p in pats]
        dl     = time.monotonic() + timeout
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
        Send command and return stdout/stderr.

        The telnet daemon echoes every typed character back, so the buffer looks like:
          echo 'S'; CMD; echo 'E'\\r\\n   ← terminal echo (contains both S and E)
          S\\r\\n                          ← real output of echo 'S'
          [CMD output]\\r\\n
          E\\r\\n                          ← real output of echo 'E'
          #

        Strategy:
          1. _read_until(S) → eats the echo up to the first S (inside the echo line)
          2. _read_until(S, 4s) → eats the rest of the echo + real S output
             (if echo is disabled on the device, this times out harmlessly)
          3. _read_until(E, timeout) → captures real CMD output
        """
        ts    = int(time.monotonic() * 1000) % 999999
        s_beg = f"__XB{ts}__"
        s_end = f"__XE{ts}__"
        self._send(f"echo '{s_beg}'; {cmd}; echo '{s_end}'")

        # Step 1: consume terminal echo up to first s_beg
        self._read_until(s_beg, timeout=timeout)

        # Step 2: consume rest of echo + real s_beg output
        # Use short timeout: if echo is off, we already consumed the real s_beg above
        try:
            self._read_until(s_beg, timeout=4)
        except TimeoutError:
            pass   # echo disabled — real s_beg was already consumed in step 1

        # Step 3: capture actual command output until real s_end
        text = self._read_until(s_end, timeout=timeout)
        if s_end in text:
            text = text[:text.index(s_end)]
        try:
            self.prompt(timeout=5)
        except TimeoutError:
            pass
        return text.strip()

    def close(self):
        try: self._s.sendall(b"exit\r\n")
        except Exception: pass
        try: self._s.close()
        except Exception: pass


def _connect(host: str, user: str, pwd: str) -> Telnet:
    info(f"Connecting : telnet {host}")
    t = Telnet(host, _DEFAULT_PORT_TELNET, timeout=15)
    t.login(user, pwd)
    ok("Logged in")
    return t


# ─── Upload ───────────────────────────────────────────────────────────────────
# Strategy: avoid bftpd (triggers flash write + reboot).
# Use HTTP server on host + wget/curl on device.
# Fallback: nc push (device listens) → base64-over-telnet.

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


def _make_http_handler(directory: Path):
    """HTTP handler that serves files from `directory` silently."""
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(directory), **kw)
        def log_message(self, *_): pass
        def log_error(self, *_):   pass
    return H


def _start_http(directory: Path, host_ip: str, port: int):
    """Start HTTP server in daemon thread; return server object."""
    srv = http.server.HTTPServer((host_ip, port), _make_http_handler(directory))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def _upload_http(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """
    Host starts HTTP server → device wget/curl downloads the file.
    Works when device and host are on same LAN (device is the gateway).
    """
    host_ip = _local_ip_toward(host)
    if not host_ip:
        warn("Cannot determine local IP toward device")
        return False

    srv = _start_http(binary.parent.resolve(), host_ip, HTTP_PORT)
    time.sleep(0.3)   # let the server socket bind

    url  = f"http://{host_ip}:{HTTP_PORT}/{binary.name}"
    dest = f"{DEVICE_TMP}/{rname}"
    info(f"HTTP serve : {url}")

    try:
        t = _connect(host, user, pwd)
        # Allow device's outbound HTTP (usually open, but just in case)
        t.run(f"iptables -I OUTPUT 1 -p tcp --dport {HTTP_PORT} -j ACCEPT 2>/dev/null; true", timeout=5)

        # Try wget (BusyBox) first, then curl
        cmd = (
            f"rm -f {dest}; "
            f"wget -q --timeout=20 -O {dest} '{url}' 2>&1 || "
            f"curl -s --connect-timeout 20 -o {dest} '{url}' 2>&1; "
            f"ls -la {dest} 2>&1"
        )
        out = t.run(cmd, timeout=45)
        t.close()

        # Verify size matches
        remote_size = _parse_ls_size(out, rname)
        local_size  = binary.stat().st_size
        if remote_size and abs(remote_size - local_size) < 10:
            return True
        if remote_size:
            warn(f"Size mismatch: local={local_size} remote={remote_size}")
        else:
            warn(f"Could not verify upload. ls output:\n  {out}")
        return False
    except Exception as e:
        warn(f"HTTP upload failed: {e}")
        return False
    finally:
        srv.shutdown()


def _upload_b64(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """
    base64-over-telnet using busybox2 base64 on the device.
    No extra ports needed — works through any NAT.
    66 KB binary → ~88 KB base64 → ~44 chunks of 2 KB → ~25 s.
    """
    import base64 as _b64
    data    = binary.read_bytes()
    b64str  = _b64.b64encode(data).decode("ascii")
    dest    = f"{DEVICE_TMP}/{rname}"
    b64dest = f"{dest}.b64"

    CHUNK = 1800   # chars per echo — safe for BusyBox echo arg limit
    chunks = [b64str[i:i+CHUNK] for i in range(0, len(b64str), CHUNK)]
    total  = len(chunks)

    warn(f"base64-over-telnet: {total} chunks (~{total//2 + 1}s)…")
    try:
        t = _connect(host, user, pwd)
        t.run(f"rm -f {b64dest} {dest}", timeout=5)

        for i, chunk in enumerate(chunks):
            # base64 chars are A-Z a-z 0-9 + / = — all safe inside single quotes
            t.run(f"printf '%s' '{chunk}' >> {b64dest}", timeout=12)
            if (i + 1) % 10 == 0 or i == total - 1:
                pct = (i + 1) * 100 // total
                print(f"\r  {C.B}b64 send{C.RS}: {i+1}/{total} ({pct}%)  ", end="", flush=True)

        print()
        step("Decoding on device…")
        out = t.run(f"busybox2 base64 -d {b64dest} > {dest} 2>&1 && ls -la {dest}", timeout=30)
        t.run(f"rm -f {b64dest}", timeout=5)

        size = _parse_ls_size(out, rname)
        if size and abs(size - len(data)) < 10:
            t.close()
            return True
        warn(f"Decode result: {out!r}")
        t.close()
        return False
    except Exception as e:
        warn(f"base64-over-telnet failed: {e}")
        return False


def _parse_ls_size(ls_output: str, filename: str) -> int:
    """Extract file size from 'ls -la' output line matching filename."""
    for line in ls_output.splitlines():
        if filename in line:
            parts = line.split()
            if len(parts) >= 5:
                try:
                    return int(parts[4])
                except ValueError:
                    pass
    return 0


def _verify_file(host: str, user: str, pwd: str, path: str, expected_size: int) -> bool:
    try:
        t = _connect(host, user, pwd)
        result = _verify_file_telnet(t, path, expected_size)
        t.close()
        return result
    except Exception:
        return False


def _verify_file_telnet(t: Telnet, path: str, expected_size: int) -> bool:
    out  = t.run(f"ls -la {path} 2>&1", timeout=8)
    name = path.split("/")[-1]
    size = _parse_ls_size(out, name)
    if size and abs(size - expected_size) < 10:
        return True
    if "No such file" in out or not size:
        return False
    return False


def _upload(binary: Path, rname: str, host: str, user: str, pwd: str):
    step(f"Uploading  : {binary.name}  ({binary.stat().st_size/1024:.1f} KB)")
    step(f"Destination: {host}:{DEVICE_TMP}/{rname}")

    for label, fn in [
        ("HTTP server → device wget/curl", _upload_http),
        ("base64 over telnet (busybox2)", _upload_b64),
    ]:
        step(f"Trying: {label}")
        try:
            if fn(binary, rname, host, user, pwd):
                ok(f"Upload OK → {DEVICE_TMP}/{rname}")
                # Always chmod +x so binary is immediately executable
                try:
                    t = _connect(host, user, pwd)
                    t.run(f"chmod +x {DEVICE_TMP}/{rname}", timeout=5)
                    t.close()
                except Exception:
                    pass
                return
        except Exception as e:
            warn(f"  {label}: {e}")

    die("All upload methods failed.\n"
        "  • HTTP: check network between this machine and device\n"
        "  • b64 : check device has busybox2 at /bin/busybox2")


# ─── Download (device fetches file from URL) ──────────────────────────────────
def cmd_download(args):
    """Have the XGS modem (wget/curl available) download a URL directly to its tmp dir."""
    url       = args.url
    dest_name = (args.dest
                 or url.rstrip("/").split("/")[-1].split("?")[0]
                 or "downloaded")
    dest = f"{DEVICE_TMP}/{dest_name}"

    h, u, p = resolve_device(args)
    step(f"Device download: {url}")
    info(f"Destination    : {h}:{dest}")

    try:
        t = _connect(h, u, p)
        # XGS has GNU Wget 1.11.2 at /usr/bin/wget and busybox wget at /bin/wget
        cmd = (
            f"rm -f {dest}; "
            f"wget -q --timeout=30 -O {dest} '{url}' 2>&1 || "
            f"curl -s --connect-timeout 30 -L -o {dest} '{url}' 2>&1; "
            f"ls -la {dest} 2>&1"
        )
        out = t.run(cmd, timeout=90)
        t.run(f"chmod +x {dest} 2>/dev/null; true", timeout=5)
        t.close()

        size = _parse_ls_size(out, dest_name)
        if size:
            ok(f"Downloaded     : {dest}  ({size/1024:.1f} KB)")
        else:
            die(f"Download failed. Device output:\n  {out}")
    except Exception as e:
        die(f"Download failed: {e}")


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


# ─── open-ftp ─────────────────────────────────────────────────────────────────
def cmd_open_ftp(args):
    """Unblock FTP port 21 in device iptables (needed after reboot if using bftpd)."""
    h, u, p = resolve_device(args)
    step("Unblocking FTP via iptables…")
    try:
        t = _connect(h, u, p)
        for rule in [
            "iptables -I INPUT 1 -p tcp --dport 21 -j ACCEPT",
            "iptables -I INPUT 1 -p tcp --dport 20 -j ACCEPT",
            "iptables -I INPUT 1 -p tcp --dport 1024:65535 -j ACCEPT",
        ]:
            t.run(rule, timeout=5)
        check = t.run("iptables -L INPUT -n | grep ' dpt:21 '", timeout=5)
        t.close()
        ok("FTP port 21 is now open")
        if check:
            print(f"  {check}")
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
            "CPU"    : "cat /proc/cpuinfo | grep -E 'model name|Hardware|Processor|cpu MHz' | head -6",
            "Memory" : "free",
            "Storage": "df -h /tmp 2>/dev/null || df -h",
            "Network": "ifconfig 2>/dev/null | grep -E 'inet |HWaddr' | head -10",
            "Uptime" : "uptime",
            "User"   : "id",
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
                line = input(f"{C.G}xgs#{C.RS} ").strip()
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
        print(f"{C.BL}Current device config{C.RS} (source: CLI > env > .xgs > default)")
        print(f"  host     : {C.G}{h}{C.RS}")
        print(f"  user     : {u}")
        print(f"  password : {'*' * len(p)}")
        print()
        if cfg:
            print(f"  .xgs file: {CONFIG_FILE.resolve()}")
        else:
            print(f"  .xgs file: (not found — using defaults)")
        print()
        print(f"  env vars : XGS_HOST / XGS_USER / XGS_PASS")
        print(f"  save cmd : python xgs_build.py config --save [-H HOST] [-U USER] [-P PASS]")


# ─── CLI ──────────────────────────────────────────────────────────────────────
def _device_args(p):
    """Add device connection flags to a parser."""
    g = p.add_argument_group("device (overrides env/config/default)")
    g.add_argument("-H", "--host",     default=None,
                   metavar="HOST",
                   help="device hostname or IP  (env: XGS_HOST)")
    g.add_argument("-U", "--user",     default=None,
                   metavar="USER",
                   help="login user             (env: XGS_USER)")
    g.add_argument("-P", "--password", default=None,
                   metavar="PASS",
                   help="login password         (env: XGS_PASS)")


def _build_args(p, *, include_deploy=False):
    p.add_argument("source", help="C/C++ source file (.c / .cpp)")
    p.add_argument("-o", "--output", default=None, metavar="NAME",
                   help="output binary name (default: source stem)")

    g = p.add_argument_group("link mode")
    me = g.add_mutually_exclusive_group()
    me.add_argument("-s", "--static",  action="store_true",
                    help="static — self-contained, no runtime glibc dependency")
    me.add_argument("-d", "--dynamic", action="store_true",
                    help="dynamic (default) — needs device glibc ≥ 2.17")

    g2 = p.add_argument_group("optimization / debug")
    g2.add_argument("-O", "--optimize", default="2",
                    choices=["0","1","2","3","s","g"], metavar="LEVEL",
                    help="optimization: 0/1/2/3/s/g  (default: 2)")
    g2.add_argument("-g", "--debug",    action="store_true",
                    help="debug symbols (-g -DDEBUG), disables strip")
    g2.add_argument("--no-strip",       action="store_true",
                    help="keep symbols even on release builds")

    g3 = p.add_argument_group("warnings")
    g3.add_argument("--Wall",   dest="Wall",   action="store_true", default=True)
    g3.add_argument("--no-Wall",dest="Wall",   action="store_false")
    g3.add_argument("--Wextra", dest="Wextra", action="store_true",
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
        prog="xgs_build",
        description=(
            f"{C.BL}XGS Cross-Compile Tool{C.RS}  —  "
            "VNPT XSW240-N (050-XGS) · aarch64 · glibc 2.32 · Linux 5.4.55"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python xgs_build.py setup
  python xgs_build.py config --save -H 192.168.1.1 -U admin -P secret
  python xgs_build.py build   hello.c
  python xgs_build.py build   hello.c -s -O2              # static optimized
  python xgs_build.py build   hello.c -g -O0 --Wextra     # debug
  python xgs_build.py build   hello.c -l m -l pthread -D NDEBUG
  python xgs_build.py build   hello.c --run -H 10.0.0.1   # build+upload+run
  python xgs_build.py deploy  hello.c                     # same as build --run
  python xgs_build.py download https://example.com/tool   # device fetches URL directly
  python xgs_build.py upload  ./hello
  python xgs_build.py run     hello --run-args "-v 2"
  python xgs_build.py info    -H mydevice.local
  python xgs_build.py shell
  python xgs_build.py open-ftp

device config (checked in order):
  1. CLI flags: -H / --host,  -U / --user,  -P / --password
  2. Env vars:  XGS_HOST,     XGS_USER,     XGS_PASS
  3. File:      .xgs  (in current directory)
  4. Default:   YOUR_MODEM_IP / admin / YOUR_PASSWORD
        """,
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.required = True

    # setup
    s = sub.add_parser("setup", help="check/install cross-compiler")
    s.set_defaults(func=cmd_setup)

    # config
    s = sub.add_parser("config", help="show or save device connection config")
    s.add_argument("--save", action="store_true",
                   help="write config to .xgs file")
    _device_args(s)
    s.set_defaults(func=cmd_config)

    # build
    s = sub.add_parser("build",
                       help="compile .c for the XGS device",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=True)
    s.set_defaults(func=cmd_build)

    # deploy  (build + upload + run)
    s = sub.add_parser("deploy",
                       help="build + upload + run (one shot)",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=False)
    s.set_defaults(func=cmd_deploy)

    s = sub.add_parser("download",
                       help="have device fetch a URL via wget/curl (XGS has wget/curl)")
    s.add_argument("url",  help="URL to download on device")
    s.add_argument("--dest", default=None, metavar="NAME",
                   help="destination filename on device (default: URL basename)")
    _device_args(s)
    s.set_defaults(func=cmd_download)

    # upload
    s = sub.add_parser("upload", help="upload existing binary to device")
    s.add_argument("binary", help="local binary file")
    s.add_argument("--remote-name", default=None, metavar="NAME",
                   help="filename on device (default: same as local)")
    _device_args(s)
    s.set_defaults(func=cmd_upload)

    # run
    s = sub.add_parser("run", help="run binary on device via telnet")
    s.add_argument("binary", help="binary name as uploaded to device")
    s.add_argument("--run-args", default=None, metavar="ARGS",
                   help="arguments to pass to the binary")
    _device_args(s)
    s.set_defaults(func=cmd_run)

    # open-ftp
    s = sub.add_parser("open-ftp", help="unblock FTP port 21 in iptables")
    _device_args(s)
    s.set_defaults(func=cmd_open_ftp)

    # info
    s = sub.add_parser("info", help="print device sys info via telnet")
    _device_args(s)
    s.set_defaults(func=cmd_info)

    # shell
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
