// App shell: top bar, pages, save flows, status.
import { $, h, toast, modal } from './ui.js';
import { S, on, start, run, setDirty, isDirty, hasParams, connected } from './store.js';
import { isMock } from './api.js';
import { initChain, build, select } from './chain.js';
import { mountEditor, setMode } from './editors.js';
import { initLibrary, addFiles } from './library.js';
import { initPedal } from './pedal.js';

const store = { get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } }, set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } } };

// ---- pages
function showPage(p) {
  document.querySelectorAll('.navbtn').forEach((b) => b.classList.toggle('on', b.dataset.page === p));
  document.querySelectorAll('.page').forEach((s) => s.classList.toggle('on', s.id === `page-${p}`));
  store.set('page', p);
}
document.querySelectorAll('.navbtn').forEach((b) => b.addEventListener('click', () => showPage(b.dataset.page)));

// ---- top bar
$('modeseg').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) setMode(b.dataset.mode); });
$('bypassbtn').addEventListener('click', () => { const v = !(S && S.ui && S.ui.bypass); S.ui.bypass = v; paint(); run('set_bypass', { on: v }); });
$('mutebtn').addEventListener('click', () => { const v = !(S && S.ui && S.ui.muted); S.ui.muted = v; paint(); run('set_mute', { muted: v }); });
const menu = $('savemenu');
$('savebtn').addEventListener('click', (e) => { e.stopPropagation(); menu.classList.toggle('open'); });
document.addEventListener('click', (e) => { if (!menu.contains(e.target)) menu.classList.remove('open'); });
$('savequick').addEventListener('click', () => { menu.classList.remove('open'); saveQuick(); });
$('savefull').addEventListener('click', () => { menu.classList.remove('open'); saveFull(); });
document.addEventListener('modechange', () => paint());

export async function saveQuick() {
  const r = await run('save_settings');
  if (r !== undefined) { setDirty(false); toast('Saved: the pedal powers up with these settings'); }
}
export async function saveFull() {
  const name = (s) => (S.slots && S.slots[s] && S.slots[s].valid ? S.slots[s].name : null);
  const ir = (s) => (S.irs && S.irs[s] && S.irs[s].valid ? S.irs[s].name : null);
  const li = (label, v) => h('li', h('b', label), ' ', v || h('span', { style: { color: 'var(--muted)' } }, 'empty'));
  const ok = await modal('Save amps, cab IRs and settings', [
    h('p', 'The pedal will power up with:'),
    h('ul', { style: { color: 'var(--text-2)', lineHeight: 1.7, margin: '4px 0 10px' } },
      li('Amp A:', name(0)), li('Amp B:', name(1)), S.firmware_irs ? li('Cab A:', ir(0)) : null, S.firmware_irs ? li('Cab B:', ir(1)) : null,
      li('Mode:', { a: 'Amp A', b: 'Amp B', stereo: 'A + B stereo' }[S.ui && S.ui.mode])),
    h('p.note', 'Takes about 3 minutes. The sound stops while it writes and the pedal restarts at the end. Keep it plugged in.'),
  ], [{ label: 'Cancel', value: false }, { label: 'Save to pedal', value: true, cls: 'primary' }]);
  if (!ok) return;
  const t0 = Date.now();
  const el = h('span.num', '0:00');
  const tick = setInterval(() => { const s = Math.round((Date.now() - t0) / 1000); el.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; }, 1000);
  const m = $('modal'), bg = $('modalbg');
  m.replaceChildren(h('h3', 'Saving to the pedal…'), h('p', h('span.spin'), ' Writing captures, cab IRs and settings. Do not unplug. ', el));
  bg.classList.add('open');
  const r = await run('save_to_pedal');
  clearInterval(tick); bg.classList.remove('open');
  if (r !== undefined) {
    setDirty(false);
    await modal('Saved', h('p', 'The pedal now powers up with these amps, cabs and settings. It restarts by itself; give it a few seconds to come back.'), [{ label: 'OK', value: true, cls: 'primary' }]);
  }
}

