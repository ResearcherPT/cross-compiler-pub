# ─────────────────────────────────────────────────────────────────────────────
#  H Cross-Compile Makefile
#  Target: VNPT HG1040-H · mips-linux-uclibc · uClibc 0.9.33.2 · Linux 2.6.36
#  CPU:    MIPS 34Kc big-endian (mips32r2) · EcoNet EN751221
#
#  Quick start:
#    make              # build static (default — recommended for H modem)
#    make dynamic      # build dynamic (requires uclibc toolchain)
#    make debug        # build with debug symbols
#    make deploy       # build + upload + run on device
#    make run          # run binary already on device
#    make upload       # upload only
#    make shell        # interactive telnet shell
#    make info         # device info
#    make clean        # remove build artefacts
#
#  Override any variable on the command line:
#    make TARGET=myapp
#    make SRC=myapp.c
#    make DEVICE=<modem-ip> deploy
#    make OPT=0 DEBUG=1
#
#  IMPORTANT — static by default:
#    H modem uses uClibc 0.9.33.2, NOT glibc. Dynamic builds require a
#    matching mips-linux-uclibc toolchain. Static builds work with any
#    MIPS big-endian compiler (musl, glibc, uclibc) and are the default.
#
#  IMPORTANT — big-endian MIPS:
#    Use mips-* toolchain (NOT mipsel-*). uname -m = 'mips' = big-endian.
#    Dynamic linker: /lib/ld-uClibc.so.0 (not ld-linux.so.3).
# ─────────────────────────────────────────────────────────────────────────────

# ── Source & output ───────────────────────────────────────────────────────────
SRC    ?= hello.c
TARGET ?= $(basename $(SRC))

# ── Toolchain candidates (first found is used) ────────────────────────────────
# Priority: uclibc > musl > gnu (static only for musl/gnu)
CC     := $(or $(shell which mips-linux-uclibc-gcc 2>/dev/null),\
               $(shell which mips-buildroot-linux-uclibc-gcc 2>/dev/null),\
               $(shell which mips-unknown-linux-musl-gcc 2>/dev/null),\
               $(shell which mips-linux-gnu-gcc 2>/dev/null),\
               mips-linux-gnu-gcc)
STRIP  := $(subst -gcc,-strip,$(CC))
PYTHON := python3

# ── Architecture / target ─────────────────────────────────────────────────────
# mips32r2 = full MIPS 34Kc ISA; mtune=34kc = pipeline scheduling for 34Kc.
# -msoft-float: REQUIRED — EN751221 kernel has no CONFIG_CPU_HAS_FPU.
#   FPU instructions → SIGILL (confirmed by testing, zero FPU instructions in firmware).
#   All float/double done via libgcc software emulation.
# -fomit-frame-pointer: frees $fp register on MIPS (significant on 32-bit O32 ABI).
# -fno-strict-aliasing: essential for modem code doing raw byte/struct type punning.
ARCH_FLAGS := -march=mips32r2 -mtune=34kc -msoft-float \
              -fomit-frame-pointer -fno-strict-aliasing

# ── Static flag (default on — use STATIC=0 to disable) ───────────────────────
STATIC ?= 1
ifeq ($(STATIC),1)
  STATIC_FLAG := -static
else
  STATIC_FLAG :=
endif

# ── Optimization (default O2) ─────────────────────────────────────────────────
OPT    ?= 2

# ── Warnings ──────────────────────────────────────────────────────────────────
WARN   := -Wall

# ── Extra user flags ──────────────────────────────────────────────────────────
EXTRA  ?=

# ── Assembled CFLAGS ──────────────────────────────────────────────────────────
CFLAGS := $(ARCH_FLAGS) -O$(OPT) $(WARN) $(STATIC_FLAG) $(EXTRA)

# ── Device args forwarded to h_build.py ──────────────────────────────────────
ifdef DEVICE
  DEVICE_FLAG := -H $(DEVICE)
endif
ifdef DUSER
  DEVICE_FLAG += -U $(DUSER)
endif
ifdef DPASS
  DEVICE_FLAG += -P $(DPASS)
endif

# ── h_build.py wrapper ───────────────────────────────────────────────────────
HB := $(PYTHON) h_build.py $(DEVICE_FLAG)

# ─────────────────────────────────────────────────────────────────────────────
#  Targets
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: all dynamic debug clean strip deploy upload run shell info open-ftp help

## Default: static, stripped release build (recommended for H modem)
all: $(TARGET)

$(TARGET): $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	$(STRIP) $@ 2>/dev/null || true
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  static)"

