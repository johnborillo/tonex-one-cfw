"""Python mirror of the boot selector's checks (fw/boot_selector/sel_logic.h).

Used by the install tool to refuse anything the selector would reject, and by
tools/make_nam_image.py to pack images. Kept deliberately identical in meaning to the C.
"""
import struct
import zlib

CFG_MAGIC, IMG_MAGIC = 0x3143534E, 0x494D414E
SECTOR_ADDR, SEL_OFF, CFG_OFF, DCD_END = 0x60001000, 0x500, 0xF00, 0x468
DTCM_MAX, HDR_LEN = 0x40000, 32
CFG_FIELDS = ('magic', 'default_mode', 'max_attempts', 'image_a', 'image_b', 'slot_len',
              'load_addr', 'tonex_vectors', 'flexram_gpr17')


def parse_cfg(sector):
    """Config block of a NAM boot sector -> dict, or None if the selector would reject it."""
    raw = sector[CFG_OFF:CFG_OFF + 64]
    w = struct.unpack('<16I', raw)
    c = dict(zip(CFG_FIELDS, w[:9]))
    ok = (w[0] == CFG_MAGIC and zlib.crc32(raw[:60]) == w[15] and c['default_mode'] <= 1
          and 1 <= c['max_attempts'] <= 15 and HDR_LEN + 8 <= c['slot_len'] <= HDR_LEN + DTCM_MAX
          and not ((c['image_a'] | c['image_b'] | c['load_addr'] | c['tonex_vectors']) & 3))
    return c if ok else None


def image_valid(slot, cfg):
    """True if the selector would boot this slot content (bytes from the slot start)."""
    if len(slot) < HDR_LEN + 8:
        return False
    magic, ver, load, length, pcrc, _, _, hcrc = struct.unpack('<8I', slot[:32])
    if magic != IMG_MAGIC or ver != 1 or zlib.crc32(slot[:28]) != hcrc or load != cfg['load_addr']:
        return False
    if length < 8 or length & 3 or length > cfg['slot_len'] - HDR_LEN or length > DTCM_MAX:
        return False
    if len(slot) < HDR_LEN + length:
        return False
    sp, pc = struct.unpack('<2I', slot[32:40])
    if sp <= load or sp > load + DTCM_MAX or sp & 7:
        return False
    if not pc & 1 or (pc & ~1) < load + 8 or (pc & ~1) >= load + length:
        return False
    return zlib.crc32(slot[32:32 + length]) == pcrc


def pack(image, slot_len=0x20000, load=0x20000000):
    """DTCM image bytes -> slot image (header + payload)."""
    import hashlib
    image = image + b'\0' * (-len(image) % 4)
    if len(image) > slot_len - HDR_LEN:
        raise ValueError(f'image {len(image)} B does not fit a {slot_len:#x} slot')
    build = int.from_bytes(hashlib.sha256(image).digest()[:4], 'little')
    head = struct.pack('<7I', IMG_MAGIC, 1, load, len(image), zlib.crc32(image), 0, build)
    return head + struct.pack('<I', zlib.crc32(head)) + image


IMAGE_A, IMAGE_B, SLOT_LEN, LOAD_ADDR = 0x60FC0000, 0x60FE0000, 0x20000, 0x20000000
IK_VECTORS, GPR17 = 0x60002000, 0xFFFFAAAA


def config_block(default_mode, image_a=IMAGE_A, image_b=IMAGE_B, tonex_vectors=IK_VECTORS, max_attempts=2):
    """The selector's 64-byte config (0 = ToneX by default, 1 = NAM by default), CRC-protected."""
    words = [CFG_MAGIC, default_mode, max_attempts, image_a, image_b, SLOT_LEN, LOAD_ADDR,
             tonex_vectors, GPR17] + [0] * 6
    body = struct.pack('<15I', *words)
    return body + struct.pack('<I', zlib.crc32(body))


def build_sector(ik, code, cfg, entry):
    """IK's IVT + boot data + DCD (bytes 0..0x467, from this pedal's own original sector) with the
    IVT entry pointed at our selector code; selector at 0x500, config at 0xF00, rest erased."""
    s = bytearray(b'\xff' * 0x1000)
    s[:DCD_END] = ik[:DCD_END]
    struct.pack_into('<I', s, 4, entry)
    s[SEL_OFF:SEL_OFF + len(code)] = code
    s[CFG_OFF:CFG_OFF + 64] = cfg
    return bytes(s)


def nam_sector(stock, code, default_mode):
    """The NAM boot sector for flash, made on the user's PC from the pedal's own original sector
    (no IK bytes are shipped) and our selector code (selector-flash.bin). Raises ValueError if the
    result is anything the installer would refuse."""
    if len(stock) != 0x1000 or len(code) > CFG_OFF - SEL_OFF or default_mode not in (0, 1):
        raise ValueError('bad original sector or selector code')
    s = build_sector(stock, code, config_block(default_mode), SECTOR_ADDR + SEL_OFF)
    problems = nam_sector_problems(s, stock)
    if problems:
        raise ValueError('; '.join(problems))
    return s


def nam_sector_problems(sector, stock):
    """Why a NAM boot sector must not be written (empty list = acceptable)."""
    p = []
    if len(sector) != 0x1000:
        return ['not 4096 bytes']
    changed = [i for i in range(DCD_END) if sector[i] != stock[i]]
    if not changed or any(i not in range(4, 8) for i in changed):
        p.append(f'IK header/DCD bytes differ outside the IVT entry word: {changed[:8]}')
    entry = struct.unpack('<I', sector[4:8])[0]
    if entry != SECTOR_ADDR + SEL_OFF:
        p.append(f'IVT entry {entry:#x} != selector {SECTOR_ADDR + SEL_OFF:#x}')
    sp, reset = struct.unpack('<2I', sector[SEL_OFF:SEL_OFF + 8])
    if sp != 0x20280000 or reset != SECTOR_ADDR + SEL_OFF + 0x41:
        p.append(f'selector vectors unexpected: {sp:#x} {reset:#x}')
    if any(b != 0xFF for b in sector[DCD_END:SEL_OFF]):
        p.append('bytes between DCD and selector are not erased')
    cfg = parse_cfg(sector)
    if cfg is None:
        p.append('selector config block invalid')
    elif cfg['tonex_vectors'] != 0x60002000 or cfg['load_addr'] != 0x20000000 or cfg['flexram_gpr17'] != 0xFFFFAAAA:
        p.append('selector config does not target IK (0x60002000) / DTCM / IK bank map')
    elif not all(0x60FC0000 <= a and a + cfg['slot_len'] <= 0x61000000 for a in (cfg['image_a'], cfg['image_b'])):
        p.append('selector image slots outside 0xFC0000-0xFFFFFF')
    return p
