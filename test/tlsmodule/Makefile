# TLS test module
ifeq ($(strip $(DEVKITPRO)),)
$(error "Please set DEVKITPRO in your environment. export DEVKITPRO=<path to>/devkitpro")
endif

BIN  := $(DEVKITPRO)/devkitA64/bin/aarch64-none-elf-
ARCH := -march=armv8-a+crc+crypto -mtune=cortex-a57 -mtp=soft -fPIC -mtls-dialect=trad
OUT  := dlink_tlsmod

all: $(OUT).dnro

$(OUT).elf: source/mod.c source/crt0.s module.exports
	$(BIN)gcc $(ARCH) -O2 -D__SWITCH__ -c source/crt0.s -o crt0.o
	$(BIN)gcc $(ARCH) -O2 -D__SWITCH__ -c source/mod.c -o mod.o
	$(BIN)gcc -specs=../../tools/module.specs $(ARCH) -shared -nodefaultlibs \
		-Wl,-Bsymbolic -Wl,--hash-style=sysv -Wl,--dynamic-list=module.exports \
		-o $@ crt0.o mod.o -lgcc

$(OUT).dnro: $(OUT).elf
	python3 ../../tools/elf2dnro.py $< $@

clean:
	rm -f *.o *.elf *.dnro

.PHONY: all clean
