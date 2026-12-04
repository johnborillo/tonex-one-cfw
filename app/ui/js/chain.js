// The signal chain: IN → GATE → COMP → [EQ] → AMP A/B (+ CAB A/B) → [EQ] → REVERB → OUT
import { h, svg, $ } from './ui.js';
import { S, param, amp, setParam, on, hasParams, supports } from './store.js';
import { P, EQ_BANDS } from './params.js';
import { stages, response } from './eqmath.js';

let sel = 'amp', selSlot = 0, onSelect = () => {};
let builtKey = '';
const B = {};                 // block refs: {el, led, sum, sub, meter}

const COLORS = { in: 'var(--c-in)', gate: 'var(--c-gate)', comp: 'var(--c-comp)', eq: 'var(--c-eq)', a: 'var(--c-a)', b: 'var(--c-b)', cab: 'var(--c-cab)', rev: 'var(--c-rev)', out: 'var(--c-out)' };

export function initChain(cb) {
  onSelect = cb;
  on('state', update);
  on('meters', meters);
}
export function select(id, slot) {
  sel = id; if (slot != null) selSlot = slot;
  for (const [k, b] of Object.entries(B)) b.el.classList.toggle('sel', k === id || (id === 'amp' && k === `amp${selSlot}`) || (id === 'cab' && k === `cab${selSlot}`));
  onSelect(sel, selSlot);
}
export const selection = () => [sel, selSlot];

function block(key, id, name, color, opts = {}) {
  const led = opts.toggle ? h('button.led', { title: `Switch ${name} on/off`, 'aria-label': `${name} on/off`,
    onclick: (e) => { e.stopPropagation(); const v = param(opts.toggle) ? 0 : 1; setParam(opts.toggle, v); update(); } }, h('i')) : null;
  const sum = h('div.bsum'), sub = h('div.bsub');
  const el = h(`div.block${opts.cls ? '.' + opts.cls : ''}`, { style: { '--bc': color }, tabindex: 0, role: 'button', 'aria-label': `${name}: edit`,
    onclick: () => select(id, opts.slot), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(id, opts.slot); } } },
    h('div.bhead', h('div.bname', opts.chip || null, name), led), sum, sub, opts.meter || null);
  B[key] = { el, led, sum, sub, meter: opts.meter };
  return el;
}
function mini(n) { return h('div.miniMeter', Array.from({ length: n }, () => h('i', h('b')))); }
const wire = (live = true) => h(`div.wire${live ? '.live' : ''}`);

function eqGhost(pos) {
  const g = h('div.slotghost', { title: pos ? 'Drop: EQ after the amp' : 'Drop: EQ before the amp' }, pos ? 'EQ after amp' : 'EQ before amp');
  g.addEventListener('dragover', (e) => { e.preventDefault(); g.classList.add('hot'); });
  g.addEventListener('dragleave', () => g.classList.remove('hot'));
  g.addEventListener('drop', (e) => { e.preventDefault(); g.classList.remove('hot'); setParam('eq_position', pos); build(true); });
  return g;
}
function eqBlock() {
  const el = block('eq', 'eq', 'EQ', COLORS.eq, { toggle: 'eq_on' });
  el.draggable = true;
  el.title = 'Drag to move the EQ before or after the amp';
  el.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/plain', 'eq'); e.dataTransfer.effectAllowed = 'move'; requestAnimationFrame(() => $('chain').classList.add('dragging-eq')); });
  el.addEventListener('dragend', () => $('chain').classList.remove('dragging-eq'));
  const curve = svg('svg', { viewBox: '0 0 100 30', preserveAspectRatio: 'none', style: 'width:100%;height:26px;display:block;margin-top:6px' },
    svg('line', { x1: 0, x2: 100, y1: 15, y2: 15, stroke: '#3a414d', 'stroke-width': 1, 'vector-effect': 'non-scaling-stroke' }),
    svg('path', { class: 'eqmini', stroke: 'var(--c-eq)', 'stroke-width': 1.6, fill: 'none', 'vector-effect': 'non-scaling-stroke' }));
  B.eq.sum.replaceWith(curve); B.eq.sum = curve;
  return el;
}

