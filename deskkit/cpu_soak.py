#!/usr/bin/env python3
"""CPU ceiling soak (plan 2026-12-02, phase 1): how much CPU the pedal can really use.

    python cpu_soak.py --elf passthrough-soak.elf --output-dir soak-1     (pedal plugged in, desk app closed)

RAM only: nothing is written to flash (settings saves go to the RAM test area). Needs captures in
both A and B of the flash bank. Unplug/replug afterwards returns to the installed NAM.

1. Loads the ELF into RAM, plays your two amps in stereo with the worst real settings: gate,
   compressor, hall at maximum (mod 100, rate 3x, low 2x, decay 10 s, tone 20 kHz, wet 0 dB,
   pre-delay 39 ms), per-amp bass/treble on, the EQ with every stage on (post), two 1024-tap cab IRs
   (RAM uploads, 80% wet); production kernel mask 0x7f; output muted.
2. Starts the desktop app (nam_app.py --lab, test-memory saves) and reads its event stream as an
   open browser page does, so the app polls the pedal the whole time.
3. Measures the real worst block cost, then adds busy cycles (!iNNN) to reach each LEVEL % of the
   400,000-cycle block at maximum, MINUTES per level. The last run repeats the highest level with
   a live edit every few seconds and a settings save every minute (the highest passing level).
4. Pass per run = zero late/skipped blocks, guard trips, SAI RX/TX errors and resets (uptime never
   goes back, the device never drops). New cap = the highest passing level minus 5.
Everything goes to OUTPUT_DIR (summary.json, samples.jsonl, app.log).
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
DEADLINE = 400000
# worst real settings: (registry id, value); see fw/dsp/pedal_params.h
WORST = [(0x20, 1), (0x21, -90), (0x28, 1), (0x29, -60), (0x2A, 20), (0x2B, 24),
         (0x36, 100), (0x37, 30), (0x38, 20), (0x32, 100), (0x33, 20), (0x31, 0), (0x34, 39), (0x30, 1),
         (0x12, 120), (0x13, 120), (0x1A, 120), (0x1B, 120),
         # EQ: every stage on, post (two channels), when the firmware has it (older images refuse the ids)
         (0x42, 1), (0x43, 80), (0x44, 1), (0x45, 65), *[(0x48 + i, g) for i, g in enumerate((35, -60, 120, -120, 77, -5, 90, -110, 60, 120))],
         (0x41, 1), (0x40, 1),
         # cab IRs: two 1024-tap IRs uploaded during set-up (RAM), 80% wet so the dry share runs too
         (0x59, 80), (0x5A, 0), (0x5B, 0), (0x58, 1)]
# edits during the edit run: (app name, two values near the worst case), cycled
EDITS = [('rev_decay', (9.5, 10)), ('rev_tone', (19, 20)), ('rev_mix', (-1, 0)), ('rev_mod', (90, 100)),
         ('comp_threshold', (-55, -60)), ('gate_threshold', (-85, -90)), ('a_bass', (11, 12)), ('b_treble', (11, 12)),
         ('eq_1k', (-11.9, 12)), ('eq_highcut', (6, 6.5)), ('ir_mix', (79, 80)), ('ir_b_level', (-0.5, 0))]


def token(pid, value):
    return f'#{pid:02x}{value & 0xFFFF:04x}'


def fields(line):
    return dict(re.findall(r'(\w+)=(\S+)', line))


def padding_kcycles(level_percent, real_max_cycles):
    """Busy kcycles so that real worst + padding reaches the level (the injector spins first)."""
    k = round((level_percent / 100 * DEADLINE - real_max_cycles) / 1000)
    if -4 <= k < 0:
        return 0              # the real load is already up to 1 point above the level: run it unpadded
    if not 0 <= k <= 600:
        raise ValueError(f'level {level_percent}% needs {k} kcycles of padding (0..600)')
    return k



def baseline_max(samples):
    """Largest proc_max among status samples that parsed (an empty read counts as nothing)."""
    return max((x['proc_max'] for x in samples if isinstance(x.get('proc_max'), int)), default=0)


def check_baseline(real_max, floor=100000):
    """Two amps with every effect cannot cost under 25% of a block: a lower reading is a failed read,
    and padding from it would overload the pedal instead of testing a level."""
    if real_max < floor:
        raise SystemExit(f'baseline worst block {real_max} cycles is not plausible (< {floor}): stopping, nothing padded')


def edit_level(runs, levels):
    """The edit run repeats the highest passing level (it gates that level); the lowest if none passed."""
    passed = [lv for lv in levels if runs.get(str(lv), {}).get('passed')]
    return max(passed) if passed else min(levels)

def status(lines):
    """Counters from one status burst (Q + sVST): DSP, [a, AUDIO and KS lines."""
    s = {}
    for line in lines:
        f = fields(line)
        if line.startswith('DSP '):
            for k in ('late', 'skipped', 'unpublished', 'guard', 'load', 'proc_max'):
                if f.get(k, '').isdigit():
                    s[k] = int(f[k])
            s['proc'] = f.get('proc')
        elif line.startswith('[a '):
            m = re.search(r'err rx=(\d+) tx=(\d+)', line)
            if m:
                s['rx'], s['tx'] = int(m[1]), int(m[2])
        elif line.startswith('AUDIO '):
            if f.get('uptime_ms', '').isdigit():
                s['uptime_ms'] = int(f['uptime_ms'])
        elif line.startswith('KS '):
            for k in ('proc_avg', 'proc_max', 'isr_max'):
                if f.get(k, '').isdigit():
                    s['ks_' + k] = int(f[k])
        elif line.startswith('LOOP '):                         # longest main-loop pass (watchdog: 8 s)
            for k in ('max_ms', 'tud', 'rx', 'ticks', 'status'):
                if f.get(k, '').isdigit():
                    s['loop_' + k] = int(f[k])
            s['loop_last_rx'] = f.get('last_rx')
        elif line.startswith('LOOP2 '):                        # longest single command, USB send waits
            for k in ('byte_max_ms', 'bytes_max', 'send_max_ms', 'timeouts', 'drops'):
                if f.get(k, '').isdigit():
                    s['loop2_' + k] = int(f[k])
            s['loop2_byte_tag'] = f.get('byte_tag')
    return s


NEED = ('late', 'guard', 'rx', 'tx', 'uptime_ms', 'load', 'skipped', 'proc_max')


def complete(sample):
    """A sample with every counter judge() needs."""
    return all(k in sample for k in NEED)


def judge(samples, load_kcycles, floor_cycles=0):
    """Pass/fail of one run from its status samples (first sample = the start). A run whose worst
    block stays under floor_cycles never reached its level (e.g. the pedal reset into other firmware)."""
    good = [x for x in samples if complete(x)]
    if len(good) < 2:
        return {'passed': False, 'why': ['too few complete status samples']}
    incomplete = sum(1 for x in samples if not complete(x) and not x.get('dropped'))
    a, z = good[0], good[-1]
    why = []
    for k in ('late', 'guard', 'rx', 'tx'):
        if z[k] != a[k]:
            why.append(f'{k} +{z[k] - a[k]}')
    if any(x['skipped'] for x in good[1:]):
        why.append(f'skipped {max(x["skipped"] for x in good)}')
    if any(y['uptime_ms'] < x['uptime_ms'] for x, y in zip(good, good[1:])):
        why.append('reset (uptime went back)')
    if any(x['load'] != load_kcycles * 1000 for x in good):
        why.append('load injector was cleared (guard trip or mode restart)')
    if incomplete * 4 > len(samples):                          # too many unread samples to judge the run
        why.append(f'{incomplete} of {len(samples)} status samples incomplete')
    if any(not str(x.get('proc', '')).startswith('nam') for x in good):   # the pedal reports e.g. "nam+0dB"
        why.append('amps stopped')
    if any(x.get('dropped') for x in samples):
        why.append('pedal dropped off USB / app lost it')
    peak = max(x.get('proc_max', 0) for x in good)
    if peak < floor_cycles:
        why.append(f'level not reached (worst block {100 * peak / DEADLINE:.1f}%)')
    return {'passed': not why, 'why': why, 'max_percent': round(100 * peak / DEADLINE, 2),
            'samples': len(samples), 'incomplete': incomplete, 'deltas': {k: z[k] - a[k] for k in ('late', 'guard', 'rx', 'tx')}}


def lost_image(run):
    """After a reset or a USB drop the pedal runs its flash firmware, not the soak image: stop."""
    return any(w.startswith(('reset', 'pedal dropped')) for w in run.get('why', []))


def new_cap(results, levels):
    """Highest passing level (all lower levels passing too) minus 5, never below 70; 70 if none passes."""
    best = None
    for lv in sorted(levels):
        if not results.get(str(lv), {}).get('passed'):
            break
        best = lv
    return 70 if best is None else max(70, best - 5)


class App:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'
        self.events = 0
        self.stop = threading.Event()

    def get(self, path, timeout=5):
        return json.loads(urllib.request.urlopen(self.base + path, timeout=timeout).read())

    def post(self, path, body, timeout=30):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(), {'Content-Type': 'application/json'})
        try:
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b'{}') | {'http': e.code}

    def console(self, *tokens, seconds=1.0):
        r = self.post('/api/lab/console', {'tokens': list(tokens), 'seconds': seconds})
        if not r.get('ok'):
            raise RuntimeError(f'lab console {tokens}: {r}')
        return r['result']['lines']

    def browser(self):
        """Read /api/events like the open page (the app snapshots ~20x per second)."""
        while not self.stop.is_set():
            try:
                with urllib.request.urlopen(self.base + '/api/events', timeout=10) as r:
                    for raw in r:
                        if self.stop.is_set():
                            return
                        if raw.startswith(b'data: '):
                            self.events += 1
            except OSError:
                time.sleep(1.0)


def main():
    import serial
    import desk_load as loader
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--elf', default='passthrough-dev.elf')
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--levels', default='75,80,85', help='percent of the block at maximum')
    ap.add_argument('--minutes', type=float, default=30.0, help='per level, and for the edit run')
    ap.add_argument('--sample-seconds', type=float, default=10.0)
    ap.add_argument('--port', type=int, default=8799)
    ap.add_argument('--no-load', action='store_true', help='use an already RAM-loaded image')
    ap.add_argument('--spectrum', action='store_true', help='the app keeps the EQ analyzer streaming (~10 frames/s) throughout')
    a = ap.parse_args()
    levels = [int(v) for v in a.levels.split(',')]
    a.output_dir.mkdir(parents=True, exist_ok=False)
    result = {'elf': a.elf, 'levels': levels, 'minutes': a.minutes, 'deadline_cycles': DEADLINE, 'runs': {}}
    samples_file = (a.output_dir / 'samples.jsonl').open('a')

    def save():
        (a.output_dir / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')

    # 1. image + worst settings over our own serial (the app is not running yet)
    if not a.no_load:
        loader.load(a.elf)
    loader.wait(lambda: loader.port_for(0xCAFE) is not None, 30, 'NAM firmware (USB cafe:4007)')
    time.sleep(1.0)
    with serial.Serial(loader.port_for(0xCAFE), 115200, timeout=0.1) as s:
        s.dtr = True

        def send(*tokens, wait=0.5):
            s.reset_input_buffer()
            s.write(''.join('!' + t for t in tokens).encode())
            return loader.read_for(s, wait)
        send('O0', '~48', wait=2.5)
        send('l-18', 'z999', 's+00', 'r0', 'm1', wait=0.8)       # RAM auto-reset after 999 min from boot (a full soak is > 2 h)
        send('sNOR', wait=1.0)                                 # ROM NOR driver for flash READS (no write)
        bank = send('sCBL', wait=3.0)
        m = re.search(r'BANK src=flash result=(\w+) mode=(\d+) count=(\d+)', bank)
        if not m or m[1] != 'ok' or m[3] != '2':
            raise SystemExit('needs captures in both A and B of the flash bank: ' + bank[-200:])
        send('sO7f', 'sA2S', 'r0', 'm1', wait=1.5)
        if 'IRSLOT {' in send('sULS', wait=0.8):               # firmware with cab IRs: the two longest
            from kernel_lab import lab_ir_payload, upload_ir
            for slot in (0, 1):
                upload_ir(s, slot, lab_ir_payload(slot, 1))
            result['irs'] = True
        send(*[token(p, v) for p, v in WORST], wait=1.0)
        result['bank_crc_ok'] = True

    # 2. the desktop app, polling as usual; this script reads its event stream like the page
    app_log = (a.output_dir / 'app.log').open('w')
    proc = subprocess.Popen([sys.executable, str(HERE / 'nam_app.py'), '--lab', '--no-browser', '--test-memory-saves',
                             *(['--lab-spectrum'] if a.spectrum else []),
                             '--port', str(a.port), '--library', str(a.output_dir / 'library')],
                            stdout=app_log, stderr=subprocess.STDOUT, cwd=str(HERE))
    app = App(a.port)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                st = app.get('/api/state')
                if st.get('device') == 'nam' and st.get('params'):
                    break
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise SystemExit('the app did not connect to the pedal')
            time.sleep(0.5)
        threading.Thread(target=app.browser, daemon=True).start()
        params = app.get('/api/state')['params']
        result['settings'] = {k: params.get(k) for k in ('gate_on', 'comp_on', 'rev_on', 'rev_decay', 'rev_mod', 'rev_mod_rate',
                                                         'rev_low', 'rev_tone', 'rev_mix', 'rev_predelay', 'mode')}

        def sample(run):
            x = {}
            try:
                # At ~85% CPU the pedal's status dump can arrive after a short window and then goes to
                # the app's own poller, so read for 3 s and retry until every counter is in.
                for _ in range(3):
                    x.update(status(app.console('Q', 'sVST', seconds=3.0)))
                    if complete(x):
                        break
            except Exception as error:                         # the app lost the pedal: a failure
                x = {'dropped': str(error)}
            x.update(t=round(time.time(), 1), run=run, events=app.events)
            if a.spectrum:
                try:
                    x['spectrum'] = app.get('/api/state').get('lab_spectrum')
                except OSError:
                    pass
            samples_file.write(json.dumps(x) + '\n'); samples_file.flush()
            return x

        # 3. the real worst cost (60 s, sampled every 10 s: the app caps one console call at 10 s),
        #    then each level. An unreadable baseline stops the soak instead of padding from zero.
        app.console('i000', seconds=0.3)                        # no padding; resets the block statistics
        real_max, end = 0, time.monotonic() + (60.0 if a.minutes >= 5 else 5.0)
        while time.monotonic() < end:
            app.console('Q', seconds=min(10.0, max(0.0, end - time.monotonic())))
            real_max = max(real_max, baseline_max([sample('baseline') for _ in range(3)]))
        result['baseline'] = {'proc_max': real_max, 'max_percent': round(100 * real_max / DEADLINE, 2)}
        print('real worst block:', result['baseline'], flush=True)
        save()
        check_baseline(real_max)
        save()

        def run(name, level, edits):
            k = padding_kcycles(level, real_max)
            app.console(f'i{k:03d}', seconds=0.3)              # also resets the block statistics
            xs, end, n, last_save = [sample(name)], time.monotonic() + 60 * a.minutes, 0, time.monotonic() - 40   # first save after ~20 s
            saves, edit_errors = 0, []
            while time.monotonic() < end:
                tick = time.monotonic() + a.sample_seconds
                while time.monotonic() < tick:
                    if edits:
                        pname, vals = EDITS[n % len(EDITS)]
                        r = app.post('/api/param', {'name': pname, 'value': vals[(n // len(EDITS)) % 2]})
                        if not r.get('ok'):
                            edit_errors.append(r.get('error'))
                        n += 1
                        if time.monotonic() - last_save > 60:
                            r = app.post('/api/pedal/save_settings', {})
                            saves += bool(r.get('ok'))
                            if not r.get('ok'):
                                edit_errors.append(r.get('error'))
                            last_save = time.monotonic()
                        time.sleep(3.0)
                    else:
                        time.sleep(min(1.0, max(0.0, tick - time.monotonic())))
                xs.append(sample(name))
            j = judge(xs, k, (level - 3) / 100 * DEADLINE)
            j.update(level=level, padding_kcycles=k, app_events=app.events)
            if a.spectrum:
                j['spectrum'] = xs[-1].get('spectrum')
            if edits:
                j.update(edits=n, saves=saves, edit_errors=edit_errors[:10])
                if edit_errors or not saves:
                    j['passed'] = False
                    j['why'].append('edits/saves failed')
            app.console('i000', seconds=0.3)
            return j

        for lv in levels:
            result['runs'][str(lv)] = run(str(lv), lv, False)
            print(lv, json.dumps(result['runs'][str(lv)]), flush=True)
            save()
            if lost_image(result['runs'][str(lv)]):
                result['stopped'] = f'the pedal reset or dropped off USB at {lv}%: later levels and the edit run not run'
                result['new_cap_percent'] = new_cap(result['runs'], levels)
                save()
                print('STOPPED:', result['stopped'], '- NEW CAP:', result['new_cap_percent'], '%', flush=True)
                return
        top = edit_level(result['runs'], levels)               # the highest level that passed
        result['runs']['edits'] = run('edits', top, True)
        print('edits', json.dumps(result['runs']['edits']), flush=True)
        results = dict(result['runs'])
        if not results['edits']['passed']:
            results[str(top)] = dict(results[str(top)], passed=False)   # the edit run gates the top level
        result['new_cap_percent'] = new_cap(results, levels)
        save()
        print('NEW CAP:', result['new_cap_percent'], '% (then check a clean power-up: unplug and replug)', flush=True)
    finally:
        app.stop.set()
        try:
            app.console('i000', 'O0', seconds=0.3)
        except Exception:
            pass
        proc.terminate()
        samples_file.close()
        save()
    print('Saved:', a.output_dir / 'summary.json')


if __name__ == '__main__':
    main()
