"""CPU soak helpers (deskkit/cpu_soak.py) and the app's --lab console allowlist (deskkit/nam_app.py)."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpu_soak as soak  # noqa: E402
import nam_app as app  # noqa: E402
import pedal_settings as ps  # noqa: E402
from test_nam_app import FakePedal  # noqa: E402


def sample(**kw):
    x = dict(late=3, skipped=0, guard=1, rx=0, tx=2, uptime_ms=1000, load=50000, proc='nam', proc_max=300000)
    x.update(kw)
    return x


class Soak(unittest.TestCase):
    def test_padding(self):
        self.assertEqual(soak.padding_kcycles(75, 276000), 24)       # 300,000 - 276,000 cycles
        self.assertEqual(soak.padding_kcycles(85, 276000), 64)
        with self.assertRaises(ValueError):
            soak.padding_kcycles(60, 276000)                         # already above the level
        self.assertEqual(soak.padding_kcycles(85, 340700), 0)        # 85.17% real: 85 runs unpadded
        with self.assertRaises(ValueError):
            soak.padding_kcycles(85, 345000)                         # more than 1 point above

    def test_status_parsing(self):
        s = soak.status([
            'DSP rate=48000 mode=deferred src=adc proc=nam+0dB block=32 skipped=0 late=4 unpublished=0 proc_max=301234 load=24000 guard=0',
            '[a 4x32 sync=1slot FSE=0 bcp=1 txfse=0] frames=9 err rx=1 tx=2 out=muted route=1 gain=-18dB',
            'AUDIO fw=x ready=1 i2cerr=0 uptime_ms=123456 cpu_hz=600000000',
            'KS opts=7f blocks=10 proc_avg=270000 proc_max=301000 isr_avg=1 isr_max=900 late=0 guard=0'])
        self.assertEqual((s['late'], s['proc_max'], s['load'], s['rx'], s['tx'], s['uptime_ms'], s['ks_proc_avg'], s['proc']),
                         (4, 301234, 24000, 1, 2, 123456, 270000, 'nam+0dB'))

    def test_complete(self):
        self.assertTrue(soak.complete(sample()))
        self.assertFalse(soak.complete({'proc_max': 1}))
        self.assertFalse(soak.complete({}))                       # an empty read is not a sample

    def test_judge(self):
        ok = [sample(proc='nam'), sample(uptime_ms=2000), sample(uptime_ms=3000)]
        j = soak.judge(ok, 50)
        self.assertTrue(j['passed'], j)
        self.assertEqual(j['max_percent'], 75.0)
        for bad, why in ((dict(late=4), 'late'), (dict(guard=2), 'guard'), (dict(rx=1), 'rx'), (dict(tx=3), 'tx'),
                         (dict(uptime_ms=10), 'reset'), (dict(load=0), 'load'), (dict(skipped=1), 'skipped'),
                         (dict(proc='bypass'), 'amps')):
            j = soak.judge(ok[:2] + [sample(**dict(dict(uptime_ms=3000), **bad))], 50)
            self.assertFalse(j['passed'], bad)
            self.assertTrue(any(why in w for w in j['why']), (bad, j['why']))
        self.assertFalse(soak.judge(ok + [{'dropped': 'gone'}], 50)['passed'])
        real = [sample(proc='nam+0dB', uptime_ms=1000 * i) for i in range(1, 5)]
        self.assertTrue(soak.judge(real, 50)['passed'])                 # the pedal's real proc field
        self.assertTrue(soak.judge(real + [{}], 50)['passed'])          # one unread sample of five is tolerated
        j = soak.judge(real[:2] + [{}, {}], 50)
        self.assertFalse(j['passed'])
        self.assertTrue(any('incomplete' in w for w in j['why']), j['why'])
        self.assertFalse(soak.judge(ok[:1], 50)['passed'])
        j = soak.judge(real, 50, floor_cycles=340000)              # worst block 75%: the level was not reached
        self.assertFalse(j['passed'])
        self.assertTrue(any('not reached' in w for w in j['why']), j['why'])
        self.assertTrue(soak.judge(real, 50, floor_cycles=290000)['passed'])

    def test_lost_image(self):
        self.assertTrue(soak.lost_image({'why': ['load injector was cleared (guard trip or mode restart)',
                                                 'pedal dropped off USB / app lost it']}))
        self.assertTrue(soak.lost_image({'why': ['reset (uptime went back)']}))
        self.assertFalse(soak.lost_image({'why': ['late +1']}))
        self.assertFalse(soak.lost_image({'passed': True, 'why': []}))

    def test_new_cap(self):
        P, F = {'passed': True}, {'passed': False}
        self.assertEqual(soak.new_cap({'75': P, '80': P, '85': P}, [75, 80, 85]), 80)
        self.assertEqual(soak.new_cap({'75': P, '80': P, '85': F}, [75, 80, 85]), 75)
        self.assertEqual(soak.new_cap({'75': P, '80': F, '85': P}, [75, 80, 85]), 70)   # a failure caps it
        self.assertEqual(soak.new_cap({'75': F}, [75, 80, 85]), 70)
        self.assertEqual(soak.new_cap({'85': P, '90': F, '95': F}, [85, 90, 95]), 80)   # lowest passing still counts
        self.assertEqual(soak.new_cap({'85': P, '90': P, '95': P}, [85, 90, 95]), 90)

    def test_baseline_guard(self):
        self.assertEqual(soak.baseline_max([{}, {'proc_max': 340561}, {'proc_max': 'x'}, {'dropped': 'gone'}]), 340561)
        self.assertEqual(soak.baseline_max([{}, {}]), 0)
        with self.assertRaises(SystemExit):
            soak.check_baseline(0)                                   # an unreadable baseline stops the soak
        soak.check_baseline(340561)

    def test_edit_level(self):
        P, F = {'passed': True}, {'passed': False}
        self.assertEqual(soak.edit_level({'85': P, '90': P, '95': F}, [85, 90, 95]), 90)
        self.assertEqual(soak.edit_level({'85': P, '90': P, '95': P}, [85, 90, 95]), 95)
        self.assertEqual(soak.edit_level({'85': F, '90': F, '95': F}, [85, 90, 95]), 85)

    def test_worst_settings_in_range(self):
        for pid, v in soak.WORST:
            self.assertTrue(ps.valid(pid, v), hex(pid))
        for name, values in soak.EDITS:
            for v in values:
                ps.to_value(name, v)


class LabConsole(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakePedal()

    def tearDown(self):
        self.tmp.cleanup()

    def pedal(self, lab):
        p = app.Pedal(app.Library(self.tmp.name), '/nonexistent.elf', lab=lab)
        p.serial = self.fake
        return p

    def test_off_by_default(self):
        with self.assertRaises(ValueError):
            self.pedal(False).job_lab_console(['Q'], 0.1)

    def test_allowlist(self):
        p = self.pedal(True)
        lines = p.job_lab_console(['Q', 'i075', 'sVST', '#300001'], 0.3)['lines']
        self.assertTrue(any(l.startswith('CODEC ') for l in lines), lines)   # the fake's answer to Q
        self.assertIn(b'!Q!i075!sVST!#300001', self.fake.writes)
        for bad in ('sPSF', 'sPSA', 'sPSW', 'q', 'sBTT', 'sBTI', 'sROM', 'U0', 'u1', 'i1000', 'Q!sPSF', '#30000', ''):
            before = len(self.fake.writes)
            with self.assertRaises(ValueError, msg=bad):
                p.job_lab_console(['Q', bad], 0.1)
            self.assertEqual(len(self.fake.writes), before, bad)     # nothing sent at all
        with self.assertRaises(ValueError):
            p.job_lab_console([], 0.1)


if __name__ == '__main__':
    unittest.main()
