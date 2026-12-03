"""Desktop NAM app (deskkit/nam_app.py) against a simulated runtime-slot pedal."""
import json
import re
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nam_app as app  # noqa: E402
from a2_model import weight_count  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


def a2_capture(name='Test Amp', loudness=-18.0, scale=0.01):
    """Minimal valid A2-Lite WaveNet .nam (deterministic weights)."""
    kernels = [6] * 14 + [15, 15] + [6] * 7
    dil = [1, 3, 7, 17, 41, 101, 239] * 2 + [1, 13] + [1, 3, 7, 17, 41, 101, 239]
    layer = {'input_size': 1, 'condition_size': 1, 'channels': 3, 'bottleneck': 3,
             'kernel_sizes': kernels, 'dilations': dil,
             'activation': [{'type': 'LeakyReLU', 'negative_slope': 0.01}] * 23,
             'gating_mode': ['none'] * 23, 'secondary_activation': [None] * 23,
             'head1x1': {'active': False, 'out_channels': 1, 'groups': 1},
             'layer1x1': {'active': True, 'groups': 1},
             'head': {'out_channels': 1, 'kernel_size': 16, 'bias': True}}
    n = weight_count(3)
    return json.dumps({'version': '0.7.0', 'architecture': 'WaveNet', 'sample_rate': 48000,
                       'metadata': {'name': name, 'loudness': loudness},
                       'config': {'layers': [layer], 'head': None, 'head_scale': 0.01},
                       'weights': [scale * ((i % 7) - 3) for i in range(n)]}).encode()