// ---- drop files anywhere
window.addEventListener('dragover', (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) e.preventDefault(); });
window.addEventListener('drop', (e) => {
  if (!e.dataTransfer || !e.dataTransfer.files.length) return;
  e.preventDefault();
  addFiles([...e.dataTransfer.files]);
});

// ---- paint shell from state
function paint() {
  if (!S) return;
  const dev = S.device;
  const dot = $('conndot'), text = $('conntext');
  dot.className = 'dot ' + ({ nam: 'ok', tonex: 'warn', loading: 'warn' }[dev] || 'bad');
  const fw = S.audio && S.audio.firmware ? ` · ${S.audio.firmware}` : '';
  text.textContent = { nam: `NAM running${fw}`, tonex: 'Stock ToneX firmware', absent: 'Pedal not connected', searching: 'Looking for the pedal…', loading: 'Pedal busy…' }[dev] || dev;
  $('conn').title = S.message || '';
  const mode = S.ui && S.ui.mode;
  const have = [0, 1].map((s) => !!(S.assigned && S.assigned[s] != null) || !!(S.slots && S.slots[s] && S.slots[s].valid));
  document.querySelectorAll('#modeseg button').forEach((b) => {
    b.classList.toggle('on', b.dataset.mode === mode);
    const ok = { a: have[0], b: have[1], stereo: have[0] && have[1] }[b.dataset.mode];
    b.disabled = !hasParams() || !ok;
    b.title = ok ? b.title.replace(/ \(load .*\)$/, '') : `${b.title.replace(/ \(load .*\)$/, '')} (load a capture first)`;
  });
  $('bypassbtn').classList.toggle('on', !!(S.ui && S.ui.bypass));
  $('mutebtn').classList.toggle('on', !!(S.ui && S.ui.muted));
  $('bypassbtn').disabled = $('mutebtn').disabled = !connected();
  $('savebtn').disabled = !connected() || !!S.busy;
  // banner
  const bn = $('rigbanner');
  let msg = null;
  if (dev === 'tonex') msg = [h('b', 'The pedal is running its stock ToneX firmware.'), ' Unplug it and plug it back in to start NAM (holding the footswitch for 5 s switches to ToneX until the next power-up).'];
  else if (dev === 'absent' || dev === 'searching') msg = [h('b', 'Pedal not connected.'), ' Plug the ToneX One into this PC by USB. The editor connects by itself.', isMock ? ' (demo mode)' : ''];
  else if (dev === 'loading') msg = [h('span.spin'), h('b', S.message || 'The pedal is busy…')];
  else if (dev === 'nam' && !hasParams()) msg = [h('b', 'This NAM firmware has no effects registry.'), ' Install the latest firmware to edit effects from here.'];
  bn.classList.toggle('show', !!msg);
  if (msg) bn.replaceChildren(...msg);
  // status bar
  $('busy').replaceChildren(...(S.busy ? [h('span.spin'), ' ', S.busy + '…'] : []));
  const sm = $('smsg');
  sm.className = 'grow' + (S.error ? ' err' : '');
  sm.textContent = S.error || S.message || '';
  const d = S.dsp || {};
  $('sstats').textContent = connected() ? [d.cpu != null ? `DSP ${d.cpu}%` : null, d.rate ? `${d.rate / 1000} kHz` : null, d.stereo ? 'stereo' : null, isMock ? 'DEMO' : null].filter(Boolean).join(' · ') : (isMock ? 'DEMO' : '');
}

// ---- boot
initChain((id, slot) => { store.set('sel', id); mountEditor(id, slot); });
initLibrary();
initPedal();
let built = false;
on('state', () => {
  paint();
  if (!built && S) { built = true; build(true); select(store.get('sel', 'amp'), 0); }
});
showPage(new URLSearchParams(location.search).get('page') || store.get('page', 'rig'));
start().then(() => { if (S && !built) { built = true; build(true); select(store.get('sel', 'amp'), 0); } paint(); });
const qs = new URLSearchParams(location.search);
if (qs.get('sel')) setTimeout(() => select(qs.get('sel'), +(qs.get('slot') || 0)), 50);