## Dynamic build — requires mips-linux-uclibc toolchain + device uClibc 0.9.33.2
dynamic: STATIC_FLAG :=
dynamic: CFLAGS := $(ARCH_FLAGS) -O$(OPT) $(WARN) $(EXTRA)
dynamic: $(TARGET)_dyn
$(TARGET)_dyn: $(SRC)
	$(CC) $(ARCH_FLAGS) -O$(OPT) $(WARN) $(EXTRA) -o $@ $<
	$(STRIP) $@ 2>/dev/null || true
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  dynamic)"
	@echo "  WARNING: Dynamic binary requires uClibc 0.9.33.2 on device."
	@echo "           Only works if toolchain is mips-linux-uclibc."

## Debug build — symbols, no optimisation, no strip
debug: $(TARGET)_debug
$(TARGET)_debug: CFLAGS := $(ARCH_FLAGS) -O0 -Wall -Wextra -g -DDEBUG -static
$(TARGET)_debug: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	@echo ""
	@echo "  Built:  $@  (debug, static, not stripped)"

## Explicitly strip an existing binary
strip: $(TARGET)
	$(STRIP) $(TARGET)
	@echo "Stripped: $(TARGET)"

## Build + upload + run on device
deploy: $(TARGET)
	$(HB) deploy $(SRC) -o $(TARGET) \
	  $(if $(filter 0,$(STATIC)),,-s) \
	  $(if $(filter 1,$(DEBUG)),-g -O0,) \
	  $(if $(EXTRA),--extra-flags "$(EXTRA)",)

## Upload only (no run)
upload: $(TARGET)
	$(HB) upload ./$(TARGET)

## Run binary already on device
run:
	$(HB) run $(TARGET) $(if $(RUN_ARGS),--run-args "$(RUN_ARGS)",)

## Interactive telnet shell
shell:
	$(HB) shell

## Device info
info:
	$(HB) info

## Unblock FTP input port (download direction only — DO NOT use bftpd PUT!)
open-ftp:
	$(HB) open-ftp

## Remove all build artefacts
clean:
	rm -f $(TARGET) $(TARGET)_dyn $(TARGET)_debug *.o

## Show this help
help:
	@echo ""
	@echo "  H Cross-Compile Makefile"
	@echo "  Target: MIPS 34Kc big-endian · uClibc 0.9.33.2 · Linux 2.6.36"
	@echo ""
	@echo "  make [TARGET=app] [SRC=app.c] [OPT=2] [STATIC=1] [EXTRA=flags]"
	@echo ""
	@echo "  Build targets:"
	@echo "    all         static + stripped (DEFAULT — recommended)"
	@echo "    dynamic     dynamically linked (needs uclibc toolchain)"
	@echo "    debug       -O0 -g -DDEBUG, static, not stripped"
	@echo "    strip       strip existing binary"
	@echo "    clean       remove artefacts"
	@echo ""
	@echo "  Device targets:"
	@echo "    deploy      build + upload + run"
	@echo "    upload      upload existing binary"
	@echo "    run         run binary already on device"
	@echo "    shell       interactive telnet session"
	@echo "    info        print device sys info"
	@echo "    open-ftp    unblock FTP port 21 (download only!)"
	@echo ""
	@echo "  Variables:"
	@echo "    SRC=file.c   source file        (default: hello.c)"
	@echo "    TARGET=name  binary name        (default: SRC stem)"
	@echo "    OPT=N        optimization       (default: 2)"
	@echo "    STATIC=1     static build       (default: 1 — recommended)"
	@echo "    EXTRA=flags  extra CFLAGS"
	@echo "    DEVICE=ip    override device IP"
	@echo "    DUSER=u      override device user"
	@echo "    DPASS=p      override device password"
	@echo "    RUN_ARGS=a   args passed to binary on device"
	@echo ""
	@echo "  Examples:"
	@echo "    make SRC=myapp.c deploy"
	@echo "    make debug SRC=myapp.c"
	@echo "    make DEVICE=<modem-ip> run"
	@echo "    make OPT=s EXTRA='-D NDEBUG' all"
	@echo "    make STATIC=0 dynamic SRC=myapp.c   # dynamic (uclibc toolchain needed)"
	@echo ""
	@echo "  IMPORTANT: H modem uses uClibc 0.9.33.2 — use static builds (STATIC=1)."
	@echo "  IMPORTANT: Big-endian MIPS — use mips-* (NOT mipsel-*) toolchain."
	@echo "  IMPORTANT: FTP PUT prohibited — reboots device via bftpd flash write."
