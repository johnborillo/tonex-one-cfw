"""The guided installer (deskkit/tonex_nam_installer.py): finding IK's files, the bundled firmware
checks, the pedal's original sector, boot sectors made on the user's PC, the exe's `-m` stand-in,
and a whole install against fake tools (dry run first, then the real run, with the right files)."""
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
sys.modules.setdefault('serial', types.ModuleType('serial'))
import sel_image  # noqa: E402
import tonex_nam_installer as inst  # noqa: E402
import flash_install  # noqa: E402

SEL_CODE = struct.pack('<2I', 0x20280000, sel_image.SECTOR_ADDR + sel_image.SEL_OFF + 0x41) + bytes(200)


def fake_stock():
    """A stand-in for IK's boot sector: IVT, boot data, DCD bytes, the rest erased."""
    s = bytearray(b'\xff' * 0x1000)
    struct.pack_into('<6I', s, 0, 0x412000D1, 0x60002000 + 0x401, 0, 0x60001030, 0x60001020, 0x60001000)
    struct.pack_into('<2I', s, 0x20, 0x60000000, 0x1000000)
    s[0x30:0x468] = bytes((i * 7) & 0xFF for i in range(0x438))
    return bytes(s)


def firmware(d, tamper=False):
    files = {'nam_elf': ('nam-x.elf', b'ELF' * 100), 'nam_image': ('nam-x.bin', b'IMG' * 100),
             'selector': ('selector-flash.bin', SEL_CODE)}
    m = {'version': 'test-1'}
    for k, (name, data) in files.items():
        (d / name).write_bytes(data)
        m[k] = {'file': name, 'sha256': hashlib.sha256(data).hexdigest()}
    if tamper:
        (d / 'nam-x.bin').write_bytes(b'changed')
    (d / 'manifest.json').write_text(json.dumps(m))
    return m


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_ik_needs_both_files(self):
        a, b = self.d / 'a', self.d / 'b'
        a.mkdir(); b.mkdir()
        (a / inst.FLASHLOADER).write_bytes(b'x')
        (b / inst.FLASHLOADER).write_bytes(b'x'); (b / inst.IK_IMAGE).write_bytes(b'y')
        self.assertEqual(inst.find_ik([a, b]), b)
        self.assertIsNone(inst.find_ik([a]))
        with mock.patch.dict(os.environ, {'TONEX_IK_DIR': str(b), 'ProgramFiles': r'C:\Program Files'}):
            c = inst.ik_candidates()
        self.assertEqual(c[0], b)
        self.assertIn(Path(r'C:\Program Files') / 'IK Multimedia' / 'TONEX' / 'Firmware', c)

    def test_fcfb_is_the_first_512_bytes(self):
        img = b'FCFB' + bytes(range(256)) * 4
        self.assertEqual(inst.fcfb_from_ik_image(img), img[:512])
        with self.assertRaises(inst.Stop):
            inst.fcfb_from_ik_image(b'NOPE' + bytes(600))

    def test_bundled_firmware_is_checked(self):
        self.assertEqual(inst.load_firmware(self.d if firmware(self.d) else None)['version'], 'test-1')
        with self.assertRaises(inst.Stop):
            inst.load_firmware(self.d if firmware(self.d, tamper=True) else None)


class Sectors(unittest.TestCase):
    def test_nam_sector_keeps_ik_header_and_points_at_selector(self):
        stock = fake_stock()
        for mode in (0, 1):
            s = sel_image.nam_sector(stock, SEL_CODE, mode)
            self.assertEqual(sel_image.nam_sector_problems(s, stock), [])
            self.assertEqual(sel_image.parse_cfg(s)['default_mode'], mode)
            self.assertEqual(s[8:0x468], stock[8:0x468])
        with self.assertRaises(ValueError):
            sel_image.nam_sector(stock, SEL_CODE, 2)
        with self.assertRaises(ValueError):
            sel_image.nam_sector(stock, b'\0' * 64, 1)          # not our selector's vectors

    def test_classify(self):
        stock = fake_stock()
        nam = sel_image.nam_sector(stock, SEL_CODE, 1)
        with mock.patch.object(flash_install, 'STOCK_SECTOR_SHA', hashlib.sha256(stock).hexdigest()[:8]):
            self.assertEqual(inst.classify_sector(stock, True), 'stock')
            self.assertEqual(inst.classify_sector(nam, True), 'nam')
            self.assertEqual(inst.classify_sector(b'\xff' * 0x1000, True), 'unknown')
            self.assertEqual(inst.classify_sector(stock, False), 'unknown')      # flash settings differ

    def test_reproduces_the_installed_sectors(self):
        # your own read-only flash backup (git-ignored backups/, or TONEX_BACKUP)
        backup = Path(os.environ.get('TONEX_BACKUP', ROOT / 'backups/flash-readonly-20261130.bin'))
        code = ROOT / 'fw/boot_selector/_build/selector-flash.bin'
        if not (backup.exists() and code.exists()):
            self.skipTest('needs the developer backup and a built selector')
        stock = backup.read_bytes()[0x1000:0x2000]
        got = {m: hashlib.sha256(sel_image.nam_sector(stock, code.read_bytes(), m)).hexdigest()[:16] for m in (0, 1)}
        self.assertEqual(got, {1: 'aba9306660138b33', 0: '122e46d98fe59798'})      # on the pedal since G6


