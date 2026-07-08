#!/usr/bin/env python3
"""
ns_build.py — Cross-compile & deploy tool for VNPT 040-NS
Target: arm-linux-gnueabi · glibc 2.22 · Linux 4.4.115 · BusyBox 1.00
CPU:    ARM Cortex-A53 AArch32 (armv7l, part 0xD03 confirmed) · MediaTek ECONET · dual-core
Float:  -mfloat-abi=soft REQUIRED — kernel 4.4.115 built WITHOUT CONFIG_VFP.
        VFP/NEON instructions → SIGILL. All float via libgcc software emulation.
        DO NOT use -mfloat-abi=softfp — it emits VFP compute instructions → SIGILL.

Usage
-----
  python ns_build.py setup                     # install cross-compiler
  python ns_build.py build hello.c             # dynamic, stripped (default)
  python ns_build.py build hello.c -s          # static
  python ns_build.py build hello.c -g -O0      # debug
  python ns_build.py build hello.c -l m -D PI=3.14
  python ns_build.py build hello.c --run       # build + upload + run
  python ns_build.py deploy hello.c            # build + upload + run (alias)
  python ns_build.py upload ./hello            # upload existing binary
  python ns_build.py run hello                 # run binary on device
  python ns_build.py info                      # uname/cpu/mem via SSH
  python ns_build.py shell                     # interactive SSH shell
  python ns_build.py config                    # show / save device config

Device options (override config file / env vars / defaults):
  -H / --host HOST      device hostname or IP
  -U / --user USER      login username
  -P / --password PASS  login password

Config priority: CLI flag > env (NS_HOST / NS_USER / NS_PASS) > .ns file > built-in default

NOTES:
  - FTP upload to device is PROHIBITED (triggers flash write + reboot via bftpd).
  - Upload methods: echo-hex over SSH (primary) → HTTP+wget/curl (secondary, needs NS_HTTP_IP).
  - echo-hex: encodes binary as \\xNN hex escapes, sends via echo -ne chunks over SSH session.
  - HTTP: set NS_HTTP_IP env var to an IP reachable by the device (useless for WAN without it).
  - Device temp dir: /tmp/var/tmp (tmpfs, writable, survives processes).
  - SSH uses dropbear 2020.81; pexpect is used for password injection.
  - Binary ABI: arm-linux-gnueabi (ld-linux.so.3), softfp, glibc 2.22.
"""

import argparse
import configparser
import http.server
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
_DEFAULT_HOST = "YOUR_MODEM_IP"
_DEFAULT_USER = "admin"
_DEFAULT_PASS = "YOUR_PASSWORD"
_DEFAULT_PORT_SSH  = 22

CONFIG_FILE = Path(".ns")

# ─── Target / toolchain ───────────────────────────────────────────────────────
TARGET_TRIPLE = "arm-linux-gnueabi"
# ARMv7-A soft-float. Kernel 4.4.115 was built WITHOUT CONFIG_VFP.
# VFP/NEON instructions → SIGILL. Must use -mfloat-abi=soft (full software float).
# -mtune=cortex-a53: A53 AArch32 scheduling (CPU part=0xD03 confirmed by SSH).
MARCH         = "armv7-a"
FLOAT_FLAGS   = ["-mfloat-abi=soft", "-mtune=cortex-a53"]

COMPILER_CANDIDATES = [
    "arm-linux-gnueabi-gcc",
    "arm-unknown-linux-gnueabi-gcc",
    "arm-buildroot-linux-gnueabi-gcc",
    "arm-none-linux-gnueabi-gcc",
]
STRIP_CANDIDATES = [
    "arm-linux-gnueabi-strip",
    "arm-unknown-linux-gnueabi-strip",
    "arm-buildroot-linux-gnueabi-strip",
    "arm-none-linux-gnueabi-strip",
]
OBJDUMP_CANDIDATES = [
    "arm-linux-gnueabi-objdump",
    "arm-unknown-linux-gnueabi-objdump",
    "arm-buildroot-linux-gnueabi-objdump",
]