class FakePedal:
    """Byte-level stand-in for the CFW console (runtime A2 image)."""

    def __init__(self):
        self.out = bytearray()
        self.inbuf = bytearray()
        self.slots = {0: None, 1: None}
        self.staged = {}
        self.muted = True
        self.proc = 'bypass'
        self.mode = 'dry'
        self.rate = 44100
        self.reg04 = 0x22
        self.writes = []
        self.lock = threading.Lock()
        self.frame = None
        self.registry = None          # None = older firmware without the parameter registry
        self.change_counter = None    # None = firmware before the chg= meter extension
        self.ps_seq = 0
        self.pedal_mode = False
        self.ctl = {'on': 1, 'vol': 0, 'drive': 0, 'bass': 0, 'treble': 0, 'frozen': 0}   # master knobs (vol 0.1 dB, rest half-dB)
        self.irs = None               # None = firmware without cab IRs; else {0: payload|None, 1: ...}
        self.ir_staged = None

    # pyserial surface
    @property
    def in_waiting(self):
        return len(self.out)

    def read(self, size):
        with self.lock:
            if not self.out:
                suffix = '' if self.change_counter is None else f' chg={self.change_counter}'
                self._emit('MTR in=040000 l=020000 r=010000 clips=0' + suffix)
            part = bytes(self.out[:size])
            del self.out[:size]
            return part

    def readline(self):
        with self.lock:
            if not self.out:
                suffix = '' if self.change_counter is None else f' chg={self.change_counter}'
                self._emit('MTR in=040000 l=020000 r=010000 clips=0' + suffix)
            i = self.out.find(b'\n')
            line, self.out[:] = bytes(self.out[:i + 1]), self.out[i + 1:]
            return line

    def reset_input_buffer(self):
        with self.lock:
            self.out.clear()

    def close(self):
        pass

    def write(self, data):
        with self.lock:
            self.writes.append(bytes(data))
            self.inbuf += data
            self._process()
        return len(data)

    # simulation
    def _emit(self, line):
        self.out += line.encode() + b'\r\n'

    def _status(self):
        self._emit(f'[a 4x32 sync=1slot FSE=0 bcp=1 txfse=0] frames=1 err rx=0 tx=0 out={"muted" if self.muted else "ON"} route=1 gain=-18dB')
        self._emit('AUDIO fw=clean-start-1 ready=1 i2cerr=0 uptime_ms=1000 cpu_hz=600000000 volume_reg=18 timeout_ms=7200000 clips=0')
        self._emit(f'DSP rate={self.rate} mode={self.mode} src=adc proc={self.proc}+0dB late=0 proc_max=150000 deadline_cycles=400000 guard=0 nam_model=a2ready dac=0')

    def _slot_line(self, i):
        s = self.slots[i]
        body = {'slot': i, 'valid': s is not None, 'active': False, 'flags': 0, 'name': '', 'sha256': '',
                'loudness_milli': 0, 'balance_db': 0, 'crc': '00000000'}
        if s:
            body.update(flags=1, name=s['name'])
        self._emit('A2SLOT ' + json.dumps(body))

    def _process(self):
        while self.inbuf:
            if self.frame and self.frame[0] == 'IR':
                _, slot, length, crc = self.frame
                if len(self.inbuf) < length:
                    return
                payload, self.inbuf[:] = bytes(self.inbuf[:length]), self.inbuf[length:]
                self.frame = None
                verdict = 'ok' if zlib.crc32(payload) == crc else 'crc'
                if verdict == 'ok':
                    import ir_files
                    try:
                        ir_files.decode(payload)
                        self.ir_staged = (slot, payload)
                    except ValueError:
                        verdict = 'metadata'
                self._emit(f'IRUPLOAD slot={"ab"[slot]} {verdict} crc={zlib.crc32(payload):08x}')
                continue
            if self.frame:
                kind, slot, length, crc = self.frame
                if len(self.inbuf) < length:
                    return
                payload, self.inbuf[:] = bytes(self.inbuf[:length]), self.inbuf[length:]
                self.frame = None
                ok = zlib.crc32(payload) == crc
                if ok:
                    self.staged.setdefault(slot, {})[kind] = payload
                self._emit(f'UPLOAD slot={slot} kind={kind} {"ok" if ok else "crc"} crc={zlib.crc32(payload):08x}')
                continue
            if self.inbuf[:1] != b'!':
                self.inbuf[:] = self.inbuf[1:]
                continue
            if self.irs is not None and self.inbuf[1:2] == b'U' and self.inbuf[2:3] in (b'a', b'b'):
                if len(self.inbuf) < 11:
                    return
                slot = b'ab'.index(self.inbuf[2:3])
                length, crc = struct.unpack('<II', self.inbuf[3:11])
                self.inbuf[:] = self.inbuf[11:]
                self.frame = ('IR', slot, length, crc)
                self._emit(f'IRUPLOAD slot={"ab"[slot]} ready crc=00000000')
                continue
            if self.inbuf[1:2] in (b'U', b'u'):
                if len(self.inbuf) < 11:
                    return
                kind, slot = chr(self.inbuf[1]), int(chr(self.inbuf[2]))
                length, crc = struct.unpack('<II', self.inbuf[3:11])
                self.inbuf[:] = self.inbuf[11:]
                self.frame = (kind, slot, length, crc)
                self._emit(f'UPLOAD slot={slot} kind={kind} ready crc={crc:08x}')
                continue
            end = self.inbuf.find(b'!', 1)
            if end < 0:
                end = len(self.inbuf)
            token, self.inbuf[:] = self.inbuf[1:end].decode(), self.inbuf[end:]
            self._command(token)

    def enable_registry(self):
        import pedal_settings as ps
        self.registry = {k: v[3] for k, v in ps.PARAMS.items()}
        self.change_counter = 0

    def _prm(self):
        self._emit('PRM ' + ' '.join(f'{k:02x}={v}' for k, v in sorted(self.registry.items())))

    def _command(self, t):
        if self.registry is not None and t.startswith('#') and len(t) == 7:
            import pedal_settings as ps
            pid, v = int(t[1:3], 16), int(t[3:7], 16)
            v = v - 65536 if v >= 32768 else v
            if ps.valid(pid, v):
                if self.change_counter is not None and self.registry.get(pid) != v:
                    self.change_counter = (self.change_counter + 1) & 0xFFFFFFFF
                self.registry[pid] = v
            self._prm()
            return
        if self.registry is not None and t == 'sPRM':
            self._prm(); return
        if self.registry is not None and t in ('sPSW', 'sPSA', 'sPSF'):
            if t != 'sPSA':
                self.ps_seq += 1
            self._emit(f'PS op={t[-1]} save=0 applied=0 seq={self.ps_seq} bank=12345678 flash=-1/0 ram=0/{self.ps_seq} armed={int(t != "sPSW")}')
            return
        if t == 'sCTS' and self.registry is not None:
            c = self.ctl
            self._emit(f"CTL on={c['on']} layer=0 knobs=1/2/3/4 vol={c['vol']}dB/10 drive={c['drive']} bass={c['bass']} "
                       f"treble={c['treble']} ampA=0/0/0/0 ampB=0/0/0/0 mode=3 bypass=0 fs=0 alt=0 live=1111 frozen={c['frozen']}")
            return
        if t == 'sBTS':
            self._emit(f'SEL st=5e1c0000 ik=00000000 pedal={int(self.pedal_mode)} bank=0 rearms=0'); return
        if t[:2] == 's' + t[1:2] and len(t) == 4 and t[1] in 'EFGH' and self.registry is not None:
            pid = {'E': 0x11, 'F': 0x19, 'G': 0x10, 'H': 0x18}[t[1]]          # amp drive / level (half-dB + 48)
            self.registry[pid] = 5 * (int(t[2:4], 16) - 48)                   # registry: 0.1 dB
        if t in ('sA2S', 'sA2L'):
            self.stereo = t == 'sA2S'
        if t == 'Q' and self.registry is not None:
            self._emit(f'A2 a2_models=2 a2_stereo={int(getattr(self, "stereo", False))} amp_in=0/0 amp_out=0/0')
        if t == 'sULS':
            self._slot_line(0); self._slot_line(1)
            if self.irs is not None:
                import ir_files
                for i in (0, 1):
                    d = ir_files.decode(self.irs[i]) if self.irs[i] else None
                    self._emit('IRSLOT ' + json.dumps({'slot': 'ab'[i], 'valid': bool(d), 'active': False,
                                                       'channels': d['channels'] if d else 0, 'taps': d['taps'] if d else 0,
                                                       'name': d['name'] if d else '', 'crc32': '00000000'}))
        elif self.irs is not None and t[:2] == 'sU' and len(t) == 4 and t[2] in 'ab':
            slot, action = 'ab'.index(t[2]), t[3]
            verdict = 'ok'
            if action == 'A':
                if self.ir_staged and self.ir_staged[0] == slot:
                    self.irs[slot] = self.ir_staged[1]; self.ir_staged = None
                else:
                    verdict = 'not_staged'
            elif action == 'X':
                self.irs[slot] = None
            else:
                verdict = 'action'
            self._emit(f'IRSLOT slot={t[2]} action={action} {verdict}')
        elif t.startswith('sU') and len(t) == 4:
            slot, action = int(t[2]), t[3]
            ok = True
            if action == 'A':
                ok = 'U' in self.staged.get(slot, {})
                if ok:
                    meta = self.staged[slot].get('u', b'\0' * 72)
                    self.slots[slot] = {'name': meta[4:36].rstrip(b'\0').decode() or 'x'}
                    self.staged.pop(slot)
            elif action == 'X':
                self.slots[slot] = None
            elif action in ('S', 'E'):
                ok = self.slots[slot] is not None
            self._emit(f'SLOT slot={slot} action={action} {"ok" if ok else "empty"}')
        elif t in ('O0', 'O1'):
            self.muted = t == 'O0'
            self._status()
        elif t == '~48':
            self.rate, self.mode, self.reg04 = 48000, 'dry', 0x22
            self._status()
        elif t in ('sA2L', 'sA2S'):
            self.proc = 'nam'; self._status()
        elif t == 's+00':
            self.proc = 'bypass'; self._status()
        elif t == 'm1':
            self.mode = 'deferred'; self._status()
        elif t == 'Q':
            regs = [0x37, 0xfd, 0x1c, 0, self.reg04, 0x22] + [0x30] * 4 + [0x22, 0, 0, 0, 0x18, 0xff, 0x18, 0xff, 4, 5, 0x0a]
            self._emit('CODEC ' + ' '.join(f'{r:02x}' for r in regs))
        elif t.startswith('W04'):
            self.reg04 = int(t[3:5], 16)
        self._status() if t in ('sMT1', 'r0') else None