class Dispatch(unittest.TestCase):
    def test_dash_m_runs_a_module(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / 'probe_mod.py').write_text(
                'import sys, pathlib\nif __name__ == "__main__":\n'
                '    pathlib.Path(sys.argv[1]).write_text(" ".join(sys.argv))\n')
            out = Path(t) / 'out.txt'
            argv, path = sys.argv, list(sys.path)
            sys.path.insert(0, t)
            try:
                self.assertEqual(inst.dispatch(['-m', 'probe_mod', str(out), '--flag']), 0)
            finally:
                sys.argv, sys.path[:] = argv, path
            self.assertTrue(out.read_text().endswith(f'probe_mod.py {out} --flag'))   # argv[0] = the module file, as with python -m
        self.assertIsNone(inst.dispatch(['--kit', 'x']))

    def test_flash_install_passthrough(self):
        with mock.patch.object(flash_install, 'main') as m:
            self.assertEqual(inst.dispatch(['flash-install', '--dry-run']), 0)
        m.assert_called_once_with(['--dry-run'])

    def test_frozen_exe_runs_its_own_sdphost(self):
        import desk_load
        with mock.patch.object(desk_load.shutil, 'which', return_value=r'C:\Python\Scripts\sdphost.exe'):
            self.assertEqual(desk_load.sdphost(), [r'C:\Python\Scripts\sdphost.exe'])
            with mock.patch.object(sys, 'frozen', True, create=True):
                self.assertEqual(desk_load.sdphost(), [sys.executable, '-m', 'spsdk.apps.sdphost'])


class NoKeyboard(unittest.TestCase):
    """Input that has ended (a closed or piped console) must stop the wizard, never spin."""

    def test_app_open_and_no_input_stops(self):
        with mock.patch.object(inst, 'open_apps', return_value=[('TONEX.exe', "IK's TONEX app")]), \
                mock.patch('builtins.input', side_effect=EOFError), mock.patch('sys.stdout', io.StringIO()) as out:
            with self.assertRaisesRegex(inst.Stop, "IK's TONEX app is still open"):
                inst.wait_app_closed()
        self.assertIn("IK's TONEX app is open. Close it", out.getvalue())

    def test_waits_until_every_pedal_app_is_closed(self):
        both = [('tonex-nam-app.exe', 'the ToneX NAM app'), ('TONEX.exe', "IK's TONEX app")]
        with mock.patch.object(inst, 'open_apps', side_effect=[both, both[1:], []]), \
                mock.patch('builtins.input', return_value=''), mock.patch('sys.stdout', io.StringIO()) as out:
            inst.wait_app_closed()
        self.assertIn("the ToneX NAM app and IK's TONEX app are open. Close them", out.getvalue())

    def test_open_apps_reads_tasklist(self):
        csv = ('"System Idle Process","0","Services","0","8 K"\n"TONEX.exe","4242","Console","1","300,000 K"\n'
               '"tonex-nam-app.exe","77","Console","1","90,000 K"\n')
        with mock.patch.object(inst.os, 'name', 'nt'), \
                mock.patch.object(inst.subprocess, 'run', return_value=mock.Mock(stdout=csv)):
            self.assertEqual([n for _, n in inst.open_apps()], ['the ToneX NAM app', "IK's TONEX app"])

    def test_no_pedal_and_no_input_stops(self):
        with mock.patch.object(inst, 'pedal_state', return_value=None), \
                mock.patch('builtins.input', side_effect=EOFError), mock.patch('sys.stdout', io.StringIO()):
            with self.assertRaisesRegex(inst.Stop, 'No ToneX One'):
                inst.wait_pedal(quiet_s=0)


class EndTry(unittest.TestCase):
    """After "Try it first" the RAM NAM is left with a plain reset, never the one-shot "ToneX next"
    request: on a stock pedal nothing clears that flag, so the first boot after the install was ToneX
    (seen on the pedal 2026-12-03, SNVS state 0x5e1c0120 before the install)."""

    def test_plain_reset_not_tonex_next(self):
        sent = []

        class FakeSerial:
            def __init__(self, *a, **k):
                self.dtr = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, b):
                sent.append(b)

        ports = iter(['COM4', 'COM4', None])
        fake_dl = mock.MagicMock(port_for=lambda vid: next(ports, None) if vid == 0xcafe else None)
        with mock.patch.dict(sys.modules, {'desk_load': fake_dl, 'serial': mock.MagicMock(Serial=FakeSerial)}), \
                mock.patch.object(inst, 'wait_pedal', return_value='tonex') as wp, \
                mock.patch.object(inst.time, 'sleep'):
            inst.end_try()
        self.assertEqual(sent, [b'!O0!q'])
        self.assertNotIn(b'BTT', b''.join(sent))
        wp.assert_called_once()

    def test_nothing_running_from_ram(self):
        fake_dl = mock.MagicMock(port_for=lambda vid: None)
        with mock.patch.dict(sys.modules, {'desk_load': fake_dl}), mock.patch.object(inst, 'wait_pedal') as wp:
            inst.end_try()
        wp.assert_not_called()