# Device writable tmpfs
DEVICE_TMP = "/tmp/var/tmp"
HTTP_PORT  = 19191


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
            or os.environ.get("NS_HOST")
            or file_cfg.get("host")
            or _DEFAULT_HOST)
    user = (getattr(args, "user", None)
            or os.environ.get("NS_USER")
            or file_cfg.get("user")
            or _DEFAULT_USER)
    pwd  = (getattr(args, "password", None)
            or os.environ.get("NS_PASS")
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
class Toolchain:
    def __init__(self):
        self.cc      = None
        self.strip   = None
        self.objdump = None

    def find(self) -> bool:
        for name in COMPILER_CANDIDATES:
            if shutil.which(name):
                self.cc      = name
                self.strip   = next((n for n in STRIP_CANDIDATES   if shutil.which(n)), None)
                self.objdump = next((n for n in OBJDUMP_CANDIDATES if shutil.which(n)), None)
                return True
        return False

    def version(self) -> str:
        try:
            r = subprocess.run([self.cc, "--version"], capture_output=True, text=True)
            return r.stdout.splitlines()[0] if r.returncode == 0 else "unknown"
        except Exception:
            return "unknown"


# ─── Setup ────────────────────────────────────────────────────────────────────
def cmd_setup(args):
    info(f"Host OS  : {Platform.system} {Platform.machine}")
    info(f"Target   : {TARGET_TRIPLE}  (Cortex-A53 AArch32 · soft-float · glibc 2.22 · Linux 4.4.115)")
    print()
    tc = Toolchain()
    if tc.find():
        ok(f"Compiler : {tc.cc}")
        ok(f"Version  : {tc.version()}")
        ok(f"Strip    : {tc.strip or 'not found'}")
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
        # messense tap provides arm-unknown-linux-gnueabi (soft-float, matches NS modem ABI)
        print(f"\n{C.Y}macOS — installing arm-linux-gnueabi cross-toolchain…{C.RS}")
        print("  Using messense/macos-cross-toolchains (soft-float, correct for NS):\n")
        _run_die(["brew", "tap", "messense/macos-cross-toolchains"])
        _run_die(["brew", "install", "arm-unknown-linux-gnueabi"])
        print()
        print(f"{C.Y}Note: if brew install fails, download the Linaro toolchain manually:{C.RS}")
        print("  https://releases.linaro.org/components/toolchain/binaries/")
        print("  Select: 7.x / arm-linux-gnueabi / gcc-linaro-7.x-arm-linux-gnueabi-x86_64_linux.tar.xz")
        print("  Extract and add to PATH.")

    elif Platform.is_linux:
        mgr = Platform.pkg_mgr()
        if mgr in ("apt-get", "apt"):
            _run_die(["sudo", mgr, "update", "-qq"])
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-arm-linux-gnueabi",
                      "binutils-arm-linux-gnueabi",
                      "libc6-dev-armel-cross"])
        elif mgr in ("dnf", "yum"):
            _run_die(["sudo", mgr, "install", "-y",
                      "gcc-arm-linux-gnueabi", "binutils-arm-linux-gnueabi"])
        elif mgr == "pacman":
            _run_die(["sudo", "pacman", "-Sy", "--noconfirm",
                      "arm-linux-gnueabi-gcc"])
        else:
            die("Unsupported Linux package manager.\n"
                "  Install 'gcc-arm-linux-gnueabi' manually.")

    elif Platform.is_win:
        print(f"\n{C.Y}Windows — choose one:{C.RS}\n")
        print("  1. WSL2 (recommended):")
        print("       wsl --install -d Ubuntu")
        print("       wsl -- sudo apt-get install -y gcc-arm-linux-gnueabi binutils-arm-linux-gnueabi\n")
        print("  2. Linaro toolchain (arm-linux-gnueabi, NOT gnueabihf):")
        print("       https://releases.linaro.org/components/toolchain/binaries/")
        print("       Download: gcc-linaro-*-arm-linux-gnueabi-i686_mingw32.tar.xz\n")
        die("Install one of the above, then re-run: python ns_build.py setup")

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
        die("Cross-compiler not found. Run: python ns_build.py setup")

    flags = [f"-march={MARCH}"] + FLOAT_FLAGS + [f"-O{opts.optimize}"]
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

    step(f"Compiling  : {src.name}")
    info(f"Compiler   : {tc.cc}")
    info(f"Flags      : {' '.join(flags)}")

    r = subprocess.run([tc.cc] + flags + ["-o", str(output.resolve()), str(src.resolve())])
    if r.returncode != 0:
        die(f"Compilation failed (exit {r.returncode})")

    if not opts.debug and not getattr(opts, "no_strip", False) and tc.strip:
        step("Stripping…")
        subprocess.run([tc.strip, str(output.resolve())], capture_output=True)

    size_kb = output.stat().st_size / 1024
    link    = "static" if opts.static else "dynamic"
    ok(f"Output     : {output}  ({size_kb:.1f} KB · {link})")

    if not opts.static and tc.objdump:
        _show_glibc_deps(output, tc)

    return output