function lane(slot) {
  const c = slot ? COLORS.b : COLORS.a, L = 'AB'[slot];
  const chip = h('span.lanechip', { style: { background: c } }, L);
  return h(`div.lane#lane${slot}`,
    block(`amp${slot}`, 'amp', `Amp ${L}`, c, { cls: 'amp', slot, chip }),
    wire(),
    block(`cab${slot}`, 'cab', `Cab ${L}`, COLORS.cab, { cls: 'cab', slot, toggle: 'ir_on' }));
}
function fork(join) {
  const d = join ? ['M0 25 C 14 25, 12 50, 26 50', 'M0 75 C 14 75, 12 50, 26 50'] : ['M0 50 C 14 50, 12 25, 26 25', 'M0 50 C 14 50, 12 75, 26 75'];
  return svg('svg', { class: 'forksvg', viewBox: '0 0 26 100', preserveAspectRatio: 'none' },
    ...d.map((p, i) => svg('path', { d: p, class: `fk${i}`, stroke: '#4a5260', 'stroke-width': 2, fill: 'none', 'vector-effect': 'non-scaling-stroke' })));
}

export function build(force) {
  const pos = hasParams() ? (param('eq_position') ? 1 : 0) : 1;
  const key = `${pos}`;
  if (!force && key === builtKey) return update();
  builtKey = key;
  for (const k of Object.keys(B)) delete B[k];
  const chain = $('chain');
  chain.replaceChildren(
    block('in', 'in', 'Input', COLORS.in, { cls: 'io', meter: mini(1) }), wire(),
    block('gate', 'gate', 'Gate', COLORS.gate, { toggle: 'gate_on' }), wire(),
    block('comp', 'comp', 'Comp', COLORS.comp, { toggle: 'comp_on' }), wire(),
    pos === 0 ? eqBlock() : eqGhost(0), wire(),
    fork(false),
    h('div.lanes', lane(0), lane(1)),
    fork(true), wire(),
    pos === 1 ? eqBlock() : eqGhost(1), wire(),
    block('rev', 'rev', 'Reverb', COLORS.rev, { toggle: 'rev_on' }), wire(),
    block('out', 'out', 'Output', COLORS.out, { cls: 'io', meter: mini(2) }));
  select(sel, selSlot);
  update();
}

const f1 = (v) => (v == null ? '–' : `${v > 0 ? '+' : ''}${(+v).toFixed(1)}`);
function setLed(k, on) { const b = B[k]; if (!b) return; b.led && b.led.classList.toggle('on', !!on); b.el.classList.toggle('off', !on); }

