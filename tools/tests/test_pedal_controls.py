"""Pedal controls logic (fw/dsp/pedal_controls.h): knob curves, footswitch, modes, EQ."""
import ctypes
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NONE, TAP, ALT_TAP, HOLD = range(4)


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        lib = Path(cls.temp.name) / 'pc.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'),
                        str(Path(__file__).with_name('pedal_controls_host.c')), '-o', str(lib), '-lm'], check=True)
        cls.c = ctypes.CDLL(str(lib))
        cls.c.volume_db.restype = ctypes.c_float
        cls.c.eq_gain_db.restype = ctypes.c_float
        cls.c.eq_gain_db.argtypes = [ctypes.c_float] * 3

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_volume_curve(self):
        v = self.c.volume_db
        self.assertLessEqual(v(0), -100)                      # full left: mute
        self.assertAlmostEqual(v(41), -40 + 40 * (41 / 4095) / 0.6, places=3)
        self.assertAlmostEqual(v(round(0.6 * 4095)), 0.0, delta=0.02)   # 60 %: native
        self.assertAlmostEqual(v(4095), 6.0, places=4)
        prev = -200
        for raw in range(41, 4096, 7):                           # monotonic
            self.assertGreaterEqual(v(raw), prev); prev = v(raw)

    def test_center_knobs(self):
        h = self.c.center_hd
        self.assertEqual(h(2048, 24), 0)
        self.assertEqual(h(2048 + 150, 24), 0)                  # inside the noon dead band
        self.assertEqual(h(0, 24), -24)
        self.assertEqual(h(4095, 24), 24)
        self.assertGreater(h(3000, 24), 0)
        self.assertLess(h(1000, 24), 0)
        vals = [h(r, 24) for r in range(0, 4096, 5)]
        self.assertEqual(vals, sorted(vals))

    def test_knob_hysteresis(self):
        held = ctypes.c_uint(2000)
        self.assertFalse(self.c.knob_accept(ctypes.byref(held), 2010))
        self.assertTrue(self.c.knob_accept(ctypes.byref(held), 2013))
        self.assertEqual(held.value, 2013)
        held = ctypes.c_uint(8)
        self.assertTrue(self.c.knob_accept(ctypes.byref(held), 0))     # reaching the end stop always counts
        held = ctypes.c_uint(4085)
        self.assertTrue(self.c.knob_accept(ctypes.byref(held), 4094))

    def run_fs(self, events, start=0, pressed0=0):
        """events: list of (t_ms, pressed, alt); returns [(t, event)] sampling every 5 ms."""
        self.c.fs_init(pressed0, start)
        out, state, i = [], (pressed0, 0), 0
        for t in range(start, events[-1][0] + 3000, 5):
            while i < len(events) and events[i][0] <= t:
                state = events[i][1:]; i += 1
            ev = self.c.fs_step(state[0], state[1], t)
            if ev:
                out.append((t, ev))
        return out

    def test_tap_alt_tap_hold(self):
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 0), (300, 0, 0)])], [TAP])
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 0), (150, 1, 1), (200, 1, 0), (300, 0, 0)])], [ALT_TAP])
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 1), (300, 0, 1)])], [ALT_TAP])
        held = self.run_fs([(100, 1, 0), (2600, 0, 0)])
        self.assertEqual([e for _, e in held], [HOLD])            # no tap after a hold
        self.assertTrue(2100 <= held[0][0] <= 2150)

    def test_debounce_and_boot_state(self):
        bounce = [(100, 1, 0), (103, 0, 0), (106, 1, 0), (109, 0, 0), (112, 1, 0), (400, 0, 0)]
        self.assertEqual([e for _, e in self.run_fs(bounce)], [TAP])
        self.assertEqual(self.run_fs([(100, 1, 0), (110, 0, 0)]), [])          # 10 ms blip ignored
        self.assertEqual([e for _, e in self.run_fs([(50, 1, 0), (300, 0, 0)], pressed0=1)], [])  # held at start: no tap

    def test_mode_cycle(self):
        n = self.c.next_mode
        self.assertEqual([n(1, 1, 1), n(2, 1, 1), n(3, 1, 1)], [2, 3, 1])
        self.assertEqual(n(1, 1, 0), 1)                             # only A loaded: stays A
        self.assertEqual(n(2, 0, 1), 2)
        self.assertEqual(n(0, 1, 1), 1)
        self.assertEqual(n(1, 0, 1), 2)

    def test_eq(self):
        g = self.c.eq_gain_db
        self.assertAlmostEqual(g(0, 0, 1000), 0.0, delta=0.05)
        self.assertAlmostEqual(g(12, 0, 30), 12.0, delta=0.6)        # bass shelf boost
        self.assertAlmostEqual(g(12, 0, 8000), 0.0, delta=0.3)
        self.assertAlmostEqual(g(-12, 0, 30), -12.0, delta=0.6)
        self.assertAlmostEqual(g(0, 12, 15000), 12.0, delta=0.8)     # treble shelf boost
        self.assertAlmostEqual(g(0, 12, 100), 0.0, delta=0.3)
        self.assertAlmostEqual(g(0, -12, 15000), -12.0, delta=0.8)


if __name__ == '__main__':
    unittest.main()