def _show_glibc_deps(binary: Path, tc: Toolchain):
    try:
        r = subprocess.run([tc.objdump, "-p", str(binary)],
                           capture_output=True, text=True)
        vers = sorted({w for line in r.stdout.splitlines()
                         for w in line.split() if w.startswith("GLIBC_")})
        if vers:
            info(f"glibc need : {', '.join(vers)}  (device has 2.22 ✓)")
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
            _ssh_run(binary.name, getattr(args, "run_args", "") or "", h, u, p)


# ─── SSH client ───────────────────────────────────────────────────────────────
# Uses pexpect to spawn the system ssh binary. This is required because the
# NS modem's dropbear SSH daemon closes non-PTY connections before auth completes
# (detected empirically). pexpect creates a proper pseudo-terminal.

class SSH:
    PROMPT = [r'# ', r'\$ ']

    def __init__(self, host: str, port: int = 22, timeout: int = 30):
        self._host    = host
        self._port    = port
        self._timeout = timeout
        self._child   = None

    # ── internal ──────────────────────────────────────────────────────────────
    def _wait_prompt(self, timeout: int = 10):
        try:
            import pexpect as _px
        except ImportError:
            die("pexpect is required for NS SSH.\n"
                "  Install: pip3 install pexpect")
        self._child.expect(self.PROMPT, timeout=timeout)

    # ── public ────────────────────────────────────────────────────────────────
    def login(self, user: str, pwd: str):
        try:
            import pexpect as _px
        except ImportError:
            die("pexpect is required for NS SSH.\n"
                "  Install: pip3 install pexpect")

        cmd = (f"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=20 "
               f"-p {self._port} {user}@{self._host}")
        self._child = _px.spawn(cmd, timeout=self._timeout, encoding="utf-8")

        idx = self._child.expect(
            [r"[Pp]assword:", r"closed", _px.EOF, _px.TIMEOUT],
            timeout=30
        )
        if idx != 0:
            raise ConnectionError(
                f"SSH to {self._host} failed before password prompt (idx={idx}). "
                "Check host/port/credentials."
            )
        self._child.sendline(pwd)
        idx2 = self._child.expect(
            self.PROMPT + [r"denied", _px.EOF, _px.TIMEOUT],
            timeout=20
        )
        if idx2 >= len(self.PROMPT):
            raise ConnectionError(
                "SSH authentication failed — wrong password? "
                f"(idx2={idx2})"
            )

    def prompt(self, timeout: int = 10):
        self._wait_prompt(timeout)

    def run(self, cmd: str, timeout: int = 30) -> str:
        """
        Run command via SSH and return stdout/stderr.
        Uses sentinel echo trick identical to the XGS telnet implementation.

        With a PTY-based SSH session the terminal echoes every typed character,
        so the buffer after sending 'echo BEG; CMD; echo END' looks like:
          echo BEG; CMD; echo END   ← terminal echo (line noise)
          BEG                        ← real output of 'echo BEG'
          [CMD output]
          END                        ← real output of 'echo END'
          #                          ← prompt

        Strategy:
          1. expect(BEG) → eats terminal echo up to first BEG
          2. expect(BEG, 4s) → eats real BEG output (or times out if echo is off)
          3. expect(END) → captures CMD output in .before
        """
        try:
            import pexpect as _px
        except ImportError:
            die("pexpect is required for NS SSH.")

        ts    = int(time.monotonic() * 1000) % 999999
        s_beg = f"__NB{ts}__"
        s_end = f"__NE{ts}__"
        self._child.sendline(f"echo '{s_beg}'; {cmd}; echo '{s_end}'")

        # Step 1: consume terminal echo up to first s_beg
        self._child.expect(s_beg, timeout=timeout)
        # Step 2: consume real output of first echo
        try:
            self._child.expect(s_beg, timeout=4)
        except _px.TIMEOUT:
            pass
        # Step 3: capture actual command output
        self._child.expect(s_end, timeout=timeout)
        text = self._child.before
        try:
            self._wait_prompt(timeout=5)
        except Exception:
            pass
        return text.strip() if text else ""

    def close(self):
        if self._child:
            try:
                self._child.sendline("exit")
                self._child.close()
            except Exception:
                pass
            self._child = None


