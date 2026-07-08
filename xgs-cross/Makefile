# ─────────────────────────────────────────────────────────────────────────────
#  XGS Cross-Compile Makefile
#  Target: VNPT XSW240-N (050-XGS) · aarch64-linux-gnu · glibc 2.32
#
#  Quick start:
#    make              # build (dynamic, stripped)
#    make static       # build static binary
#    make debug        # build with debug symbols
#    make deploy       # build + upload + run on device
#    make run          # upload + run existing binary
#    make upload       # upload only
#    make shell        # interactive telnet shell
#    make info         # device info
#    make clean        # remove build artefacts
#
#  Override any variable on the command line:
#    make TARGET=myapp
#    make SRC=myapp.c static
#    make DEVICE=192.168.1.1 deploy
#    make OPT=0 DEBUG=1
# ─────────────────────────────────────────────────────────────────────────────

# ── Source & output ───────────────────────────────────────────────────────────
SRC    ?= hello.c
TARGET ?= $(basename $(SRC))

# ── Toolchain ─────────────────────────────────────────────────────────────────
CC     := aarch64-linux-gnu-gcc
STRIP  := aarch64-linux-gnu-strip
PYTHON := python3

# ── Architecture / target ─────────────────────────────────────────────────────
# +crc: enables hardware CRC32 instructions (__crc32b/w/d intrinsics from arm_acle.h).
# -mcpu=cortex-a53: A53 pipeline scheduling (dual-issue in-order, A53 latency table).
# -fomit-frame-pointer: frees x29; safe for non-debug builds.
# -fno-strict-aliasing: prevents broken opts on type-punning (network/modem code).
ARCH_FLAGS := -march=armv8-a+crc -mcpu=cortex-a53 \
              -fomit-frame-pointer -fno-strict-aliasing

# ── Optimization (default O2; override with OPT=0 / OPT=s / etc.) ────────────
OPT    ?= 2

# ── Warnings ──────────────────────────────────────────────────────────────────
WARN   := -Wall

# ── Extra user flags (e.g. make EXTRA="-D DEBUG=1 -l m") ─────────────────────
EXTRA  ?=

# ── Assembled CFLAGS ──────────────────────────────────────────────────────────
CFLAGS := $(ARCH_FLAGS) -O$(OPT) $(WARN) $(EXTRA)

# ── Device (device args forwarded to xgs_build.py) ───────────────────────────
# Set DEVICE to override host, e.g.:  make DEVICE=192.168.1.1 deploy
ifdef DEVICE
  DEVICE_FLAG := -H $(DEVICE)
endif
ifdef DUSER
  DEVICE_FLAG += -U $(DUSER)
endif
ifdef DPASS
  DEVICE_FLAG += -P $(DPASS)
endif

# ── xgs_build.py wrapper ──────────────────────────────────────────────────────
XGS := $(PYTHON) xgs_build.py $(DEVICE_FLAG)

# ─────────────────────────────────────────────────────────────────────────────
#  Targets
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: all static debug clean strip deploy upload run shell info open-ftp help

## Default: dynamic, stripped release build
all: $(TARGET)

$(TARGET): $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	$(STRIP) $@
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  dynamic)"
	@file $@

## Static build — fully self-contained, no runtime glibc needed
static: CFLAGS += -static
static: $(TARGET)_static
$(TARGET)_static: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	$(STRIP) $@
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  static)"
	@file $@

## Debug build — symbols, no optimisation, no strip
debug: $(TARGET)_debug
$(TARGET)_debug: CFLAGS := $(ARCH_FLAGS) -O0 -Wall -Wextra -g -DDEBUG
$(TARGET)_debug: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	@echo ""
	@echo "  Built:  $@  (debug, not stripped)"
	@file $@

## Explicitly strip an existing binary in place
strip: $(TARGET)
	$(STRIP) $(TARGET)
	@echo "Stripped: $(TARGET)"

## Upload binary to device + run it
deploy: $(TARGET)
	$(XGS) deploy $(SRC) -o $(TARGET) $(if $(filter 1,$(STATIC)),-s) \
	  $(if $(filter 1,$(DEBUG)),-g -O0) \
	  $(if $(EXTRA),--extra-flags "$(EXTRA)")

## Upload only (no run)
upload: $(TARGET)
	$(XGS) upload ./$(TARGET)

## Run existing binary that is already on device
run:
	$(XGS) run $(TARGET) $(if $(RUN_ARGS),--run-args "$(RUN_ARGS)")

## Interactive telnet shell
shell:
	$(XGS) shell

## Device info (uname, cpu, mem, …)
info:
	$(XGS) info

## Unblock FTP port 21 (bftpd, only needed if using direct FTP)
open-ftp:
	$(XGS) open-ftp

## Remove all build artefacts
clean:
	rm -f $(TARGET) $(TARGET)_static $(TARGET)_debug *.o

## Show this help
help:
	@echo ""
	@echo "  XGS Cross-Compile Makefile"
	@echo "  Target: aarch64 · glibc 2.32 · Linux 5.4.55"
	@echo ""
	@echo "  make [TARGET=app] [SRC=app.c] [OPT=2] [EXTRA=flags]"
	@echo ""
	@echo "  Build targets:"
	@echo "    all         dynamic + stripped (default)"
	@echo "    static      statically linked"
	@echo "    debug       -O0 -g -DDEBUG, not stripped"
	@echo "    strip       strip existing binary"
	@echo "    clean       remove artefacts"
	@echo ""
	@echo "  Device targets:"
	@echo "    deploy      build + upload + run"
	@echo "    upload      upload existing binary"
	@echo "    run         run binary already on device"
	@echo "    shell       interactive telnet session"
	@echo "    info        print device sys info"
	@echo "    open-ftp    unblock FTP port 21 in iptables"
	@echo ""
	@echo "  Variables:"
	@echo "    SRC=file.c   source file          (default: hello.c)"
	@echo "    TARGET=name  binary name           (default: SRC stem)"
	@echo "    OPT=N        optimisation level    (default: 2)"
	@echo "    EXTRA=flags  extra CFLAGS"
	@echo "    DEVICE=host  override device host"
	@echo "    DUSER=u      override device user"
	@echo "    DPASS=p      override device password"
	@echo "    RUN_ARGS=a   args passed to binary on device"
	@echo ""
	@echo "  Examples:"
	@echo "    make SRC=sensor.c TARGET=sensor deploy"
	@echo "    make debug SRC=myapp.c"
	@echo "    make DEVICE=192.168.1.1 run"
	@echo "    make OPT=s EXTRA='-l m' all"
