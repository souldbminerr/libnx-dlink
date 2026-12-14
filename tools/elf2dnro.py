#!/usr/bin/env python3
"""elf2dnro - build a DNRO (Dynamic Nintendo Relocatable Object) from an ELF.
Usage: elf2dnro.py <input.elf> <output.dnro>
"""
import struct
import sys

PAGE = 0x1000
NRO_MAGIC = 0x304F524E
DNRO_TAG = b"DNRO"
DNRO_FLAG = 1 << 31


def align_up(x, a=PAGE):
    return (x + a - 1) & ~(a - 1)


def fail(msg):
    print("elf2dnro: error: %s" % msg, file=sys.stderr)
    sys.exit(1)


def main():
    if len(sys.argv) != 3:
        print(__doc__.strip().splitlines()[-1])
        sys.exit(2)
    elf_path, out_path = sys.argv[1], sys.argv[2]
    with open(elf_path, "rb") as f:
        e = f.read()

    if e[0:4] != b"\x7fELF" or e[4] != 2 or e[5] != 1 or e[6] != 1:
        fail("not a 64-bit little-endian version-1 ELF")
    e_machine, = struct.unpack_from("<H", e, 0x12)
    if e_machine != 0xB7:
        fail("not AArch64 (e_machine=%#x)" % e_machine)
    e_phoff, e_phentsize, e_phnum = struct.unpack_from("<QHH", e, 0x20)[0], struct.unpack_from("<H", e, 0x36)[0], struct.unpack_from("<H", e, 0x38)[0]

    loads = []
    tls = None
    for i in range(e_phnum):
        o = e_phoff + i * e_phentsize
        p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from("<IIQQQQQQ", e, o)
        if p_type == 1:
            loads.append((p_vaddr, p_offset, p_filesz, p_memsz, p_flags))
        elif p_type == 7:
            tls = (p_vaddr, p_filesz, p_memsz, p_align)

    text = ro = rw = None
    for seg in loads:
        vaddr, offset, filesz, memsz, flags = seg
        if flags & 1:
            if text is not None:
                fail("multiple executable segments")
            text = seg
        elif flags & 2:
            if rw is not None:
                fail("multiple writable segments")
            rw = seg
        else:
            if ro is not None:
                fail("multiple read-only segments")
            ro = seg
    if text is None or ro is None or rw is None:
        fail("need RX, R and RW segments (got %d LOADs)" % len(loads))
    if text[0] != 0:
        fail("text segment must start at VA 0 (NRO layout)")
    for name, seg in (("text", text), ("ro", ro), ("rw", rw)):
        if seg[0] % PAGE or seg[1] % PAGE:
            fail("%s segment not page-aligned" % name)

    t_end = align_up(text[2])
    ro_end = align_up(ro[0] + ro[2])
    rw_end = align_up(rw[0] + rw[2])
    bss_size = align_up(rw[0] + rw[3]) - rw_end
    image_size = rw_end

    img = bytearray(image_size)
    for vaddr, offset, filesz, memsz, flags in (text, ro, rw):
        img[vaddr:vaddr + filesz] = e[offset:offset + filesz]

    if img[0x10:0x14] == struct.pack("<I", NRO_MAGIC):
        fail("linked image already contains an NRO header")
    mod_off, = struct.unpack_from("<I", img, 4)
    if img[mod_off:mod_off + 4] != b"MOD0":
        fail("no MOD0 header at mod_offset %#x" % mod_off)

    module_id = bytearray(32)
    e_shoff, = struct.unpack_from("<Q", e, 0x28)
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", e, 0x3A)
    shstr_off = e_shoff + e_shstrndx * e_shentsize
    shstr = e[struct.unpack_from("<Q", e, shstr_off + 24)[0]:]
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_off, sh_size = struct.unpack_from("<IIQQQQ", e, o)[:6]
        if sh_type != 7:  # SHT_NOTE
            continue
        end = shstr.find(bytes([0]), sh_name)
        if shstr[sh_name:end] != b".note.gnu.build-id":
            continue
        n_off = sh_off
        while n_off + 12 <= sh_off + sh_size:
            namesz, descsz, ntype = struct.unpack_from("<III", e, n_off)
            name = e[n_off + 12:n_off + 12 + namesz].rstrip(bytes([0]))
            desc = e[n_off + 12 + ((namesz + 3) & ~3):][:descsz]
            if ntype == 3 and name == b"GNU" and descsz > 0:
                module_id[:min(descsz, 32)] = desc[:32]
                break
            n_off += 12 + ((namesz + 3) & ~3) + ((descsz + 3) & ~3)
        break

    # Only modules using __tls_get_addr need a template
    tls_relocs = set()
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        sh_type, = struct.unpack_from("<I", e, o + 4)
        sh_off, sh_size = struct.unpack_from("<QQ", e, o + 24)
        if sh_type != 4:  # SHT_RELA
            continue
        for r_off in range(sh_off, sh_off + sh_size, 24):
            r_type = struct.unpack_from("<Q", e, r_off + 8)[0] & 0xFFFFFFFF
            if r_type in (1028, 1029, 1030, 1031):
                tls_relocs.add(r_type)
    if tls_relocs & {1030, 1031}:
        fail("TLS relocations TPREL64/TLSDESC are unsupported. Please build with -fPIC -mtls-dialect=trad")
    if not tls_relocs:
        tls = None
    elif tls is None:
        tdata = tbss = None
        for i in range(e_shnum):
            o = e_shoff + i * e_shentsize
            sh_type, sh_flags, sh_addr, sh_off, sh_size = struct.unpack_from("<IQQQQ", e, o + 4)
            sh_align, = struct.unpack_from("<Q", e, o + 48)
            if not sh_flags & 0x400:  # SHF_TLS
                continue
            if sh_type == 1:
                tdata = (sh_addr, sh_size, sh_align)
            elif sh_type == 8:
                tbss = (sh_addr, sh_size, sh_align)
        if tdata or tbss:
            start = min(x[0] for x in (tdata, tbss) if x)
            end = max(x[0] + x[1] for x in (tdata, tbss) if x)
            align = max(x[2] for x in (tdata, tbss) if x)
            tls = (start, tdata[1] if tdata else 0, end - start, align)

    hdr = bytearray(0x80)
    struct.pack_into("<I", hdr, 0x00, NRO_MAGIC)
    struct.pack_into("<I", hdr, 0x08, image_size)
    struct.pack_into("<I", hdr, 0x0C, DNRO_FLAG)
    struct.pack_into("<II", hdr, 0x10, text[0], t_end - text[0])
    struct.pack_into("<II", hdr, 0x18, ro[0], ro_end - ro[0])
    struct.pack_into("<II", hdr, 0x20, rw[0], rw_end - rw[0])
    struct.pack_into("<I", hdr, 0x28, bss_size)
    hdr[0x2C:0x30] = DNRO_TAG
    hdr[0x40:0x60] = module_id
    img[0x10:0x90] = hdr

    out = bytes(img)
    if tls is not None:
        t_vaddr, t_filesz, t_memsz, t_align = tls
        if not (rw[0] <= t_vaddr and t_vaddr + t_filesz <= rw[0] + rw[2]):
            fail("TLS initialisation image must lie in the RW segment")
        if t_align == 0 or t_align & (t_align - 1) or t_align > PAGE:
            fail("unsupported TLS alignment %#x" % t_align)
        out += struct.pack("<4sIIIII", b"DTLS", 1, t_vaddr, t_filesz, t_memsz, t_align)

    with open(out_path, "wb") as f:
        f.write(out)
    print("elf2dnro: %s: image %#x, bss %#x%s" % (
        out_path, image_size, bss_size,
        ", tls %#x/%#x" % (tls[1], tls[2]) if tls else ""))


main()