export function update() {
  if (!S || !B.in) return;
  const ok = hasParams();
  if (ok && (param('eq_position') ? 1 : 0) !== +builtKey) return build();
  const mode = S.ui && S.ui.mode, bypass = !!(S.ui && S.ui.bypass);
  $('chain').classList.toggle('bypassed', bypass);
  // input
  B.in.sum.innerHTML = `<b>${S.audio && S.audio.input_gain_db != null ? f1(S.audio.input_gain_db) + ' dB' : 'Guitar'}</b>`;
  B.in.sub.textContent = S.audio && S.audio.input_gain_db != null ? 'input gain' : '';
  // gate / comp
  setLed('gate', ok && param('gate_on'));
  B.gate.sum.innerHTML = ok ? `<b>${Math.round(param('gate_threshold'))} dB</b> threshold` : '–';
  setLed('comp', ok && param('comp_on'));
  B.comp.sum.innerHTML = ok ? `<b>${Math.round(param('comp_ratio'))}:1</b> from ${Math.round(param('comp_threshold'))} dB` : '–';
  // eq
  const eqOk = ok && supports('eq_on');
  setLed('eq', eqOk && param('eq_on'));
  if (ok && !eqOk) B.eq.sub.textContent = 'needs new firmware';
  if (eqOk) {
    const e = { gains: EQ_BANDS.map((b) => param(b)), lc_on: param('eq_lowcut_on'), lc_hz: param('eq_lowcut_hz'), hc_on: param('eq_highcut_on'), hc_khz: param('eq_highcut') };
    const fr = Array.from({ length: 50 }, (_, i) => 20 * Math.pow(1000, i / 49));
    const r = response(stages(e), fr);
    B.eq.sum.querySelector('.eqmini').setAttribute('d', r.map((d, i) => `${i ? 'L' : 'M'}${(i * 100 / 49).toFixed(1)} ${(15 - Math.max(-14, Math.min(14, d)) * 15 / 15).toFixed(1)}`).join(''));
    B.eq.sub.textContent = param('eq_position') ? 'after the amp' : 'before the amp';
  }
  // amps and cabs
  for (const s of [0, 1]) {
    const slot = S.slots && S.slots[s], id = S.assigned && S.assigned[s];
    const cap = (S.library || []).find((c) => c.id === id);
    const name = slot && slot.valid ? slot.name : cap ? cap.name : null;
    const playing = mode === 'stereo' || mode === 'ab'[s];
    const lane = $(`lane${s}`);
    lane.classList.toggle('idle', !playing);
    B[`amp${s}`].sum.innerHTML = name ? `<b></b>` : '<span style="color:var(--muted)">Empty: click to pick a capture</span>';
    if (name) B[`amp${s}`].sum.firstChild.textContent = name;
    B[`amp${s}`].sub.textContent = !name ? '' : !playing ? 'not playing in this mode' : ok ? `Drive ${f1(amp(s, 'input_db'))} · Level ${f1(amp(s, 'output_db'))}` : '';
    const ir = S.irs && S.irs[s];
    const irOn = ok && supports('ir_on') && param('ir_on');
    setLed(`cab${s}`, irOn);
    B[`cab${s}`].sum.innerHTML = ir && ir.valid ? '<b></b>' : '<span style="color:var(--muted)">No cab IR</span>';
    if (ir && ir.valid) B[`cab${s}`].sum.firstChild.textContent = ir.name || 'IR';
    B[`cab${s}`].sub.textContent = ir && ir.valid && irOn ? `Mix ${Math.round(param('ir_mix'))} %` : (S.firmware_irs ? 'off' : 'needs EQ/IR firmware');
  }
  document.querySelectorAll('.forksvg').forEach((f) => {
    f.querySelector('.fk0').setAttribute('stroke', mode === 'b' ? '#2a2f37' : '#4a5260');
    f.querySelector('.fk1').setAttribute('stroke', mode === 'a' ? '#2a2f37' : '#4a5260');
  });
  // reverb / out
  setLed('rev', ok && param('rev_on'));
  B.rev.sum.innerHTML = ok ? `<b>Hall</b> ${(+param('rev_decay')).toFixed(1)} s` : '–';
  B.rev.sub.textContent = ok ? `Mix ${Math.round(param('rev_mix'))} dB` : '';
  // one amp is a mono signal on both sides, but the reverb (stereo by design) or a stereo cab IR
  // on the playing amp makes L and R differ, as the firmware does (dsp_fx_output)
  const sel = mode === 'b' ? 1 : 0, selIr = S.irs && S.irs[sel];
  const wide = mode === 'stereo' || (ok && !!param('rev_on')) || (ok && supports('ir_on') && !!param('ir_on') && selIr && selIr.valid && selIr.channels === 2);
  const ol = param('out_level');                  // saved pedal output above native: shown next to the mode
  B.out.sum.innerHTML = `<b>${!mode ? '–' : wide ? 'Stereo' : 'Mono'}</b>${ol ? ` ${f1(ol)}` : ''}`;
  B.out.el.title = !mode ? '' : mode === 'stereo' ? 'Amp A left, amp B right' : wide ? `Amp ${'AB'[sel]} on both sides; the ${param('rev_on') ? 'reverb' : 'stereo cab IR'} makes it stereo` : `Amp ${'AB'[sel]}, the same on both sides (turn on the reverb or load a stereo cab IR for width)`;
  B.out.sub.textContent = S.ui && S.ui.muted ? 'muted' : S.ui ? `${f1(S.ui.output_db)} dB` : '';
  B.out.el.classList.toggle('muted', !!(S.ui && S.ui.muted));
}

const pct = (db) => Math.max(0, Math.min(100, (db + 60) / 60 * 100));
function meters(m) {
  if (!B.in) return;
  const bi = B.in.meter.querySelectorAll('b'), bo = B.out.meter.querySelectorAll('b');
  bi[0].style.width = pct(m.in ?? -120) + '%';
  bo[0].style.width = pct(m.l ?? -120) + '%';
  bo[1].style.width = pct(m.r ?? -120) + '%';
  if (B.gate && m.gate != null) B.gate.sub.innerHTML = m.gate < 0 ? '' : m.gate ? '<span style="color:var(--good)">● open</span>' : '<span style="color:var(--muted)">● closed</span>';
  if (B.comp) B.comp.sub.textContent = m.gr != null && param('comp_on') ? `reducing ${Math.abs(m.gr).toFixed(1)} dB` : '';
}
