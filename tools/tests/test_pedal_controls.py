"""Pedal controls logic (fw/dsp/pedal_controls.h): knob curves, footswitch, modes, EQ."""
import ctypes
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NONE, TAP, ALT_TAP, HOLD, ALT_HOLD = range(5)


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
        for t in range(start, events[-1][0] + 6000, 5):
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
        held = self.run_fs([(100, 1, 0), (5600, 0, 0)])
        self.assertEqual([e for _, e in held], [HOLD])            # no tap after a hold
        self.assertTrue(5100 <= held[0][0] <= 5150)
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 0), (3000, 0, 0)])], [TAP])   # 2.9 s: still a tap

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


    def test_layers(self):
        n = self.c.next_layer
        self.assertEqual([n(0, 3), n(1, 3), n(2, 3)], [1, 2, 0])        # stereo: normal, A, B
        self.assertEqual([n(0, 1), n(1, 1)], [1, 0])                    # mono A
        self.assertEqual([n(0, 2), n(2, 2)], [2, 0])                    # mono B
        self.assertEqual(n(0, 0), 0)

    def test_pickup(self):
        c = self.c
        c.pick_step.argtypes = [ctypes.c_float, ctypes.c_float]
        c.pick_arm()
        self.assertFalse(c.pick_step(-10.0, 4.0))     # knob below the stored value
        self.assertFalse(c.pick_step(-2.0, 4.0))
        self.assertTrue(c.pick_step(6.0, 4.0))        # crossed it: takes over
        self.assertTrue(c.pick_step(-20.0, 4.0))      # stays live
        c.pick_arm()
        self.assertTrue(c.pick_step(4.2, 4.0))        # already at the value
        c.pick_arm()
        self.assertFalse(c.pick_step(10.0, 0.0)); self.assertTrue(c.pick_step(0.0, 0.0))

    def test_alt_button(self):
        c = self.c
        def run(events, pressed0=0):
            c.alt_init(pressed0, 0); out, st, i = [], (pressed0, 0), 0
            for t in range(0, events[-1][0] + 500, 5):
                while i < len(events) and events[i][0] <= t:
                    st = events[i][1:]; i += 1
                if c.alt_step(st[0], st[1], t): out.append(t)
            return out
        self.assertEqual(len(run([(100, 1, 0), (300, 0, 0)])), 1)              # tap
        self.assertEqual(run([(100, 1, 0), (200, 1, 1), (250, 1, 0), (400, 0, 0)]), [])   # ALT+footswitch
        self.assertEqual(run([(100, 1, 0), (2000, 0, 0)]), [])                  # long hold: not a tap
        self.assertEqual(run([(100, 1, 0), (108, 0, 0)]), [])                   # bounce
        self.assertEqual(run([(300, 0, 0)], pressed0=1), [])                    # held at start

    def test_leds(self):
        L = self.c.led
        G, R, B, W, OFF = 0x00ff00, 0xff0000, 0x0000ff, 0xffffff, 0
        self.assertEqual([L(i, 1, 0, 0, 0, 0) for i in range(4)], [G, G, G, OFF])   # A, normal
        self.assertEqual(L(0, 2, 0, 0, 0, 0), R)
        self.assertEqual(L(1, 3, 0, 0, 0, 0), B)
        self.assertEqual([L(i, 3, 1, 0, 0, 0) for i in range(4)], [OFF] * 4)         # bypass: dark
        self.assertEqual((L(0, 3, 0, 2, 0, 0), L(0, 3, 0, 2, 0, 300), L(3, 3, 0, 2, 0, 300)), (R, OFF, R))  # layer B blinks
        self.assertEqual(L(3, 3, 0, 1, 0, 0), G)
        self.assertEqual(L(3, 1, 0, 0, 900, 0), OFF)                                 # short hold: no warning
        self.assertEqual({L(3, 1, 0, 0, 1500, t) for t in range(0, 200, 10)}, {W, OFF})   # hold warning

    def run_alt(self, events, pressed0=0):
        """events: (t_ms, alt, footswitch); returns [(t, event)] sampled every 5 ms."""
        c = self.c
        c.alt_init(pressed0, 0); out, st, i = [], (pressed0, 0), 0
        for t in range(0, events[-1][0] + 4000, 5):
            while i < len(events) and events[i][0] <= t:
                st = events[i][1:]; i += 1
            ev = c.alt_event(st[0], st[1], t)
            if ev: out.append((t, ev))
        return out

    def test_alt_hold_freeze(self):
        TAPE, HOLDE = 1, 2
        held = self.run_alt([(100, 1, 0), (5000, 0, 0)])
        self.assertEqual([e for _, e in held], [HOLDE])              # one hold, no tap on release
        self.assertTrue(3100 <= held[0][0] <= 3150, held)            # fires at 3 s while still held
        self.assertEqual(self.run_alt([(100, 1, 0), (3000, 0, 0)]), [])          # 2.9 s: neither
        self.assertEqual([e for _, e in self.run_alt([(100, 1, 0), (600, 0, 0)])], [TAPE])
        self.assertEqual(self.run_alt([(100, 1, 0), (500, 1, 1), (600, 1, 0), (5000, 0, 0)]), [])  # ALT+fs: bypass, no freeze
        self.assertEqual(self.run_alt([(4000, 0, 0)], pressed0=1), [])          # held at power-up: no freeze
        twice = self.run_alt([(100, 1, 0), (3500, 0, 0), (4000, 1, 0), (8000, 0, 0)])
        self.assertEqual([e for _, e in twice], [HOLDE, HOLDE])       # freeze, then unfreeze
        bounce = self.run_alt([(100, 1, 0), (2000, 0, 0), (2008, 1, 0), (5000, 0, 0)])
        self.assertEqual([e for _, e in bounce], [HOLDE])            # a bounce mid-hold does not restart it

    def test_freeze_nudge(self):
        ref = ctypes.c_uint(2000)
        m = lambda raw: self.c.freeze_moved(ctypes.byref(ref), raw)
        self.assertFalse(m(2030)); self.assertFalse(m(1950))       # noise / tiny bump
        self.assertTrue(m(2070)); self.assertEqual(ref.value, 2070)
        self.assertFalse(m(2100)); self.assertTrue(m(2140))         # needs another 60 counts

    def test_flash_overlay(self):
        c = self.c
        G, B, W, OFF = 0x00ff00, 0x0000ff, 0xffffff, 0
        c.flash_start(1, 1000)                                        # freeze: fast white
        self.assertEqual([c.led_fl(i, 1, 0, 1000) for i in range(4)], [W] * 4)
        self.assertEqual(c.led_fl(0, 1, 0, 1060), OFF)
        self.assertEqual(c.led_fl(3, 3, 1, 1110), W)                  # shown even when bypassed
        self.assertEqual(c.led_fl(0, 1, 0, 1600), G)                  # over: base frame again
        self.assertEqual(c.flash_kind(), 0)
        c.flash_start(2, 0)                                           # unfreeze: 3 slow flashes, mode colour
        seq = [c.led_fl(0, 3, 0, t) for t in range(0, 900, 150)]
        self.assertEqual(seq, [B, OFF] * 3)
        c.flash_start(3, 0)                                           # nudge: 300 ms
        self.assertEqual(c.led_fl(1, 2, 0, 0), W)
        self.assertEqual(c.led_fl(1, 2, 0, 300), 0xff0000)

    def test_save_gesture_alt_footswitch_2s(self):
        ev = self.run_fs([(100, 1, 1), (4000, 0, 1)])                          # both held 3.9 s
        self.assertEqual([e for _, e in ev], [ALT_HOLD])                        # save once; no bypass, no tap
        self.assertTrue(2100 <= ev[0][0] <= 2150, ev)
        ev = self.run_fs([(100, 1, 0), (400, 1, 1), (7000, 0, 1)])             # ALT joins later, held to 6.9 s
        self.assertEqual([e for _, e in ev], [ALT_HOLD])                        # never ToneX while ALT is involved
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 1), (1900, 0, 1)])], [ALT_TAP])   # 1.8 s: bypass
        ev = self.run_fs([(100, 1, 1), (300, 1, 0), (6000, 0, 0)])             # ALT let go early, footswitch held
        self.assertEqual([e for _, e in ev], [])                                # no save, no ToneX, no bypass
        self.assertEqual([e for _, e in self.run_fs([(100, 1, 0), (5600, 0, 0)])], [HOLD])     # alone: ToneX as before

    def test_save_flashes(self):
        c = self.c
        G, R, OFF = 0x00ff00, 0xff0000, 0
        c.flash_start(4, 0)
        self.assertEqual([c.led_fl(i, 3, 0, 0) for i in range(4)], [G] * 4)
        self.assertEqual(c.led_fl(0, 3, 0, 100), OFF)
        self.assertEqual(c.led_fl(0, 3, 1, 200), G)                            # also when bypassed
        c.flash_start(5, 0)
        self.assertEqual(c.led_fl(2, 1, 0, 0), R)
        self.assertEqual(c.led_fl(2, 1, 0, 650), G)                            # over: mode colour again


if __name__ == '__main__':
    unittest.main()
