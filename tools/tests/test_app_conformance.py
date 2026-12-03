"""The native app (app/core, Rust) against the Python desk kit: capture upload payloads, cab IR
payloads (WAV parsing, resampling, trimming, normalising), the Save amps bank image and the
console tokens must be byte-identical, and both must refuse the same inputs.
Uses cargo from PATH as it is set up (CI, a normal rustup install); else the build server's toolchain
in /data-storage/toolchains (or TONEX_TOOLCHAINS). Skipped where neither exists."""
import json
import math
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
sys.path.insert(0, str(Path(__file__).parent))
import capture_protocol as cp  # noqa: E402
import ir_files  # noqa: E402
import nam_app  # noqa: E402
import pedal_settings as ps  # noqa: E402
from test_prepare_a2_model import a2_model  # noqa: E402

def _cargo():
    """-> (cargo, env): the one on PATH with the environment untouched, else the build server's own
    toolchain (rustup kept outside $HOME) with CARGO_HOME / RUSTUP_HOME pointing at it."""
    found = shutil.which('cargo')
    if found:
        return found, None
    tools = Path(os.environ.get('TONEX_TOOLCHAINS', '/data-storage/toolchains'))
    if not (tools / 'cargo/bin/cargo').exists():
        return None, None
    env = dict(os.environ, CARGO_HOME=str(tools / 'cargo'), RUSTUP_HOME=str(tools / 'rustup'))
    env['PATH'] = str(tools / 'cargo/bin') + os.pathsep + env.get('PATH', '')
    return str(tools / 'cargo/bin/cargo'), env


CARGO, CARGO_ENV = _cargo()


def wav(chans, rate, kind='int16'):
    n, ch = len(chans[0]), len(chans)
    if kind == 'float':
        tag, bits, body = 3, 32, b''.join(struct.pack('<f', chans[c][i]) for i in range(n) for c in range(ch))
    elif kind == 'int24':
        tag, bits = 1, 24
        body = b''.join(int(max(-1, min(1 - 2 ** -23, chans[c][i])) * 8388608).to_bytes(3, 'little', signed=True) for i in range(n) for c in range(ch))
    else:
        tag, bits, body = 1, 16, b''.join(struct.pack('<h', int(max(-1, min(1 - 2 ** -15, chans[c][i])) * 32767)) for i in range(n) for c in range(ch))
    fmt = struct.pack('<HHIIHH', tag, ch, rate, rate * ch * bits // 8, ch * bits // 8, bits)
    data = b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(body)) + body
    return b'RIFF' + struct.pack('<I', 4 + len(data)) + b'WAVE' + data


def cab(n, seed, delay=0, decay=0.004):
    r = random.Random(seed)
    return [0.0] * delay + [r.gauss(0, 1) * math.exp(-k / (48000 * decay)) * 0.5 for k in range(n)]