class Logging(unittest.TestCase):
    def test_tool_chatter_goes_to_the_log(self):
        def chatty(argv):
            print('json step')
            print('Note: memoryId is not required', file=sys.stderr)
        with tempfile.TemporaryDirectory() as t, mock.patch('sys.stdout', io.StringIO()) as out, \
                mock.patch('sys.stderr', io.StringIO()) as err:
            log = Path(t) / 'logs' / 'x.log'
            inst.run_tool(chatty, [], log)
            self.assertEqual((out.getvalue(), err.getvalue()), ('', ''))
            self.assertIn('memoryId', log.read_text())


class WholeInstall(unittest.TestCase):
    """First install on a stock pedal, every pedal-facing call faked."""

    def test_backup_then_dry_run_then_install(self):
        stock = fake_stock()
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            kit, fw, ik = t / 'kit', t / 'fw', t / 'ik'
            fw.mkdir(); ik.mkdir()
            firmware(fw)
            fcfb = b'FCFB' + bytes(508)
            (ik / inst.FLASHLOADER).write_bytes(b'loader')
            (ik / inst.IK_IMAGE).write_bytes(fcfb + bytes(1000))
            dump = bytearray(b'\xff' * 0x3000)
            dump[:512] = fcfb
            dump[0x1000:0x2000] = stock

            def fake_dump(flashloader, fcfb_path, out, registers=True, progress=print):
                Path(out).write_bytes(bytes(dump))
                return {}

            calls = []
            fake_fi = mock.MagicMock(STOCK_SECTOR_SHA=hashlib.sha256(stock).hexdigest()[:8],
                                     main=lambda argv: calls.append(argv))
            fake_dl = mock.MagicMock(port_for=lambda vid: 'COM4' if vid == 0xcafe else None)
            answers = iter(['n', 'y'])                       # don't try first; do install
            with mock.patch.dict(sys.modules, {'flash_install': fake_fi, 'desk_load': fake_dl,
                                               'flash_readonly': mock.MagicMock(dump=fake_dump)}), \
                    mock.patch.object(inst, 'ik_candidates', return_value=[ik]), \
                    mock.patch.object(inst, 'wait_pedal', return_value='tonex'), \
                    mock.patch.object(inst, 'open_apps', return_value=[]), \
                    mock.patch.object(inst.time, 'sleep'), \
                    mock.patch('builtins.input', lambda *_: next(answers)), \
                    mock.patch('sys.stdout', io.StringIO()) as out:
                inst.do_install(kit, fw)
            self.assertEqual((kit / inst.ORIGINAL).read_bytes(), stock)
            self.assertEqual((kit / 'fcfb.bin').read_bytes(), fcfb)
            self.assertEqual(sel_image.parse_cfg((kit / inst.NAM_DEFAULT).read_bytes())['default_mode'], 1)
            self.assertEqual(len(calls), 2)
            self.assertIn('--dry-run', calls[0])
            self.assertNotIn('--dry-run', calls[1])
            for argv in calls:
                self.assertEqual(argv[argv.index('--image-a') + 1], str(kit / 'nam-x.bin'))
                self.assertEqual(argv[argv.index('--boot-sector') + 1], str(kit / inst.NAM_DEFAULT))
                self.assertEqual(argv[argv.index('--stock-sector') + 1], str(kit / inst.ORIGINAL))
            self.assertIn('Done!', out.getvalue())

    def test_unknown_pedal_stops_before_writing(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            kit, fw, ik = t / 'kit', t / 'fw', t / 'ik'
            fw.mkdir(); ik.mkdir()
            firmware(fw)
            fcfb = b'FCFB' + bytes(508)
            (ik / inst.FLASHLOADER).write_bytes(b'loader')
            (ik / inst.IK_IMAGE).write_bytes(fcfb + bytes(1000))
            dump = bytearray(b'\xff' * 0x3000)
            dump[:512] = fcfb                                    # sector at 0x1000 is not IK's known one

            def fake_dump(flashloader, fcfb_path, out, registers=True, progress=print):
                Path(out).write_bytes(bytes(dump))

            fake_fi = mock.MagicMock(STOCK_SECTOR_SHA='00000000')
            with mock.patch.dict(sys.modules, {'flash_install': fake_fi, 'flash_readonly': mock.MagicMock(dump=fake_dump)}), \
                    mock.patch.object(inst, 'ik_candidates', return_value=[ik]), \
                    mock.patch.object(inst, 'wait_pedal', return_value='tonex'), \
                    mock.patch.object(inst, 'open_apps', return_value=[]), \
                    mock.patch('sys.stdout', io.StringIO()):
                with self.assertRaisesRegex(inst.Stop, 'Nothing was written'):
                    inst.do_install(kit, fw)
            fake_fi.main.assert_not_called()
            self.assertFalse((kit / inst.ORIGINAL).exists())


if __name__ == '__main__':
    unittest.main()
