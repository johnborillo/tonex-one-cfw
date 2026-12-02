"""Install-tool guards: write whitelist, NAM boot-sector checks, selector image checks."""
import importlib.util
from pathlib import Path
import struct
import sys
import types
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
sys.modules.setdefault('serial', types.ModuleType('serial'))       # not needed for these checks
import sel_image  # noqa: E402

spec = importlib.util.spec_from_file_location('flash_install', ROOT / 'deskkit' / 'flash_install.py')
fi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fi)

BUILD = ROOT / 'fw/boot_selector/_build'
_BACKUP = ROOT / 'backups/flash-readonly-20261130.bin'   # your own read-only flash backup (git-ignored)
STOCK = _BACKUP.read_bytes()[0x1000:0x2000] if _BACKUP.exists() else None


class Guard(unittest.TestCase):
    def test_whitelist(self):
        ok = [(0x60001000, 0x1000), (0x60FC0000, 0x20000), (0x60FE0000, 0x20000), (0x60FC1000, 0x1000),
              (0x60FFF000, 0x1000), (0x60180000, 0x10000), (0x60184000, 0x4000)]
        bad = [(0x60000000, 0x1000), (0x60000000, 0x2000), (0x60002000, 0x1000), (0x60001000, 0x2000),
               (0x60150000, 0x1000), (0x60130000, 0x1000), (0x60FBF000, 0x2000), (0x60FC0800, 0x1000),
               (0x60FC0000, 0x40000 + 0x1000), (0x60FE0000, 0x21000), (0x61000000, 0x1000),
               (0x60001000, 0), (0x60FC0000, 0x800), (0x20000000, 0x1000),
               (0x6017F000, 0x2000), (0x60180000, 0x11000), (0x60190000, 0x1000), (0x60160000, 0x1000)]
        for addr, n in ok:
            self.assertTrue(fi.allowed(addr, n), hex(addr))
        for addr, n in bad:
            self.assertFalse(fi.allowed(addr, n), (hex(addr), hex(n)))

    def test_slot_boundary_between_a_and_b(self):
        self.assertFalse(fi.allowed(0x60FDF000, 0x2000))      # straddles A/B: refused


class Mismatch(unittest.TestCase):
    def test_only_unstable_ik_sectors_tolerated(self):
        self.assertTrue(fi.ik_unstable_ok(0x140000))
        for off in (0x0, 0x1000, 0x2000, 0x13F000, 0x150000, 0x160000, 0x180000, 0xFC0000, 0xFE0000):
            self.assertFalse(fi.ik_unstable_ok(off), hex(off))
        flaky = {0x140000: [b'a', b'b', b'a']}
        self.assertEqual(fi.classify_mismatch([0x140000], flaky)['real_changes'], [])
        stable = {0x140000: [b'a', b'a', b'a']}                     # stable difference = real change
        self.assertEqual(fi.classify_mismatch([0x140000], stable)['real_changes'], ['0x140000'])
        self.assertEqual(fi.classify_mismatch([0x150000], {})['real_changes'], ['0x150000'])
        self.assertEqual(fi.classify_mismatch([0x2000, 0x140000], flaky)['real_changes'], ['0x2000'])


class Sector(unittest.TestCase):
    def setUp(self):
        if STOCK is None or not (BUILD / 'boot-sector-nam-tonex-default.bin').exists():
            self.skipTest('needs a local flash backup (backups/) and built boot sectors (tools/build_selector.py)')

    def sector(self, name):
        return bytearray((BUILD / f'boot-sector-nam-{name}.bin').read_bytes())

    def test_built_sectors_accepted(self):
        for name in ('tonex-default', 'nam-default'):
            self.assertEqual(sel_image.nam_sector_problems(bytes(self.sector(name)), STOCK), [])

    def test_corruptions_refused(self):
        def reseal(s):
            s[0xF3C:0xF40] = struct.pack('<I', zlib.crc32(bytes(s[0xF00:0xF3C])))
        cases = []
        s = self.sector('tonex-default'); s[0x40] ^= 1; cases.append(('DCD byte', s))
        s = self.sector('tonex-default'); s[0x0] ^= 1; cases.append(('IVT header', s))
        s = self.sector('tonex-default'); s[0x400] = 0; cases.append(('gap not erased', s))
        s = self.sector('tonex-default'); s[0x504] ^= 2; cases.append(('reset vector', s))
        s = self.sector('tonex-default'); s[0xF04] = 2; cases.append(('config CRC', s))
        s = self.sector('tonex-default'); struct.pack_into('<I', s, 0xF1C, 0x60003000); reseal(s); cases.append(('tonex vectors', s))
        s = self.sector('tonex-default'); struct.pack_into('<I', s, 0xF0C, 0x60200000); reseal(s); cases.append(('slot A in presets', s))
        s = self.sector('tonex-default'); struct.pack_into('<I', s, 0xF20, 0xFFFFFFFF); reseal(s); cases.append(('bank map', s))
        s = self.sector('tonex-default'); struct.pack_into('<I', s, 4, 0x60002000); cases.append(('entry not selector', s))
        for name, s in cases:
            self.assertTrue(sel_image.nam_sector_problems(bytes(s), STOCK), name)
        self.assertTrue(sel_image.nam_sector_problems(STOCK, STOCK))


class Image(unittest.TestCase):
    def test_pack_and_validate(self):
        payload = struct.pack('<2I', 0x20020000, 0x20000401) + bytes(range(256)) * 200
        img = bytearray(sel_image.pack(payload))
        cfg = dict(load_addr=0x20000000, slot_len=0x20000)
        self.assertTrue(sel_image.image_valid(bytes(img), cfg))
        img[100] ^= 1
        self.assertFalse(sel_image.image_valid(bytes(img), cfg))
        self.assertFalse(sel_image.image_valid(b'\xff' * 0x20000, cfg))
        with self.assertRaises(ValueError):
            sel_image.pack(b'\0' * 0x20000)


if __name__ == '__main__':
    unittest.main()