def _connect(host: str, user: str, pwd: str) -> SSH:
    info(f"Connecting : ssh {user}@{host}")
    s = SSH(host, _DEFAULT_PORT_SSH, timeout=30)
    s.login(user, pwd)
    ok("Logged in")
    return s


# ─── Upload ───────────────────────────────────────────────────────────────────
# Strategy (no FTP — bftpd flash write + reboot; no TFTP — prohibited):
#   1. echo-hex over SSH  — encode binary as \xNN, send via echo -ne chunks
#   2. HTTP server        — host serves file, device wget/curl downloads it
#                           (requires NS_HTTP_IP set to a host IP the device can reach)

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


# ── Method 1: echo-hex over SSH ───────────────────────────────────────────────
def _upload_ssh_echo(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """Upload binary using echo -ne \\xNN hex encoding over the pexpect SSH session.

    Works regardless of network topology (device on WAN, no server needed on host).
    BusyBox ash echo -ne confirmed working on NS modem; printf not available.

    Chunk size: 512 bytes → 2048 chars of \\xNN per line.
    Typical dynamic binary (5–20 KB): 10–40 chunks, a few seconds.
    Large static binary (>200 KB): warns the user; HTTP is faster if accessible.
    """
    data     = binary.read_bytes()
    total    = len(data)
    dest     = f"{DEVICE_TMP}/{rname}"
    CHUNK    = 512
    n_chunks = max(1, (total + CHUNK - 1) // CHUNK)

    if total > 300_000:
        warn(f"Binary is {total/1024:.0f} KB — echo-hex upload will be slow "
             f"({n_chunks} chunks).")
        warn("Set NS_HTTP_IP to a reachable host IP and the HTTP method will "
             "be tried first.")

    info(f"Echo-hex   : {total} bytes → {n_chunks} chunk(s) of {CHUNK} B")

    try:
        s = _connect(host, user, pwd)
        s.run(f"rm -f {dest}", timeout=10)

        for idx, offset in enumerate(range(0, total, CHUNK)):
            chunk   = data[offset: offset + CHUNK]
            hex_str = "".join(f"\\x{b:02x}" for b in chunk)
            redir   = ">" if idx == 0 else ">>"
            s.run(f"echo -ne '{hex_str}' {redir} {dest}", timeout=20)
            if (idx + 1) % 10 == 0 or (idx + 1) == n_chunks:
                info(f"  {idx+1}/{n_chunks} chunks sent")

        out         = s.run(f"ls -la {dest} 2>&1", timeout=10)
        remote_size = _parse_ls_size(out, rname)
        s.close()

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


# ── Method 2: HTTP server → wget/curl ─────────────────────────────────────────
def _make_http_handler(directory: Path):
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(directory), **kw)
        def log_message(self, *_): pass
        def log_error(self, *_):   pass
    return H


def _start_http(directory: Path, host_ip: str, port: int):
    srv = http.server.HTTPServer((host_ip, port), _make_http_handler(directory))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def _upload_http(binary: Path, rname: str, host: str, user: str, pwd: str) -> bool:
    """Start HTTP server on host → device wget/curl downloads file.

    For WAN devices: set NS_HTTP_IP env var to a public/reachable IP
    (e.g. your VPS or port-forwarded address). Auto-detected LAN IP won't
    work when the device is on the internet.
    """
    host_ip = os.environ.get("NS_HTTP_IP") or _local_ip_toward(host)
    if not host_ip:
        warn("Cannot determine host IP (set NS_HTTP_IP for WAN devices)")
        return False

    srv  = _start_http(binary.parent.resolve(), host_ip, HTTP_PORT)
    time.sleep(0.3)
    url  = f"http://{host_ip}:{HTTP_PORT}/{binary.name}"
    dest = f"{DEVICE_TMP}/{rname}"
    info(f"HTTP serve : {url}")

    try:
        s = _connect(host, user, pwd)
        s.run(
            f"iptables -I OUTPUT 1 -p tcp --dport {HTTP_PORT} -j ACCEPT "
            f"2>/dev/null; true",
            timeout=5,
        )
        cmd = (
            f"rm -f {dest}; "
            f"/userfs/bin/wget -q --timeout=20 -O {dest} '{url}' 2>&1 || "
            f"wget -q --timeout=20 -O {dest} '{url}' 2>&1 || "
            f"/usr/bin/curl -s --connect-timeout 20 -o {dest} '{url}' 2>&1; "
            f"ls -la {dest} 2>&1"
        )
        out = s.run(cmd, timeout=60)
        s.close()

        remote_size = _parse_ls_size(out, rname)
        local_size  = binary.stat().st_size
        if remote_size and abs(remote_size - local_size) < 10:
            return True
        if remote_size:
            warn(f"Size mismatch: local={local_size} remote={remote_size}")
        else:
            warn(f"HTTP verify failed. Device output:\n  {out}")
        return False

    except Exception as e:
        warn(f"HTTP upload failed: {e}")
        return False
    finally:
        srv.shutdown()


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
        ("echo-hex over SSH", _upload_ssh_echo),
        ("HTTP server → device wget/curl", _upload_http),
    ]:
        step(f"Trying: {label}")
        try:
            if fn(binary, rname, host, user, pwd):
                ok(f"Upload OK → {DEVICE_TMP}/{rname}")
                try:
                    s = _connect(host, user, pwd)
                    s.run(f"chmod +x {DEVICE_TMP}/{rname}", timeout=5)
                    s.close()
                except Exception:
                    pass
                return
        except Exception as e:
            warn(f"  {label}: {e}")

    die(
        "All upload methods failed.\n"
        "  • echo-hex: check SSH connectivity (pexpect installed?)\n"
        "  • HTTP    : device is probably on WAN — set NS_HTTP_IP to a public\n"
        "              IP or VPS address that the device can reach:\n"
        "              NS_HTTP_IP=<reachable-ip> python ns_build.py deploy ..."
    )


