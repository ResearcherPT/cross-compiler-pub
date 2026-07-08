# ─────────────────────────────────────────────────────────────────────────────
#  NS Cross-Compile Makefile
#  Target: VNPT 040-NS · arm-linux-gnueabi · soft-float ABI · glibc 2.22
#  CPU:    ARM Cortex-A53 AArch32 (armv7l) · MediaTek ECONET · dual-core
#          (uname reports armv7l; underlying silicon is A53, part 0xD03)
#
#  Quick start:
#    make              # build (dynamic, stripped)
#    make static       # build static binary
#    make debug        # build with debug symbols
#    make deploy       # build + upload + run on device
#    make run          # run binary already on device
#    make upload       # upload only
#    make shell        # interactive SSH shell
#    make info         # device info
#    make clean        # remove build artefacts
#
#  Override any variable on the command line:
#    make TARGET=myapp
#    make SRC=myapp.c static
#    make DEVICE=<modem-ip> deploy
#    make OPT=0 DEBUG=1
#
#  IMPORTANT — float ABI:
#    Use arm-linux-gnueabi (soft-float, ld-linux.so.3 linker).
#    Do NOT use arm-linux-gnueabihf — it produces SIGILL on this device.
# ─────────────────────────────────────────────────────────────────────────────

# ── Source & output ───────────────────────────────────────────────────────────
SRC    ?= test.c
TARGET ?= $(basename $(SRC))

# ── Toolchain (arm-linux-gnueabi, NOT gnueabihf) ──────────────────────────────
CC     := arm-linux-gnueabi-gcc
STRIP  := arm-linux-gnueabi-strip
PYTHON := python3

# ── Architecture & ABI ────────────────────────────────────────────────────────
# ARMv7-A + FULL SOFTWARE FLOAT (no VFP hardware on NS device!).
# Kernel 4.4.115 on NS does NOT have CONFIG_VFP enabled — VFP features absent from
# /proc/cpuinfo (no vfp/neon/vfpv4 in CPU Features). Any VFP instruction → SIGILL.
# Device e_flags = 0x05000202 = EF_ARM_ABI_FLOAT_SOFT: soft-float calling convention.
# -mfloat-abi=soft: generates libgcc software-float calls (no VFP instructions).
# -mtune=cortex-a53: A53 integer pipeline scheduling (no VFP impact).
# -fomit-frame-pointer: frees r11; safe for non-debug builds.
# -fno-strict-aliasing: prevents broken optimizations on type-punning code.
ARCH_FLAGS := -march=armv7-a -mtune=cortex-a53 -mfloat-abi=soft \
              -fomit-frame-pointer -fno-strict-aliasing

# ── Optimization (default O2) ─────────────────────────────────────────────────
OPT    ?= 2

# ── Warnings ──────────────────────────────────────────────────────────────────
WARN   := -Wall

# ── Extra user flags ──────────────────────────────────────────────────────────
EXTRA  ?=

# ── Assembled CFLAGS ──────────────────────────────────────────────────────────
CFLAGS := $(ARCH_FLAGS) -O$(OPT) $(WARN) $(EXTRA)

# ── Device flags forwarded to ns_build.py ────────────────────────────────────
ifdef DEVICE
  DEVICE_FLAG := -H $(DEVICE)
endif
ifdef DUSER
  DEVICE_FLAG += -U $(DUSER)
endif
ifdef DPASS
  DEVICE_FLAG += -P $(DPASS)
endif

# ── ns_build.py wrapper ───────────────────────────────────────────────────────
NS := $(PYTHON) ns_build.py $(DEVICE_FLAG)

# ─────────────────────────────────────────────────────────────────────────────
#  Targets
# ─────────────────────────────────────────────────────────────────────────────

.PHONY: all static debug clean strip deploy upload run shell info help

## Default: dynamic, stripped release build
all: $(TARGET)

$(TARGET): $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	$(STRIP) $@
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  dynamic)"
	@file $@ 2>/dev/null || true

## Static build — fully self-contained, no glibc dependency
static: CFLAGS += -static
static: $(TARGET)_static
$(TARGET)_static: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	$(STRIP) $@
	@echo ""
	@echo "  Built:  $@  ($$(du -sh $@ | cut -f1)B,  static)"
	@file $@ 2>/dev/null || true

## Debug build — symbols, no optimisation, no strip
debug: $(TARGET)_debug
$(TARGET)_debug: CFLAGS := $(ARCH_FLAGS) -O0 -Wall -Wextra -g -DDEBUG
$(TARGET)_debug: $(SRC)
	$(CC) $(CFLAGS) -o $@ $<
	@echo ""
	@echo "  Built:  $@  (debug, not stripped)"
	@file $@ 2>/dev/null || true

## Explicitly strip an existing binary in place
strip: $(TARGET)
	$(STRIP) $(TARGET)
	@echo "Stripped: $(TARGET)"

## Build + upload + run on device
deploy: $(TARGET)
	$(NS) deploy $(SRC) -o $(TARGET) $(if $(filter 1,$(STATIC)),-s) \
	  $(if $(filter 1,$(DEBUG)),-g -O0) \
	  $(if $(EXTRA),--extra-flags "$(EXTRA)")

## Upload only (no run)
upload: $(TARGET)
	$(NS) upload ./$(TARGET)

## Run binary already on device
run:
	$(NS) run $(TARGET) $(if $(RUN_ARGS),--run-args "$(RUN_ARGS)")

## Interactive SSH shell
shell:
	$(NS) shell

## Device info (uname, cpu, mem, …)
info:
	$(NS) info

## Remove all build artefacts
clean:
	rm -f $(TARGET) $(TARGET)_static $(TARGET)_debug *.o

## Show this help
help:
	@echo ""
	@echo "  NS Cross-Compile Makefile"
	@echo "  Target: arm-linux-gnueabi · softfp · glibc 2.22 · Linux 4.4.115"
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
	@echo "    shell       interactive SSH session"
	@echo "    info        print device sys info"
	@echo ""
	@echo "  Variables:"
	@echo "    SRC=file.c   source file          (default: test.c)"
	@echo "    TARGET=name  binary name           (default: SRC stem)"
	@echo "    OPT=N        optimisation level    (default: 2)"
	@echo "    EXTRA=flags  extra CFLAGS"
	@echo "    DEVICE=ip    override device IP"
	@echo "    DUSER=u      override device user"
	@echo "    DPASS=p      override device password"
	@echo "    RUN_ARGS=a   args passed to binary on device"
	@echo ""
	@echo "  IMPORTANT: Use arm-linux-gnueabi (NOT gnueabihf)!"
	@echo "  Device float ABI: soft (-mfloat-abi=soft required; VFP not in kernel)"