@unittest.skipUnless(CARGO, 'needs cargo (Rust)')
class AppConformance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([CARGO, 'build', '-q', '--release', '-p', 'tonex-core', '--bin', 'tonex-conform'], cwd=ROOT / 'app', env=CARGO_ENV, check=True, timeout=1200)
        cls.exe = ROOT / 'app/target/release/tonex-conform'
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rust(self, *args):
        r = subprocess.run([str(self.exe), *map(str, args)], capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout.strip()

    def capture_case(self, raw, name=None, stem='capture'):
        f = self.d / f'{stem}.nam'
        f.write_bytes(raw)
        out = self.d / 'cap'
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        code, text = self.rust('capture', f, name or '-', out)
        try:
            blob, meta, info = cp.convert_model(raw, stem, name)
        except ValueError as e:
            self.assertEqual(code, 2, f'Rust accepted what Python refused ({e}): {text}')
            return
        self.assertEqual(code, 0, f'Rust refused what Python accepted: {text}')
        self.assertEqual((out / 'weights.bin').read_bytes(), blob)
        self.assertEqual((out / 'meta.bin').read_bytes(), meta)
        self.assertEqual(text, info['name'])

    def test_captures(self):
        r = random.Random(7)
        m = a2_model(3)
        m['weights'] = [r.uniform(-1, 1) * 10 ** r.uniform(-6, 1) for _ in m['weights']]
        m['metadata'] = {'name': 'Plexi Crunch', 'loudness': -17.25}
        self.capture_case(json.dumps(m).encode())
        self.capture_case(json.dumps(m).encode(), name='Renamed')
        m2 = dict(m, metadata={'name': 'Mésa — Rectifier channel two very long name indeed'})
        self.capture_case(json.dumps(m2).encode())
        self.capture_case(json.dumps(dict(m, metadata={})).encode(), stem='from file')
        container = {'architecture': 'SlimmableContainer', 'sample_rate': 48000, 'metadata': {'name': 'Box', 'loudness': -20},
                     'config': {'submodels': [{'max_value': 0.5, 'model': dict(m, metadata={'loudness': -11})}, {'max_value': 1, 'model': a2_model(8)}]}}
        self.capture_case(json.dumps(container).encode())
        for bad in (dict(m, sample_rate=44100), dict(m, weights=m['weights'][:-1]), a2_model(8),
                    {'architecture': 'SlimmableContainer', 'config': {'submodels': [{'model': a2_model(8)}]}}, [1, 2]):
            self.capture_case(json.dumps(bad).encode())
        self.capture_case(b'{not json')
        example = ROOT / 'tools/_deps/nam-core/example_models'
        for f in sorted(example.glob('*.nam')) if example.exists() else []:
            self.capture_case(f.read_bytes(), stem=f.stem)

    def ir_case(self, raw, name='Cab'):
        f = self.d / 'ir.wav'
        f.write_bytes(raw)
        out = self.d / 'ir.nir'
        code, text = self.rust('ir', f, name, out)
        try:
            want = ir_files.encode(name, ir_files.from_wav(raw))
        except ValueError as e:
            self.assertEqual(code, 2, f'Rust accepted what Python refused ({e}): {text}')
            return
        self.assertEqual(code, 0, f'Rust refused what Python accepted: {text}')
        self.assertEqual(out.read_bytes(), want)

    def test_irs(self):
        self.ir_case(wav([cab(900, 1, delay=40)], 48000))
        self.ir_case(wav([cab(3000, 2, delay=5)], 44100), name='V30 4x12 SM57')
        self.ir_case(wav([cab(5000, 3), cab(5000, 4, delay=3)], 96000, 'float'), name='Stereo – wide')
        self.ir_case(wav([cab(2500, 5, delay=200)], 88200, 'int24'))
        self.ir_case(wav([cab(600, 6), cab(600, 7)], 48000, 'int24'))
        self.ir_case(wav([[0.0] * 100], 48000))                   # silent
        self.ir_case(wav([cab(500, 8)], 22050))                   # rate
        self.ir_case(b'RIFF\x00\x00\x00\x00WAVEjunk')

    def test_bank(self):
        lib = nam_app.Library(self.d / 'lib')
        r = random.Random(9)
        caps = []
        for k in range(2):
            m = a2_model(3)
            m['weights'] = [r.uniform(-0.5, 0.5) for _ in m['weights']]
            m['metadata'] = {'name': f'Amp {k}', 'loudness': -15 - k}
            caps.append(lib.add(json.dumps(m).encode(), f'amp{k}.nam'))
        lib.assign(0, caps[0]['id']); lib.assign(1, caps[1]['id'])
        lib.set_amp(caps[0]['id'], input_db=1.3, output_db=-2.25, bass_db=0.5)
        lib.set_amp(caps[1]['id'], output_db=0.75)
        lib.set_mode('stereo')
        for k, rate in enumerate((48000, 44100)):
            irid = lib.add_ir(wav([cab(1500, 20 + k)], rate), f'cab{k}.wav')['id']
            lib.assign_ir(k, irid)
        lib.rename_ir(lib.list_irs()[1]['id'], 'Renamed IR')
        prm = 'PRM 01=3 02=0 10=-6 11=13 12=5 13=0 18=8 19=0 1a=0 1b=0 20=1 21=-55 40=1 41=0 48=35 51=-120 58=1 59=80 5a=-15 5b=0 35=0'
        regs = ps.parse_prm(prm)
        state = {'params': {ps.PARAMS[k][0]: ps.from_value(k, v) for k, v in regs.items() if k in ps.PARAMS}}
        pedal = nam_app.Pedal.__new__(nam_app.Pedal)
        pedal.library, pedal.state = lib, state
        want, _ = pedal.bank_image()
        (self.d / 'params.json').write_text(json.dumps([[k, v] for k, v in regs.items()]))
        code, text = self.rust('bank', self.d / 'lib', self.d / 'params.json', self.d / 'bank.bin')
        self.assertEqual(code, 0, text)
        self.assertEqual((self.d / 'bank.bin').read_bytes(), want)

    def test_tokens(self):
        code, text = self.rust('tokens')
        self.assertEqual(code, 0, text)
        want = [' '.join(nam_app.output_tokens(db)) for db in (-40.0, -12.5, -0.5, 0.0, 0.25, 0.75, 3.0, 6.0)]
        want += [' '.join(nam_app.amp_tokens(s, i, o)) for s, i, o in ((0, 0.0, 0.0), (1, -1.5, 2.5), (0, 24.0, -24.0))]
        order = {'mode': 0x01}
        from_rust = text.splitlines()
        want += [ps.set_token(pid, ps.PARAMS[pid][1]) for pid in [int(t[1:3], 16) for t in from_rust[len(want):]]]
        self.assertEqual(from_rust, want)
        self.assertEqual(sorted(int(t[1:3], 16) for t in from_rust[11:]), sorted(ps.PARAMS), 'registry tables differ')
        del order


if __name__ == '__main__':
    unittest.main()