# ─── Download (device fetches file from URL) ──────────────────────────────────
def cmd_download(args):
    """Have the NS modem (wget/curl available) download a URL directly to its tmp dir."""
    url       = args.url
    dest_name = (args.dest
                 or url.rstrip("/").split("/")[-1].split("?")[0]
                 or "downloaded")
    dest = f"{DEVICE_TMP}/{dest_name}"

    h, u, p = resolve_device(args)
    step(f"Device download: {url}")
    info(f"Destination    : {h}:{dest}")

    try:
        s = _connect(h, u, p)
        # wget available at /userfs/bin/wget (GNU Wget 1.11.2) and /usr/bin/wget
        cmd = (
            f"rm -f {dest}; "
            f"wget -q --timeout=30 -O {dest} '{url}' 2>&1 || "
            f"/userfs/bin/wget -q --timeout=30 -O {dest} '{url}' 2>&1 || "
            f"curl -s --connect-timeout 30 -L -o {dest} '{url}' 2>&1; "
            f"ls -la {dest} 2>&1"
        )
        out = s.run(cmd, timeout=90)
        s.run(f"chmod +x {dest} 2>/dev/null; true", timeout=5)
        s.close()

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
def _ssh_run(rname: str, run_args: str, host: str, user: str, pwd: str):
    path = f"{DEVICE_TMP}/{rname}"
    step(f"Running    : {path} {run_args}".strip())
    try:
        s = _connect(host, user, pwd)
        s.run(f"chmod +x {path}", timeout=5)
        out = s.run(f"{path} {run_args}".strip(), timeout=30)
        s.close()
        print(f"\n{C.G}{'─'*52}{C.RS}")
        print(out)
        print(f"{C.G}{'─'*52}{C.RS}\n")
        ok("Execution complete")
    except Exception as e:
        die(f"SSH run failed: {e}")


