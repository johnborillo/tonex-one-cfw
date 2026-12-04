// App state: the latest pedal snapshot plus local edits still on their way to the pedal.
import { invoke, listen, errText } from './api.js';
import { toast } from './ui.js';

export let S = null;
const subs = { state: new Set(), meters: new Set(), spectrum: new Set() };
export const on = (ev, fn) => { subs[ev].add(fn); return () => subs[ev].delete(fn); };
const fire = (ev, v) => subs[ev].forEach((f) => { try { f(v); } catch (e) { console.error(e); } });

// ---- optimistic values: what the user set wins over pedal reports for a moment
const local = new Map();          // key -> {v, t}
const HOLD_MS = 1500;
const pend = new Map(), flying = new Set();
export function localValue(key, pedalValue) {
  const l = local.get(key);
  if (l && (flying.has(key) || pend.has(key) || performance.now() - l.t < HOLD_MS)) return l.v;
  return pedalValue;
}
export const param = (name) => localValue(name, S && S.params ? S.params[name] : undefined);
export const amp = (slot, key) => {
  const side = 'ab'[slot], reg = { input_db: 'drive', output_db: 'level', bass_db: 'bass', treble_db: 'treble' }[key];
  return localValue(`amp:${slot}:${key}`, S && S.params ? S.params[`${side}_${reg}`] : undefined);
};

// ---- unsaved changes: anything that changes what a Save would store
let dirty = false;
export const isDirty = () => dirty;
export function setDirty(b) { dirty = b; document.getElementById('savewrap').classList.toggle('dirty', b); }

function send(key, call) {
  pend.set(key, call);
  pump(key);
}
async function pump(key) {
  if (flying.has(key) || !pend.has(key)) return;
  const call = pend.get(key); pend.delete(key); flying.add(key);
  try { await call(); } catch (e) { toast(errText(e), 'err'); local.delete(key); fire('state', S); }
  finally { flying.delete(key); if (pend.has(key)) pump(key); else local.set(key, { ...(local.get(key) || {}), t: performance.now() }); }
}
export function setParam(name, value) {
  if (hasParams() && !supports(name)) {
    if (performance.now() - lastFwToast > 4000) { lastFwToast = performance.now(); toast(`The firmware on the pedal has no ${needFw(name)} yet: install the latest NAM firmware first.`, 'warn'); }
    return;
  }
  local.set(name, { v: value, t: performance.now() });
  setDirty(true);
  send(name, () => invoke('set_param', { name, value }));
}
export function setAmp(slot, key, value) {
  local.set(`amp:${slot}:${key}`, { v: value, t: performance.now() });
  setDirty(true);
  const arg = { input_db: 'inputDb', output_db: 'outputDb', bass_db: 'bassDb', treble_db: 'trebleDb' }[key];
  send(`amp:${slot}:${key}`, () => invoke('set_amp', { slot, [arg]: value }));
}
export function setOutput(db) {
  local.set('output', { v: db, t: performance.now() });
  send('output', () => invoke('set_output', { db }));
}
export const output = () => localValue('output', S && S.ui ? S.ui.output_db : 0);

/** run a command, toast errors; returns the result or undefined */
export async function run(cmd, args, okText) {
  try {
    const r = await invoke(cmd, args);
    if (okText) toast(okText);
    return r;
  } catch (e) {
    toast(errText(e), 'err');
    return undefined;
  }
}
export async function refreshState() {
  try { S = await invoke('get_state'); fire('state', S); } catch (e) { console.error(e); }
}

export async function start() {
  await listen('state', (s) => { S = s; fire('state', S); });
  await listen('meters', (m) => { if (S) S.meters = m; fire('meters', m); });
  await listen('spectrum', (f) => fire('spectrum', f));
  await refreshState();
  setInterval(() => { if (!S) refreshState(); }, 1000);
}
export const connected = () => !!(S && S.device === 'nam');
export const hasParams = () => !!(S && S.params && Object.keys(S.params).length);
/** the firmware on the pedal knows this parameter (its PRM report lists only what it has) */
export const supports = (name) => hasParams() && (!/^(eq_|ir_|out_level)/.test(name) || name in S.params);
const needFw = (name) => (/^eq_/.test(name) ? 'EQ' : /^ir_/.test(name) ? 'cab IR' : name === 'out_level' ? 'output level setting' : name);
let lastFwToast = -1e9;
