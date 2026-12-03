// Demo pedal for previewing the UI in a browser (no Tauri): fake state, meters and spectrum.
import { P, EQ_BANDS, EQ_HZ } from './params.js';
import { stages, response } from './eqmath.js';

export function createMock(q) {
  const handlers = {};
  const emit = (ev, v) => (handlers[ev] || []).forEach((f) => f(JSON.parse(JSON.stringify(v))));
  const params = {};
  for (const [k, m] of Object.entries(P)) params[k] = m.def;
  Object.assign(params, { mode: 3, bypass: 0, gate_on: 1, comp_on: 0, rev_on: 1, eq_on: 1, ir_on: 1, eq_lowcut_on: 1, eq_lowcut_hz: 90,
    eq_highcut_on: 1, eq_highcut: 9, eq_250: -2.5, eq_500: -1.0, eq_1k: 1.5, eq_2k: 3.0, eq_4k: 1.0, rev_mix: -14, rev_decay: 2.4 });
  for (const s of ['a', 'b']) for (const k of ['level', 'drive', 'bass', 'treble']) params[`${s}_${k}`] = 0;
  params.a_drive = 2.5; params.b_level = -1.5; params.a_treble = 1.0;
  const lib = [
    { id: 'c1a2b3c4d5e6', name: 'Plexi Crunch 1968', file: 'x.nam', loudness: -14.2, added: 1764300000, input_db: 2.5, treble_db: 1.0 },
    { id: 'f00dfeed0001', name: 'Dumble ODS Clean', file: 'y.nam', loudness: -18.9, added: 1764310000, output_db: -1.5 },
    { id: 'abcdef012345', name: '5150 Lead Ch3 Tight', file: 'z.nam', loudness: -12.1, added: 1764320000 },
    { id: '0123456789ab', name: 'AC30 Top Boost', file: 'w.nam', loudness: -15.4, added: 1764330000 },
  ];
  const irs = [
    { id: 'ir0000000001', name: 'V30 4x12 SM57 Cap Edge', channels: 1, taps: 1024, added: 1764300000 },
    { id: 'ir0000000002', name: 'Greenback 2x12 Room', channels: 2, taps: 1024, added: 1764300100 },
    { id: 'ir0000000003', name: 'Blue 1x12 Ribbon', channels: 1, taps: 880, added: 1764300200 },
  ];
  const dev = q.get('device') || 'nam';
  const S = {
    device: dev, message: dev === 'nam' ? 'NAM firmware connected' : dev === 'tonex' ? 'Stock ToneX firmware running' : 'Pedal not found on USB',
    busy: null, error: null, meters: {}, firmware_spectrum: true, firmware_irs: true,
    dsp: { cpu: 68.6, rate: 48000, late: 0, mode: 'a2', stereo: true, pedal_mode: true, nam_model: 'a2lite' },
    audio: { firmware: 'b4753daf', fifo_errors: 0, input_gain_db: 6, out: 'ON', uptime_ms: 3723000 },
    ui: { mode: 'stereo', bypass: false, muted: false, output_db: 0, trim_db: 0 },
    calibration: {}, params, pedal_save: { op: 'F', save: '0', seq: '12' }, master: { on: true, layer: 0, frozen: false, volume_db: 0, drive_db: 0, bass_db: 1, treble_db: -0.5 },
    slots: { 0: { slot: 0, valid: true, active: true, name: 'Plexi Crunch 1968' }, 1: { slot: 1, valid: true, active: true, name: 'Dumble ODS Clean' } },
    irs: { 0: { slot: 'a', valid: true, name: 'V30 4x12 SM57 Cap Edge', taps: 1024 }, 1: { slot: 'b', valid: true, name: 'Greenback 2x12 Room', taps: 1024 } },
    library: lib, assigned: { 0: 'c1a2b3c4d5e6', 1: 'f00dfeed0001' }, ir_library: irs, ir_assigned: { 0: 'ir0000000001', 1: 'ir0000000002' },
    library_mode: 'stereo', library_root: 'C:\\Users\\you\\tonex\\nam_library', boot: {},
  };
  if (dev !== 'nam') { S.params = {}; S.slots = {}; S.irs = {}; }
  // ?fw=old: the installed slot-A firmware before EQ/IR (no eq_*/ir_* params, no analyzer)
  const oldFw = new URLSearchParams(location.search).get('fw') === 'old';
  if (oldFw) { for (const k of Object.keys(params)) if (/^(eq_|ir_|mode$|bypass$)/.test(k)) delete params[k]; S.firmware_irs = false; S.firmware_spectrum = false; S.irs = {}; }
  const pushState = () => emit('state', S);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const findCap = (id) => lib.find((c) => c.id === id);
  let spxOn = false, t0 = performance.now();

  async function busy(label, ms, fn) {
    S.busy = label; pushState(); await sleep(ms); S.busy = null; fn && fn(); pushState();
  }
  const cmds = {
    get_state: () => S,
    set_param: async ({ name, value }) => { await sleep(25); if (!(name in params)) throw `the pedal did not accept ${name} = ${value}`; params[name] = value; if (name === 'bypass') S.ui.bypass = !!value; pushState(); return null; },
    set_mode: async ({ mode }) => { await sleep(30); S.ui.mode = mode; params.mode = { a: 1, b: 2, stereo: 3 }[mode]; S.library_mode = mode; pushState(); return null; },
    set_bypass: async ({ on }) => { S.ui.bypass = on; params.bypass = on ? 1 : 0; pushState(); return null; },
    set_mute: async ({ muted }) => { S.ui.muted = muted; pushState(); return null; },
    set_output: async ({ db }) => { S.ui.output_db = db; pushState(); return null; },
    set_amp: async (a) => {
      const id = S.assigned[a.slot]; if (!id) throw `load a capture into amp ${'AB'[a.slot]} first`;
      const c = findCap(id), side = 'ab'[a.slot];
      if (a.native) for (const k of ['input_db', 'output_db', 'bass_db', 'treble_db']) delete c[k];
      for (const [k, j] of [['inputDb', 'input_db'], ['outputDb', 'output_db'], ['bassDb', 'bass_db'], ['trebleDb', 'treble_db']]) if (a[k] != null) c[j] = a[k];
      for (const [k, r] of [['input_db', 'drive'], ['output_db', 'level'], ['bass_db', 'bass'], ['treble_db', 'treble']]) params[`${side}_${r}`] = c[k] || 0;
      await sleep(30); pushState(); return null;
    },
    fx_reset: async () => { for (const [k, m] of Object.entries(P)) if (!['eq_position'].includes(k)) params[k] = m.def; await sleep(200); pushState(); return params; },
    save_settings: () => busy('Saving settings on the pedal', 700, () => { S.pedal_save = { op: 'F', save: '0', seq: String(+S.pedal_save.seq + 1) }; S.message = `Settings saved on the pedal (flash), #${S.pedal_save.seq}`; }),
    save_to_pedal: () => busy('Saving amps to the pedal', 4000, () => { S.message = 'Amps saved: the pedal now powers up with them'; }),
    load_slot: ({ slot, id }) => busy('Uploading capture', 1500, () => { S.assigned[slot] = id; S.slots[slot] = { slot, valid: true, active: true, name: findCap(id).name }; }),
    remove_slot: ({ slot }) => busy('Removing', 300, () => { delete S.assigned[slot]; S.slots[slot] = { slot, valid: false }; if (S.ui.mode === 'stereo' || S.ui.mode === 'ab'[slot]) S.ui.mode = null; }),
    rename_capture: async ({ id, name }) => { findCap(id).name = name; for (const s of [0, 1]) if (S.assigned[s] === id) S.slots[s].name = name; pushState(); return null; },
    delete_capture: async ({ id }) => { lib.splice(lib.findIndex((c) => c.id === id), 1); for (const s of [0, 1]) if (S.assigned[s] === id) delete S.assigned[s]; pushState(); return null; },
    add_capture: async ({ filename }) => { await sleep(300); const e = { id: Math.random().toString(16).slice(2, 14), name: filename.replace(/\.nam$/i, ''), loudness: -15, added: Date.now() / 1000 }; lib.push(e); pushState(); return e; },
    add_ir: async ({ filename }) => { await sleep(200); const e = { id: Math.random().toString(16).slice(2, 14), name: filename.replace(/\.wav$/i, ''), channels: 1, taps: 1024, added: Date.now() / 1000 }; irs.push(e); pushState(); return e; },
    ir_load: ({ slot, id }) => busy('Uploading cab IR', 600, () => { S.ir_assigned[slot] = id; S.irs[slot] = { slot: 'ab'[slot], valid: true, name: irs.find((i) => i.id === id).name, taps: 1024 }; }),
    ir_remove: ({ slot }) => busy('Removing', 300, () => { delete S.ir_assigned[slot]; S.irs[slot] = { slot: 'ab'[slot], valid: false }; }),
    ir_rename: async ({ id, name }) => { irs.find((i) => i.id === id).name = name; pushState(); return null; },
    ir_delete: async ({ id }) => { irs.splice(irs.findIndex((i) => i.id === id), 1); pushState(); return null; },
    ir_response: async ({ id, freqs }) => {
      const seed = id.charCodeAt(id.length - 1);
      return [freqs.map((f) => {
        const lf = Math.log2(f / 1000);
        return -12 * Math.pow(Math.max(0, Math.log2(90 / f)), 1.3) + 3 * Math.exp(-((lf - 1.3) ** 2) * 3) + 2 * Math.sin(lf * 4 + seed)
          - 30 * Math.pow(Math.max(0, Math.log2(f / 5200)), 1.2) + 1.5 * Math.sin(lf * 11 + seed);
      })];
    },
    back_to_tonex: () => busy('Switching to ToneX', 1200, () => { S.device = 'tonex'; S.message = 'Stock ToneX firmware running (unplug and replug the pedal for NAM)'; }),
    spectrum: async ({ on }) => { spxOn = on; return null; },
    refresh: async () => { pushState(); return null; },
    calibrate_measure: async ({ seconds }) => { await busy('Measuring your playing', seconds * 1000); S.calibration = { peak: -14.6, measuring: false, current_gain_db: S.audio.input_gain_db, recommended_gain_db: 9 }; pushState(); return S.calibration; },
    calibrate_apply: async ({ gainDb }) => { await busy('Setting input gain', 400, () => { S.audio.input_gain_db = gainDb; }); return null; },
    help_markdown: async () => '## Footswitch\n\n| Do this | What happens |\n|---|---|\n| **Tap** | Next mode: A → B → Stereo |\n| **ALT + tap** | Bypass on / off |\n| **ALT + footswitch 2 s** | Save settings |\n\n(Demo: the app shows docs/GESTURES.md here.)',
    kit_info: () => ({ kit: 'C:\\Users\\you\\tonex', python: 'C:\\Users\\you\\AppData\\Local\\Programs\\Python\\Python312\\python.exe', library: S.library_root, version: '0.1.0 (demo)' }),
    reload_library: () => S,
  };

  // meters ~30/s: a strummed guitar envelope
  if (dev === 'nam') setInterval(() => {
    const t = (performance.now() - t0) / 1000, ph = t % 2.2, env = Math.exp(-ph * 2.2);
    const inDb = -44 + 34 * env + 2 * Math.random();
    const thr = params.gate_threshold, open = inDb > thr;
    const outDb = S.ui.muted ? -120 : -30 + 24 * env + 2 * Math.random();
    const c = params.comp_on ? Math.min(0, -(Math.max(0, inDb - params.comp_threshold)) * (1 - 1 / params.comp_ratio)) : 0;
    S.meters = { in: inDb, l: outDb, r: outDb - 1.5, clips: 0, gr: Math.round(c * 10) / 10, gate: params.gate_on ? (open ? 1 : 0) : -1 };
    emit('meters', S.meters);
  }, 33);

  // spectrum frames ~10/s while asked for
  const freqs = Array.from({ length: 120 }, (_, i) => 20 * Math.pow(2, i / 12));
  setInterval(() => {
    if (!spxOn || dev !== 'nam' || oldFw) return;
    const t = (performance.now() - t0) / 1000, ph = t % 2.2, env = Math.exp(-ph * 1.6);
    const f0s = [82.4, 110, 146.8, 196, 246.9, 329.6];
    const post = params.eq_position === 1;
    const before = freqs.map((f) => {
      let p = 0;
      for (const f0 of f0s) for (let h = 1; h <= 40; h++) {
        const fh = f0 * h; if (fh > 16000) break;
        const d = Math.log2(f / fh) * 12;
        const amp = post ? Math.pow(h, -0.7) * (fh < 5500 ? 1 : Math.pow(5500 / fh, 4)) * (fh > 400 && fh < 3000 ? 2.2 : 1) : Math.pow(h, -1.3);
        p += amp * amp * Math.exp(-d * d * 0.8);
      }
      const db = 10 * Math.log10(p * env * env + 1e-12) - (post ? 22 : 30) + 1.5 * (Math.random() - 0.5);
      return Math.max(db, -96 + 4 * Math.random() - (f > 10000 ? 6 : 0));
    });
    const e = { gains: EQ_BANDS.map((b) => params[b]), lc_on: params.eq_lowcut_on, lc_hz: params.eq_lowcut_hz, hc_on: params.eq_highcut_on, hc_khz: params.eq_highcut };
    const resp = params.eq_on ? response(stages(e), freqs) : freqs.map(() => 0);
    const enc = (db) => Math.max(0, Math.min(240, Math.round(2 * (db + 120))));
    emit('spectrum', { seq: Math.floor(t * 10), pos: params.eq_position, eq: params.eq_on, before: before.map(enc), after: before.map((d, i) => enc(d + resp[i])) });
  }, 100);

  return {
    async invoke(cmd, args) {
      const f = cmds[cmd];
      if (!f) throw `demo: no command ${cmd}`;
      return f(args || {});
    },
    async listen(ev, fn) { (handlers[ev] ||= []).push(fn); return () => {}; },
  };
}
export { EQ_HZ };