def cmd_run(args):
    h, u, p = resolve_device(args)
    _ssh_run(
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
    _ssh_run(binary.name, getattr(args, "run_args", "") or "", h, u, p)


# ─── Info ─────────────────────────────────────────────────────────────────────
def cmd_info(args):
    h, u, p = resolve_device(args)
    step(f"Device info: {h}")
    try:
        s = _connect(h, u, p)
        sections = {
            "System" : "uname -a",
            "CPU"    : "cat /proc/cpuinfo | grep -E 'model name|Hardware|Processor|cpu MHz|BogoMIPS' | head -8",
            "Memory" : "free",
            "Storage": "df -h /tmp 2>/dev/null; df -h /userfs 2>/dev/null",
            "Network": "ifconfig 2>/dev/null | grep -E 'inet |HWaddr' | head -10",
            "Uptime" : "uptime",
            "User"   : "whoami 2>/dev/null; echo $USER",
        }
        print()
        for label, cmd in sections.items():
            try:
                out = s.run(cmd, timeout=8)
                if out:
                    print(f"{C.B}{label}{C.RS}")
                    for line in out.splitlines():
                        print(f"  {line}")
                    print()
            except Exception:
                warn(f"Timeout: {label}")
        s.close()
    except Exception as e:
        die(f"SSH error: {e}")


# ─── Shell ────────────────────────────────────────────────────────────────────
def cmd_shell(args):
    h, u, p = resolve_device(args)
    step(f"Shell on {h}  (Ctrl-C or 'exit' to quit)")
    try:
        s = _connect(h, u, p)
        print(f"{C.Y}Type commands below. 'exit' or Ctrl-C to quit.{C.RS}\n")
        while True:
            try:
                line = input(f"{C.G}ns#{C.RS} ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if line in ("exit", "quit", "q"):
                break
            if not line:
                continue
            try:
                print(s.run(line, timeout=30))
            except Exception:
                warn("Command timed out or error")
        s.close()
    except Exception as e:
        die(f"SSH error: {e}")


# ─── Config ───────────────────────────────────────────────────────────────────
def cmd_config(args):
    if getattr(args, "save", False):
        h, u, p = resolve_device(args)
        save_config(h, u, p)
        info(f"  host     = {h}")
        info(f"  user     = {u}")
        info(f"  password = {'*' * len(p)}")
    else:
        h, u, p = resolve_device(args)
        print()
        print(f"{C.BL}Current device config{C.RS} (source: CLI > env > .ns > default)")
        print(f"  host     : {C.G}{h}{C.RS}")
        print(f"  user     : {u}")
        print(f"  password : {'*' * len(p)}")
        print()
        cfg = load_config()
        if cfg:
            print(f"  .ns file : {CONFIG_FILE.resolve()}")
        else:
            print(f"  .ns file : (not found — using defaults)")
        print()
        print(f"  env vars : NS_HOST / NS_USER / NS_PASS")
        print(f"  save cmd : python ns_build.py config --save [-H HOST] [-U USER] [-P PASS]")


# ─── CLI ──────────────────────────────────────────────────────────────────────
def _device_args(p):
    g = p.add_argument_group("device (overrides env/config/default)")
    g.add_argument("-H", "--host",     default=None, metavar="HOST",
                   help="device IP / hostname  (env: NS_HOST)")
    g.add_argument("-U", "--user",     default=None, metavar="USER",
                   help="login user            (env: NS_USER)")
    g.add_argument("-P", "--password", default=None, metavar="PASS",
                   help="login password        (env: NS_PASS)")


def _build_args(p, *, include_deploy=False):
    p.add_argument("source", help="C/C++ source file (.c / .cpp)")
    p.add_argument("-o", "--output", default=None, metavar="NAME",
                   help="output binary name (default: source stem)")

    g = p.add_argument_group("link mode")
    me = g.add_mutually_exclusive_group()
    me.add_argument("-s", "--static",  action="store_true",
                    help="static — self-contained, no glibc dependency")
    me.add_argument("-d", "--dynamic", action="store_true",
                    help="dynamic (default) — needs device glibc ≥ 2.22")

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
        prog="ns_build",
        description=(
            f"{C.BL}NS Cross-Compile Tool{C.RS}  —  "
            "VNPT 040-NS · armv7l (Cortex-A53 AArch32) · soft-float · glibc 2.22 · Linux 4.4.115"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python ns_build.py setup
  python ns_build.py config --save -H YOUR_MODEM_IP -U admin -P secret
  python ns_build.py build   hello.c
  python ns_build.py build   hello.c -s -O2              # static optimized
  python ns_build.py build   hello.c -g -O0 --Wextra     # debug
  python ns_build.py build   hello.c -l m -l pthread -D NDEBUG
  python ns_build.py build   hello.c --run               # build+upload+run
  python ns_build.py deploy  hello.c                     # same as build --run
  python ns_build.py upload  ./hello
  python ns_build.py run     hello --run-args "-v 2"
  python ns_build.py info    -H YOUR_MODEM_IP
  python ns_build.py shell

device config (checked in order):
  1. CLI flags: -H / --host,  -U / --user,  -P / --password
  2. Env vars:  NS_HOST,      NS_USER,      NS_PASS
  3. File:      .ns  (in current directory)
  4. Default:   YOUR_MODEM_IP / admin / YOUR_PASSWORD

IMPORTANT — float ABI:
  NS modem uses arm-linux-gnueabi (soft-float ABI, ld-linux.so.3 linker).
  Do NOT use arm-linux-gnueabihf — that targets ld-linux-armhf.so.3 → not found.
  MUST use -mfloat-abi=soft (already in FLOAT_FLAGS). Kernel has no CONFIG_VFP.
  -mfloat-abi=softfp LOOKS like soft calling convention but emits VFP instructions → SIGILL!
        """,
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    sub.required = True

    s = sub.add_parser("setup", help="check/install cross-compiler")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("config", help="show or save device connection config")
    s.add_argument("--save", action="store_true", help="write config to .ns file")
    _device_args(s)
    s.set_defaults(func=cmd_config)

    s = sub.add_parser("build",
                       help="compile .c for the NS device",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=True)
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("deploy",
                       help="build + upload + run (one shot)",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _build_args(s, include_deploy=False)
    s.set_defaults(func=cmd_deploy)

    s = sub.add_parser("download",
                       help="have device fetch a URL via wget/curl (NS has wget/curl)")
    s.add_argument("url",  help="URL to download on device")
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

    s = sub.add_parser("run", help="run binary on device via SSH")
    s.add_argument("binary", help="binary name as uploaded to device")
    s.add_argument("--run-args", default=None, metavar="ARGS",
                   help="arguments to pass to the binary")
    _device_args(s)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("info", help="print device sys info via SSH")
    _device_args(s)
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("shell", help="interactive SSH shell session")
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