class PureHelpersTest(unittest.TestCase):
    def test_output_mapping(self):
        self.assertEqual(app.output_tokens(0), ['l-18', 'v18'])
        self.assertEqual(app.output_tokens(-40), ['l-18', 'v68'])
        self.assertEqual(app.output_tokens(6), ['l-12', 'v18'])
        self.assertEqual(app.output_tokens(3.2), ['l-12', 'v1e'])      # 3.0 dB = -3 dB DAC
        with self.assertRaises(ValueError):
            app.output_tokens(7)

    def test_master_knobs_line(self):
        s = app.new_state()
        app.apply_line(s, 'CTL on=1 layer=0 knobs=1/2/3/4 vol=-35dB/10 drive=7 bass=-4 treble=24 ampA=0/0/0/0 '
                          'ampB=0/0/0/0 mode=1 bypass=0 fs=0 alt=0 live=1111 frozen=1')
        self.assertEqual(s['master'], {'on': True, 'layer': 0, 'frozen': True, 'volume_db': -3.5,
                                       'drive_db': 3.5, 'bass_db': -2.0, 'treble_db': 12.0})
        app.apply_line(s, 'CTL on=1 layer=1 knobs=0/0/0/0 vol=-1200dB/10 drive=0 bass=0 treble=0 frozen=0')
        self.assertIsNone(s['master']['volume_db'])                     # knob at mute
        app.apply_line(s, 'CTL on=1 layer=0')                           # truncated line: keep what we had
        self.assertIsNone(s['master']['volume_db'])

    def test_trim_and_modes(self):
        self.assertEqual(app.trim_token(0), 'sD30')
        self.assertEqual(app.trim_token(-24), 'sD00')
        self.assertEqual(app.trim_token(24), 'sD60')
        self.assertEqual(app.trim_token(3.5), 'sD37')
        for bad in (24.5, -25, 1.25):
            with self.assertRaises(ValueError):
                app.trim_token(bad)
        self.assertEqual(app.mode_tokens('stereo'), ['sA2S', 'r0', 'm1'])
        self.assertEqual(app.mode_tokens('b')[0], 'sU1S')
        self.assertEqual(app.amp_tokens(0, -24, 24), ['sE00', 'sG60'])
        s = app.new_state()
        app.apply_line(s, 'A2 a2_models=2 a2_stereo=1 cap=L bal=L-0/R-0dB a2_trim=+0.0dB amp_in=7/0 amp_out=-12/3 a2_prewarm_cycles=1')
        self.assertEqual((s['dsp']['amp_in'], s['dsp']['amp_out']), ([3.5, 0.0], [-6.0, 1.5]))

    def test_recommend_gain(self):
        self.assertEqual(app.recommend_gain(-19.4, 0), 12)      # -> about -7.4 dBFS
        self.assertEqual(app.recommend_gain(-10.6, 6), 9)
        self.assertEqual(app.recommend_gain(-3.0, 0), -6 + 3)   # too hot: reduce
        self.assertEqual(app.recommend_gain(-40, 0), 27)        # capped at the datasheet max
        with self.assertRaises(ValueError):                     # idle/noodling is not a calibration
            app.recommend_gain(-50, 0)
        self.assertEqual(app.gain_from_register(0x22), 0)
        self.assertEqual(app.gain_from_register(0x42), 6)

    def test_help_markdown(self):
        html = app.markdown_html('## Title\n\nSome **bold** and `code` <script>x</script>\n\n| A | B |\n|---|---|\n| 1 | **2** |\n\n- one\n- two\n  wrapped\n1. first')
        self.assertIn('<h3>Title</h3>', html)
        self.assertIn('<b>bold</b>', html); self.assertIn('<code>code</code>', html)
        self.assertNotIn('<script>', html); self.assertIn('&lt;script&gt;', html)          # escaped, never executed
        self.assertIn('<table><thead><tr><th>A</th><th>B</th></tr></thead><tbody><tr><td>1</td><td><b>2</b></td></tr>', html)
        self.assertIn('<ul><li>one</li><li>two wrapped</li></ul>', html)
        self.assertIn('<ol><li>first</li></ol>', html)
        real = app.help_html()                                                              # the repository's GESTURES.md
        for words in ('Footswitch', 'ALT button', 'Normal layer', 'Amp layer', 'What gets saved', 'LED guide'):
            self.assertIn(words, real)

    def test_status_parsing(self):
        s = app.new_state()
        self.assertTrue(app.apply_line(s, 'MTR in=400000 l=000000 r=7fffff clips=2'))
        self.assertAlmostEqual(s['meters']['in'], -6.02, places=1)
        self.assertEqual(s['meters']['l'], -120.0)
        app.apply_line(s, 'DSP rate=48000 mode=deferred src=adc proc=nam+0dB late=0 proc_max=200000 deadline_cycles=400000 guard=0 dac=1')
        self.assertEqual((s['dsp']['rate'], s['dsp']['cpu'], s['dsp']['dac']), (48000, 50.0, 1))
        app.apply_line(s, 'A2SLOT {"slot": 1, "valid": true, "name": "X"}')
        self.assertTrue(s['slots'][1]['valid'])
        app.apply_line(s, 'CODEC 37 fd 1c 00 42 22 30 30 30 30 22 00 00 00 18 ff 18 ff 04 05 0a')
        self.assertEqual(s['audio']['input_gain_db'], 6)


class AppWithFakePedalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = app.Library(self.tmp.name)
        self.fake = FakePedal()
        self.pedal = app.Pedal(self.lib, '/nonexistent.elf')
        self.pedal.serial = self.fake
        self.pedal.state['device'] = 'nam'

    def tearDown(self):
        self.pedal.stop.set()
        if self.pedal.thread.is_alive():
            self.pedal.thread.join(2)
        self.tmp.cleanup()

    def test_meter_change_refreshes_without_one_second_poll(self):
        self.fake.enable_registry()
        self.fake.change_counter = 0xFFFFFFFF
        self.pedal._send('sPRM')
        self.pedal._readline()
        while 'chg' not in self.pedal.state['meters']:
            self.pedal._readline()
        self.pedal.refresh_requested = False
        self.pedal.last_prm = time.monotonic()
        self.fake.registry[0x12] = 37
        self.fake.ctl['bass'] = -4
        self.fake.change_counter = 0             # uint32 wrap is a change
        self.pedal.start()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            s = self.pedal.snapshot()
            if s['params'].get('a_bass') == 3.7 and s['master'].get('bass_db') == -2:
                break
            time.sleep(0.005)
        self.assertEqual(s['params']['a_bass'], 3.7)
        self.assertEqual(s['master']['bass_db'], -2)
        # Stable chg => no idle registry traffic, including beyond the old 1 s interval.
        count = self.fake.writes.count(b'!sPRM!sCTS')
        time.sleep(1.05)
        self.assertEqual(self.fake.writes.count(b'!sPRM!sCTS'), count)
        self.fake.change_counter = 1
        deadline = time.monotonic() + 0.5
        while self.fake.writes.count(b'!sPRM!sCTS') == count and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreater(self.fake.writes.count(b'!sPRM!sCTS'), count)

    def test_buffered_reader_retains_multiple_and_partial_lines(self):
        self.fake.out = bytearray(b'PRM 36=45\r\nCTL on=1 frozen=1 vol=0 drive=0 bass=0 treble=0\r\nMTR in=040000')
        self.assertEqual(self.pedal._readline(), 'PRM 36=45')
        self.assertEqual(self.pedal.state['params']['rev_mod'], 45)
        self.assertEqual(self.pedal._readline(), 'CTL on=1 frozen=1 vol=0 drive=0 bass=0 treble=0')
        self.assertTrue(self.pedal.state['master']['frozen'])
        self.fake.out.extend(b' l=020000 r=010000 clips=0 chg=42\r\n')
        self.assertTrue(self.pedal._readline().startswith('MTR '))
        self.assertEqual(self.pedal.state['meters']['chg'], 42)

    def test_old_firmware_falls_back_to_polling(self):
        self.fake.enable_registry(); self.fake.change_counter = None
        self.pedal._send('sPRM'); self.pedal._readline()
        self.fake.registry[0x12] = 42
        self.pedal.last_prm = time.monotonic() - 1.01
        self.pedal.start()
        deadline = time.monotonic() + 0.5
        while self.pedal.snapshot()['params'].get('a_bass') != 4.2 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(self.pedal.snapshot()['params']['a_bass'], 4.2)
        self.assertIn(b'!sPRM!sCTS', self.fake.writes)

    def test_live_jobs_run_before_normal_queue(self):
        order = []
        normal = self.pedal.submit('Normal', lambda: order.append('normal'))
        live = self.pedal.submit('Live', lambda: order.append('live'), live=True)
        self.pedal.start()
        live.result(1); normal.result(1)
        self.assertEqual(order, ['live', 'normal'])

    def test_upload_rejects_live_tokens_without_corrupting_frame(self):
        capture = a2_capture('Slow upload')
        entry = self.lib.add(capture, 'slow.nam')
        entered, release = threading.Event(), threading.Event()
        write = self.fake.write

        def slow_write(data):
            if self.fake.frame and len(data) == 256:
                entered.set()
                if not release.wait(2):
                    raise TimeoutError('test did not release upload')
            return write(data)

        self.fake.write = slow_write
        upload = self.pedal.submit('Uploading capture', self.pedal.job_load_slot, 0, entry['id'])
        self.pedal.start()
        try:
            self.assertTrue(entered.wait(3))          # firmware without the registry: asked once first (1.5 s)
            live = self.pedal.submit('Setting', self.pedal.job_param, 'rev_mod', 60, live=True)
            with self.assertRaisesRegex(ValueError, 'Busy uploading'):
                live.result(0.1)
        finally:
            release.set()
        upload.result(5)
        # The fake accepts a frame only after checking its full payload CRC, then commits it.
        self.assertEqual(self.fake.slots[0]['name'], 'Slow upload')
        self.assertFalse(self.fake.inbuf)
        self.assertIsNone(self.fake.frame)
        self.assertNotIn(b'!#36003c', self.fake.writes)

    def test_reset_works_with_pre_modulation_firmware(self):
        self.fake.enable_registry()
        for pid in (0x36, 0x37, 0x38):
            del self.fake.registry[pid]
        self.pedal._send('sPRM'); self.pedal._readline()
        self.pedal.job_fx_reset()
        self.assertFalse(any(pid in self.fake.registry for pid in (0x36, 0x37, 0x38)))

    def test_library_add_rename_remove_and_rejects_non_a2(self):
        entry = self.lib.add(a2_capture('Plexi'), 'plexi.nam')
        self.assertEqual(entry['name'], 'Plexi')
        self.assertEqual(self.lib.add(a2_capture('Plexi'), 'again.nam')['id'], entry['id'])   # dedupe
        self.lib.rename(entry['id'], 'Plexi bright')
        self.assertEqual(self.lib.list()[0]['name'], 'Plexi bright')
        with self.assertRaises(ValueError):
            self.lib.rename(entry['id'], 'x' * 33)
        with self.assertRaises(ValueError):
            self.lib.add(b'{"architecture": "LSTM"}', 'lstm.nam')
        self.lib.remove(entry['id'])
        self.assertEqual(self.lib.list(), [])

    def test_load_select_bypass_mute_levels_and_remove(self):
        a = self.lib.add(a2_capture('Amp A'), 'a.nam')
        b = self.lib.add(a2_capture('Amp B', scale=0.02), 'b.nam')
        self.pedal.job_load_slot(0, a['id'])
        self.assertEqual(self.fake.slots[0]['name'], 'Amp A')
        self.assertEqual(self.pedal.state['ui']['mode'], 'a')            # first capture selects A
        self.pedal.job_load_slot(1, b['id'])
        self.pedal.job_mode('stereo')
        self.assertEqual(self.lib.mode(), 'stereo')
        self.assertEqual(self.lib.assigned(), {0: a['id'], 1: b['id']})
        self.pedal.job_bypass(True)
        self.assertEqual(self.fake.proc, 'bypass')
        self.pedal.job_bypass(False)
        self.assertEqual(self.fake.proc, 'nam')
        self.pedal.job_mute(False)
        self.assertFalse(self.fake.muted)
        self.pedal.job_output(-12.5)
        self.assertIn(b'!l-18!v31', self.fake.writes)
        self.pedal.job_trim(2.5)
        self.assertIn(b'!sD35', self.fake.writes)
        self.assertEqual(self.pedal.state['ui']['trim_db'], 2.5)
        r = self.pedal.job_amp(1, input_db=3.5, output_db=-6.0)
        self.assertEqual((r['input_db'], r['output_db']), (3.5, -6.0))
        self.assertIn(b'!sF37!sH24', self.fake.writes)                    # B: drive +3.5, level -6
        self.assertEqual(self.lib.get(b['id'])['output_db'], -6.0)        # saved with the capture
        self.pedal.job_load_slot(1, b['id'])                              # re-load re-applies them
        self.assertEqual(self.fake.writes.count(b'!sF37!sH24'), 2)
        self.pedal.job_amp(1, native=True)
        self.assertNotIn('output_db', self.lib.get(b['id']))
        self.assertIn(b'!sF30!sH30', self.fake.writes)
        with self.assertRaises(ValueError):
            self.pedal.job_amp(1, input_db=30)
        self.pedal.job_rename(b['id'], 'Amp B2')
        self.assertEqual(self.lib.get(b['id'])['name'], 'Amp B2')
        self.pedal.job_remove_slot(1)
        self.assertIsNone(self.fake.slots[1])
        self.assertIsNone(self.pedal.state['ui']['mode'])                # stereo needs both
        self.assertEqual(self.lib.assigned(), {0: a['id']})
        with self.assertRaises(ValueError):
            self.pedal.job_mode('b')

    def test_load_before_registry_arrives_uses_tenths(self):
        # Start NAM / fresh connect: the registry has not been read yet. A capture saved at 0.1 dB
        # steps (native app) must still load, via the registry, not the half-dB fallback.
        self.fake.enable_registry()
        self.assertFalse(self.pedal._params_ok())
        a = self.lib.add(a2_capture('Amp A'), 'a.nam')
        self.lib.set_amp(a['id'], input_db=4.1, output_db=0.9)
        self.pedal.job_load_slot(0, a['id'], select=False)
        self.assertEqual((self.fake.registry[0x11], self.fake.registry[0x10]), (41, 9))
        self.assertIsNotNone(self.fake.slots[0])

    def test_load_on_firmware_without_registry_rejects_tenths_before_upload(self):
        a = self.lib.add(a2_capture('Amp A'), 'a.nam')
        self.lib.set_amp(a['id'], input_db=4.1)
        with self.assertRaises(ValueError):
            self.pedal.job_load_slot(0, a['id'], select=False)
        self.assertNotIn(b'!U0', b''.join(self.fake.writes))     # nothing uploaded
        self.assertIsNone(self.lib.assigned().get(0))

    def test_editor_bass_treble_params_readback_and_quick_save(self):
        self.fake.enable_registry(); self.fake.pedal_mode = True
        self.pedal._send('sPRM', 'sBTS')
        for _ in range(20):
            self.pedal._readline()
        self.assertEqual(self.pedal.state['params']['mode'], 3)
        self.assertTrue(self.pedal.state['dsp']['pedal_mode'])
        a = self.lib.add(a2_capture('Amp A'), 'a.nam')
        self.lib.set_amp(a['id'], bass_db=2.5)                        # saved earlier with the capture
        self.pedal.job_load_slot(0, a['id'])
        self.assertIn(b'!#120019!#130000', self.fake.writes)           # re-applied on load: bass +2.5, treble 0 (0.1 dB)
        self.assertTrue(self.pedal.state['captures_changed'])
        r = self.pedal.job_amp(0, bass_db=-3.0, treble_db=4.5)
        self.assertEqual((r['bass_db'], r['treble_db']), (-3.0, 4.5))
        self.assertEqual((self.fake.registry[0x12], self.fake.registry[0x13]), (-30, 45))
        self.assertEqual(self.lib.get(a['id'])['treble_db'], 4.5)       # saved with the capture
        self.assertEqual(self.pedal.state['params']['a_treble'], 4.5)  # read back from the pedal
        with self.assertRaises(ValueError):
            self.pedal.job_amp(0, bass_db=12.5)                        # beyond +-12 dB
        with self.assertRaises(ValueError):
            self.pedal.job_param('b_level', 0.25)                      # not 0.1 dB steps
        self.pedal.job_param('b_level', -6.3)                          # 0.1 dB steps
        self.assertEqual(self.fake.registry[0x18], -63)
        # a knob turned on the pedal shows up after the next read-back
        self.fake.registry[0x1A] = 40
        self.pedal._send('sPRM')
        for _ in range(10):
            self.pedal._readline()
        self.assertEqual(self.pedal.state['params']['b_bass'], 4.0)
        # the master knobs (normal layer) come from the CTL line, polled with PRM
        self.fake.ctl.update(vol=-60, drive=6, bass=-3, treble=1)
        self.pedal._send('sPRM', 'sCTS')
        for _ in range(10):
            self.pedal._readline()
        m = self.pedal.state['master']
        self.assertEqual((m['volume_db'], m['drive_db'], m['bass_db'], m['treble_db']), (-6.0, 3.0, -1.5, 0.5))
        # quick save refused after a capture upload (settings belong to the stored captures) ...
        with self.assertRaises(ValueError):
            self.pedal.job_save_settings()
        self.pedal._set(captures_changed=False)                       # ... fine after Save amps / a restart
        f = self.pedal.job_save_settings()
        self.assertEqual(f['save'], '0')
        self.assertIn(b'!sPSA!sPSF', self.fake.writes)                  # NAM from flash: saves go to flash
        self.pedal.state['dsp']['pedal_mode'] = False                   # RAM test firmware: test memory
        self.pedal.job_save_settings()
        self.assertIn(b'!sPSW', self.fake.writes)
        self.pedal.real_flash = False; self.pedal.state['dsp']['pedal_mode'] = True
        n = self.fake.writes.count(b'!sPSA!sPSF')
        self.pedal.job_save_settings()                                  # --test-memory-saves wins
        self.assertEqual(self.fake.writes.count(b'!sPSA!sPSF'), n)

    def test_editor_effects(self):
        self.fake.enable_registry()
        self.pedal._send('sPRM')
        for _ in range(10):
            self.pedal._readline()
        P = self.pedal.state['params']
        self.assertEqual((P['rev_on'], P['rev_decay'], P['gate_threshold'], P['comp_ratio']), (0, 1.8, -60, 4))   # defaults
        self.pedal.job_param('rev_on', 1)
        self.pedal.job_param('rev_decay', 3.5)
        self.pedal.job_param('rev_mix', -9)
        self.pedal.job_param('gate_on', 1)
        self.pedal.job_param('comp_ratio', 6)
        self.assertEqual((self.fake.registry[0x30], self.fake.registry[0x32], self.fake.registry[0x31]), (1, 35, -9))
        self.assertEqual((self.fake.registry[0x20], self.fake.registry[0x2A]), (1, 6))
        self.assertIn(b'!#320023', self.fake.writes)                     # decay 3.5 s = 35 tenths
        self.assertEqual(self.pedal.state['params']['rev_decay'], 3.5)
        for name, bad in (('comp_ratio', 4.5), ('rev_decay', 0.15), ('rev_decay', 11), ('gate_threshold', -10), ('rev_on', 2)):
            with self.assertRaises(ValueError, msg=(name, bad)):
                self.pedal.job_param(name, bad)

    def test_ui_follows_pedal_and_new_controls(self):
        self.fake.enable_registry(); self.fake.pedal_mode = True
        a = self.lib.add(a2_capture('Amp A'), 'a.nam'); b = self.lib.add(a2_capture('Amp B', scale=0.02), 'b.nam')
        self.pedal._send('sPRM')
        for _ in range(10):
            self.pedal._readline()
        # the pedal is in stereo (footswitch / power-up), the app never chose it: shown anyway
        self.assertEqual(self.pedal.state['ui']['mode'], 'stereo')
        self.assertFalse(self.pedal.state['ui']['bypass'])
        app.apply_line(self.pedal.state, '[a 4x32 sync=1slot] frames=1 err rx=0 tx=0 out=ON route=1')
        self.assertFalse(self.pedal.state['ui']['muted'])                       # sound on, as the pedal says
        app.apply_line(self.pedal.state, 'MTR in=100000 l=010000 r=010000 clips=0 gr=-63 gate=1')
        self.assertEqual((self.pedal.state['meters']['gr'], self.pedal.state['meters']['gate']), (-6.3, 1))
        # mode / bypass buttons go through the pedal's own controls (LEDs and footswitch agree)
        self.lib.assign(0, a['id']); self.lib.assign(1, b['id'])
        self.pedal.job_mode('b')
        self.assertIn(b'!#010002', self.fake.writes)
        self.assertEqual(self.pedal.state['ui']['mode'], 'b')
        self.pedal.job_bypass(True)
        self.assertIn(b'!#020001', self.fake.writes)
        self.assertTrue(self.pedal.state['ui']['bypass'])
        # 0.1 dB per-amp drive / level through the registry
        self.pedal.job_amp(0, input_db=1.3, output_db=-2.7)
        self.assertEqual((self.fake.registry[0x11], self.fake.registry[0x10]), (13, -27))
        self.assertEqual(self.lib.get(a['id'])['output_db'], -2.7)
        # reset all effects
        self.pedal.job_param('rev_on', 1); self.pedal.job_param('comp_ratio', 8)
        with self.assertRaises(ValueError):                         # 0x35 is reserved: the spring is gone
            self.pedal.job_param('rev_type', 1)
        self.pedal.job_param('rev_mod', 60); self.pedal.job_param('rev_mod_rate', 2.3); self.pedal.job_param('rev_low', 1.5)
        self.assertEqual((self.fake.registry[0x36], self.fake.registry[0x37], self.fake.registry[0x38]), (60, 23, 15))
        # EQ (0x40-0x51): UI units (dB, Hz, kHz) to registry values
        self.pedal.job_param('eq_on', 1); self.pedal.job_param('eq_position', 0)
        self.pedal.job_param('eq_1k', -3.5); self.pedal.job_param('eq_16k', 12)
        self.pedal.job_param('eq_lowcut_on', 1); self.pedal.job_param('eq_lowcut_hz', 120)
        self.pedal.job_param('eq_highcut_on', 1); self.pedal.job_param('eq_highcut', 6.5)
        self.assertEqual([self.fake.registry[k] for k in (0x40, 0x41, 0x4D, 0x51, 0x42, 0x43, 0x44, 0x45)], [1, 0, -35, 120, 1, 120, 1, 65])
        self.assertEqual((self.pedal.state['params']['eq_highcut'], self.pedal.state['params']['eq_1k']), (6.5, -3.5))
        for name, bad in (('eq_1k', 12.1), ('eq_1k', 0.05), ('eq_lowcut_hz', 19), ('eq_lowcut_hz', 301), ('eq_highcut', 1.9), ('eq_position', 2)):
            with self.assertRaises(ValueError, msg=(name, bad)):
                self.pedal.job_param(name, bad)
        self.pedal.job_fx_reset()
        import pedal_settings as ps
        self.assertTrue(all(self.fake.registry[k] == d[3] for k, d in ps.PARAMS.items() if 0x20 <= k <= 0x51))
        self.assertEqual(self.fake.registry[0x41], 1)                     # default position: post

    def test_html_has_every_eq_control(self):
        import pedal_settings as ps
        html = (ROOT / 'deskkit/nam_app.html').read_text()
        for pid in range(0x40, 0x52):
            if pid in ps.PARAMS:
                name = ps.PARAMS[pid][0]
                self.assertRegex(html, f'data-(param|toggle|choice)="{name}"', name)
        for m in re.finditer(r'data-param="(eq_\w+)" (?:data-zero )?min="([\d.-]+)" max="([\d.-]+)" step="([\d.]+)"', html):
            pid = ps.BY_NAME[m[1]]
            lo, hi = ps.to_value(m[1], float(m[2]))[1], ps.to_value(m[1], float(m[3]))[1]
            self.assertEqual((lo, hi), ps.PARAMS[pid][1:3], m[1])                # slider range = registry range

    def _irs(self):
        from test_ir_store import wav_bytes
        import math as m
        mono = wav_bytes([[m.exp(-i / 40) * m.cos(i * 0.3) for i in range(3000)]], 44100)
        stereo = wav_bytes([[m.exp(-i / 30) for i in range(500)], [m.exp(-i / 60) * (-1) ** i for i in range(500)]], 48000, 'pcm24')
        return mono, stereo

    def test_ir_library(self):
        import ir_files
        mono, stereo = self._irs()
        a = self.lib.add_ir(mono, 'Greenback 4x12.wav')
        b = self.lib.add_ir(stereo, 'Wide.wav')
        self.assertEqual((a['name'], a['channels'], a['taps']), ('Greenback 4x12', 1, 1024))   # 44.1k resampled, trimmed
        self.assertEqual((b['channels'], b['taps']), (2, 500 - 2 + 2))
        self.assertEqual(self.lib.add_ir(mono, 'copy.wav')['id'], a['id'])                   # dedupe
        self.lib.rename_ir(a['id'], 'GB')
        self.assertEqual(ir_files.decode(self.lib.ir_payload(a['id']))['name'], 'GB')        # the name rides in the payload
        for bad in (b'RIFF', b'not a wav at all' * 10):
            with self.assertRaises(ValueError):
                self.lib.add_ir(bad, 'bad.wav')
        with self.assertRaises(ValueError):
            self.lib.rename_ir(a['id'], 'x' * 33)
        self.lib.assign_ir(0, a['id'])
        self.lib.remove_ir(a['id'])
        self.assertEqual(self.lib.assigned_irs(), {})
        self.assertEqual([c['id'] for c in self.lib.list_irs()], [b['id']])

    def test_ir_load_rename_remove(self):
        import ir_files
        self.fake.irs = {0: None, 1: None}
        mono, stereo = self._irs()
        a, b = self.lib.add_ir(mono, 'a.wav'), self.lib.add_ir(stereo, 'b.wav')
        self.pedal._send('sULS')
        self.pedal._wait(lambda l: l.startswith('IRSLOT {"slot": "b"'))
        self.pedal.job_ir_load(0, a['id'])
        self.pedal.job_ir_load(1, b['id'])
        self.assertEqual(self.fake.irs[0], self.lib.ir_payload(a['id']))
        self.assertEqual(self.lib.assigned_irs(), {0: a['id'], 1: b['id']})
        self.pedal._wait(lambda l: l.startswith('IRSLOT {"slot": "b"') and '"valid": true' in l)
        self.assertEqual((self.pedal.state['irs'][1]['channels'], self.pedal.state['irs'][0]['name']), (2, 'a'))
        self.pedal.job_ir_rename(a['id'], 'Renamed')                                  # re-uploaded with the new name
        self.assertEqual(ir_files.decode(self.fake.irs[0])['name'], 'Renamed')
        self.pedal.job_ir_remove(1)
        self.assertIsNone(self.fake.irs[1])
        self.assertEqual(self.lib.assigned_irs(), {0: a['id']})
        with self.assertRaises(ValueError):
            self.pedal.job_ir_load(2, a['id'])

    def test_ir_needs_firmware_with_irs(self):
        mono, _ = self._irs()
        a = self.lib.add_ir(mono, 'a.wav')
        with self.assertRaisesRegex(ValueError, 'no cab IRs'):
            self.pedal.job_ir_load(0, a['id'])
        self.assertFalse(any(w.startswith(b'!Ua') for w in self.fake.writes))        # nothing sent to an older pedal
        self.assertEqual(self.lib.assigned_irs(), {})

    def test_bank_image_carries_irs_and_ir_params(self):
        import capture_bank
        import ir_files
        import pedal_settings as ps
        self.fake.enable_registry()
        self.fake.irs = {0: None, 1: None}
        self.pedal._send('sPRM'); self.pedal._wait(lambda l: l.startswith('PRM'))
        cap = self.lib.add(a2_capture('Amp A'), 'a.nam')
        self.pedal.job_load_slot(0, cap['id'])
        bank, summary = self.pedal.bank_image()
        self.assertNotIn('irs', summary)                                              # no IRs yet: no IR block
        self.assertTrue(len(bank) <= ir_files.BLOCK_OFFSET or bank[ir_files.BLOCK_OFFSET:ir_files.BLOCK_OFFSET + 4] == b'\xff' * 4)
        mono, stereo = self._irs()
        a, b = self.lib.add_ir(mono, 'a.wav'), self.lib.add_ir(stereo, 'b.wav')
        self.pedal._send('sULS'); self.pedal._wait(lambda l: l.startswith('IRSLOT {"slot": "b"'))
        self.pedal.job_ir_load(0, a['id']); self.pedal.job_ir_load(1, b['id'])
        self.pedal.job_param('ir_on', 1); self.pedal.job_param('ir_mix', 70); self.pedal.job_param('ir_b_level', -3.5)
        bank, summary = self.pedal.bank_image()
        crc = struct.unpack('<I', bank[60:64])[0]
        irs = ir_files.parse_block(bank[ir_files.BLOCK_OFFSET:ps.BANK_OFFSET], crc)
        self.assertEqual(sorted(irs), [0, 1])
        self.assertEqual(capture_bank.parse(bank[:ps.BANK_OFFSET])['irs'], summary['irs'])
        st = ps.decode(bank[ps.BANK_OFFSET:ps.BANK_OFFSET + ps.REC])
        self.assertEqual((st.params[0x58], st.params[0x59], st.params[0x5B]), (1, 70, -35))
        self.pedal.job_fx_reset()                                                     # IR settings back to defaults too
        self.assertEqual((self.fake.registry[0x58], self.fake.registry[0x59], self.fake.registry[0x5B]), (0, 100, 0))

    def test_html_has_every_ir_control(self):
        import pedal_settings as ps
        html = (ROOT / 'deskkit/nam_app.html').read_text()
        for pid in range(0x58, 0x5C):
            self.assertRegex(html, f'data-(param|toggle)="{ps.PARAMS[pid][0]}"')
        for m in re.finditer(r'data-param="(ir_\w+)" (?:data-zero )?min="([\d.-]+)" max="([\d.-]+)" step="([\d.]+)"', html):
            lo, hi = ps.to_value(m[1], float(m[2]))[1], ps.to_value(m[1], float(m[3]))[1]
            self.assertEqual((lo, hi), ps.PARAMS[ps.BY_NAME[m[1]]][1:3], m[1])
        for route in ('/api/ir/add', '/api/ir/load', '/api/ir/remove', '/api/ir/rename', '/api/ir/delete'):
            self.assertIn(route, html)

    def test_older_firmware_without_registry(self):
        a = self.lib.add(a2_capture('Amp A'), 'a.nam')
        self.pedal.job_load_slot(0, a['id'])
        self.assertFalse(any(w.startswith(b'!#') for w in self.fake.writes))   # no registry tokens sent
        with self.assertRaises(ValueError):
            self.pedal.job_amp(0, bass_db=2.0)
        with self.assertRaises(ValueError):
            self.pedal.job_save_settings()
        self.pedal.job_amp(0, output_db=-3.0)                                   # drive/level still work

    def test_calibration_is_session_only_and_mutes_during_change(self):
        result = self.pedal.job_calibrate_measure(2)
        self.assertEqual(result['current_gain_db'], 0)
        self.assertAlmostEqual(result['peak'], app.dbfs(0x040000), places=3)   # fake meter level
        self.assertEqual(result['recommended_gain_db'], 24)                    # -30.1 dBFS -> +24 dB (-6.1)
        self.pedal.job_calibrate_apply(9)
        self.assertEqual(self.fake.reg04, ((9 + 6) // 3) << 4 | 2)
        self.assertIn(b'!O0', self.fake.writes)                               # muted before the write
        self.assertEqual(self.pedal.state['audio']['input_gain_db'], 9)
        self.assertNotIn('gain', json.dumps(self.lib.index))                  # nothing persisted

    def test_http_routes_and_cross_origin_refusal(self):
        self.pedal.start()
        server = ThreadingHTTPServer(('127.0.0.1', 0), app.make_handler(self.pedal, ROOT / 'deskkit' / 'nam_app.html'))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_address[1]}'
        try:
            req = urllib.request.Request(base + '/api/library/add', data=a2_capture('Web Amp'),
                                         headers={'X-Filename': 'web.nam'}, method='POST')
            entry = json.loads(urllib.request.urlopen(req, timeout=10).read())
            req = urllib.request.Request(base + '/api/slot/load', data=json.dumps({'slot': 0, 'id': entry['id']}).encode(),
                                         headers={'Content-Type': 'application/json'}, method='POST')
            self.assertTrue(json.loads(urllib.request.urlopen(req, timeout=20).read())['ok'])
            state = json.loads(urllib.request.urlopen(base + '/api/state', timeout=5).read())
            self.assertTrue(state['runtime'])
            self.assertEqual(state['library'][0]['name'], 'Web Amp')
            self.assertIn(b'NAM', urllib.request.urlopen(base + '/', timeout=5).read())
            help_ = json.loads(urllib.request.urlopen(base + '/api/help', timeout=5).read())
            self.assertIn('Footswitch', help_['html'])
            evil = urllib.request.Request(base + '/api/mute', data=b'{"muted": false}', method='POST',
                                          headers={'Origin': 'https://evil.example', 'Content-Type': 'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(evil, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            self.pedal.stop.set()


if __name__ == '__main__':
    unittest.main()
