// Editors shown under the chain for the selected block.
import { h, svg, knob, $, toast, modal, confirmBox, clamp } from './ui.js';
import { S, param, amp, setParam, setAmp, setOutput, output, run, on, hasParams, supports, connected, setDirty } from './store.js';
import { P, AMP, OUTPUT } from './params.js';
import { invoke } from './api.js';
import { mountEq } from './eqview.js';
import { pickFiles } from './library.js';

const TITLES = {
  in: ['Input', 'var(--c-in)', 'Your guitar into the pedal'],
  gate: ['Noise gate', 'var(--c-gate)', 'Silences hiss and hum between notes'],
  comp: ['Compressor', 'var(--c-comp)', 'Evens out your picking dynamics before the amp'],
  eq: ['EQ', 'var(--c-eq)', '10-band graphic EQ with low and high cut'],
  amp: ['Amps', 'var(--c-amp)', 'NAM captures on the pedal: A and B'],
  cab: ['Cab IRs', 'var(--c-cab)', 'Speaker cabinet impulse responses after each amp'],
  rev: ['Reverb', 'var(--c-rev)', 'Stereo hall after everything else'],
  out: ['Output', 'var(--c-out)', 'What leaves the pedal'],
};
const TOGGLE = { gate: 'gate_on', comp: 'comp_on', eq: 'eq_on', cab: 'ir_on', rev: 'rev_on' };

let cur = null, offState = null, offMeters = null;

export function mountEditor(id, slot) {
  if (cur && cur.destroy) cur.destroy();
  offState && offState(); offMeters && offMeters();
  const box = $('editor');
  const [title, color, hint] = TITLES[id];
  const tbtn = TOGGLE[id] ? h('button.toggle', { onclick: () => { setParam(TOGGLE[id], param(TOGGLE[id]) ? 0 : 1); refresh(); } }, h('span.led'), 'On') : null;
  const extra = h('div.row', { style: { marginLeft: 'auto' } });
  const body = h('div.edbody');
  box.style.setProperty('--bc', color);
  box.replaceChildren(h('div.edhead', h('h2', h('span.chip'), title), h('span.hint', hint), extra, tbtn), body);
  const ed = { gate: gateEd, comp: compEd, eq: mountEq, amp: ampEd, cab: cabEd, rev: revEd, in: inEd, out: outEd }[id](body, { slot, extra });
  function refresh() {
    if (!S) return;
    if (tbtn) {
      const v = !!param(TOGGLE[id]);
      tbtn.classList.toggle('on', v); tbtn.lastChild.textContent = v ? 'On' : 'Off';
      tbtn.disabled = !hasParams() || !supports(TOGGLE[id]);
      body.classList.toggle('fxoff', !v);
    }
    ed.update && ed.update();
  }
  cur = ed;
  offState = on('state', refresh);
  offMeters = ed.meters ? on('meters', ed.meters) : null;
  refresh();
}

// ---- helpers
function pk(name, extra = {}) {
  const m = P[name];
  const k = knob({ ...m, ...extra, value: param(name) ?? m.def, onInput: (v) => setParam(name, v) });
  k.update = () => { k.set(param(name)); k.disable(!hasParams()); };
  return k;
}
const upd = (ks) => ks.forEach((k) => !k.busy && k.update());
function offline(body) {
  if (connected() && hasParams()) return null;
  return h('div.note', { style: { marginBottom: '12px' } }, 'Connect the pedal with the NAM firmware running to edit this.');
}

// ---- gate
function gateEd(body) {
  const ks = [pk('gate_threshold', { big: true }), pk('gate_range')];
  const bar = h('div.gatebar', h('b'), h('i'));
  const st = h('span.gatestate', h('span.dot'), h('span', 'Gate off'));
  const lvl = h('span.num', { style: { color: 'var(--muted)', fontSize: '12px' } });
  body.append(h('div.cols', { style: { gridTemplateColumns: 'auto 1fr' } },
    h('div.card', h('h3', 'Settings'), h('div.knobs', ks.map((k) => k.el))),
    h('div.card', h('h3', 'What the gate sees', h('span.tag', 'live')),
      h('div.row', { style: { justifyContent: 'space-between', marginBottom: '8px' } }, st, lvl), bar,
      h('div.row', { style: { justifyContent: 'space-between', fontSize: '11px', color: 'var(--faint)', marginTop: '4px' } }, h('span', '-90 dB'), h('span', '-45'), h('span', '0 dB')),
      h('p.note', 'Play and stop: the bar is your guitar level, the white line the threshold. Set the threshold just above the hiss you hear when you stop playing. ', h('b', 'Range'), ' is how far down it turns the noise (-80 dB ≈ silent; -20 dB just quieter, more natural).'))));
  const x = (db) => clamp((db + 90) / 90 * 100, 0, 100);
  return {
    update() { upd(ks); bar.querySelector('i').style.left = x(param('gate_threshold') ?? -60) + '%'; },
    meters(m) {
      bar.querySelector('b').style.width = x(m.in ?? -120) + '%';
      lvl.textContent = m.in > -119 ? `input ${m.in.toFixed(0)} dB` : '';
      const s = m.gate == null || m.gate < 0 ? 'Gate off' : m.gate ? 'Open: you are playing' : 'Closed: silencing noise';
      st.lastChild.textContent = s; st.firstChild.className = 'dot' + (m.gate > 0 ? ' open' : '');
    },
  };
}

// ---- compressor
function compEd(body) {
  const ks = [pk('comp_threshold', { big: true }), pk('comp_ratio'), pk('comp_makeup')];
  const W = 220, H = 180, lo = -60;
  const X = (db) => (db - lo) / -lo * W, Y = (db) => H - (db - lo) / -lo * H;
  const curve = svg('path', { stroke: 'var(--c-comp)', 'stroke-width': 2.5, fill: 'none' });
  const dot = svg('circle', { r: 5, fill: '#fff', stroke: 'var(--c-comp)', 'stroke-width': 2 });
  const grid = [];
  for (let d = -60; d <= 0; d += 12) grid.push(svg('line', { x1: X(d), x2: X(d), y1: 0, y2: H, stroke: '#1f242b' }), svg('line', { y1: Y(d), y2: Y(d), x1: 0, x2: W, stroke: '#1f242b' }));
  const pic = svg('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: 'viz' }, ...grid,
    svg('line', { x1: 0, y1: H, x2: W, y2: 0, stroke: '#3a414d', 'stroke-dasharray': '4 4' }), curve, dot);
  const gr = h('div.grbar', h('b')), grv = h('div.mlab.num', '0.0');
  body.append(h('div.cols', { style: { gridTemplateColumns: 'auto 1fr' } },
    h('div.card', h('h3', 'Settings'), h('div.knobs', ks.map((k) => k.el))),
    h('div.card', h('h3', 'In → out', h('span.tag', 'live')),
      h('div.row', { style: { alignItems: 'flex-start', gap: '18px' } }, pic,
        h('div', { style: { textAlign: 'center' } }, gr, grv, h('div.mlab', 'reduction')),
        h('p.note', { style: { margin: 0, maxWidth: '260px' } }, 'The dot is your playing right now. Above the threshold the line bends: louder picking comes out only a little louder. ',
          h('b', 'Makeup'), ' brings the level back up. Try 4:1 from -24 dB for a smooth, sustaining feel.')))));
  let out = (i) => i;
  return {
    update() {
      upd(ks);
      const t = param('comp_threshold') ?? -24, r = param('comp_ratio') ?? 4, mk = param('comp_makeup') ?? 0;
      out = (i) => (i < t ? i : t + (i - t) / r) + mk;
      curve.setAttribute('d', `M${X(lo)} ${Y(Math.max(lo, out(lo)))} L${X(t)} ${Y(out(t))} L${X(0)} ${Y(Math.min(0, out(0)))}`);
    },
    meters(m) {
      const i = clamp(m.in ?? -120, lo, 0), o = out(i);
      dot.setAttribute('cx', X(i)); dot.setAttribute('cy', Y(clamp(o, lo, 0)));
      dot.style.opacity = m.in > lo ? 1 : 0.2;
      const g = Math.abs(m.gr || 0);
      gr.firstChild.style.height = clamp(g / 20 * 100, 0, 100) + '%'; grv.textContent = g < 0.05 ? '0.0 dB' : `-${g.toFixed(1)} dB`;
    },
  };
}

// ---- reverb
function revEd(body) {
  const main = ['rev_mix', 'rev_decay', 'rev_tone', 'rev_predelay'].map((n, i) => pk(n, { big: i < 2 }));
  const tail = ['rev_mod', 'rev_mod_rate', 'rev_low'].map((n) => pk(n));
  body.append(h('div.cols', { style: { gridTemplateColumns: '1.3fr 1fr' } },
    h('div.card', h('h3', 'Hall', h('span.tag', 'stereo')), h('div.knobs', main.map((k) => k.el))),
    h('div.card', h('h3', 'Tail character'), h('div.knobs', tail.map((k) => k.el)))),
    h('p.note', { style: { marginTop: '12px' } }, 'The last effect in the chain, after the amps and cabs. ', h('b', 'Mix'),
      ' -20 dB is subtle, -10 dB obvious. ', h('b', 'Tone'), ' darkens the tail; ', h('b', 'Low decay'), ' above 1× lets the bass ring longer (warmer), below 1× keeps it tight.'));
  const ks = [...main, ...tail];
  return { update() { upd(ks); } };
}

// ---- picker (capture / IR)
export function picker(o) {
  const btn = h('button.pickbtn'), list = h('div.picklist'), el = h('div.picker', btn, list);
  let items = [], current = null, kb = 0;
  const close = () => { el.classList.remove('open'); document.removeEventListener('pointerdown', outside, true); };
  const outside = (e) => { if (!el.contains(e.target)) close(); };
  btn.addEventListener('click', () => {
    if (el.classList.toggle('open')) { document.addEventListener('pointerdown', outside, true); fill(''); setTimeout(() => list.querySelector('input')?.focus(), 0); } else close();
  });
  function fill(q) {
    const inp = h('input', { placeholder: o.search || 'Search…', value: q, oninput: (e) => { fill(e.target.value); const i = list.querySelector('input'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); },
      onkeydown: (e) => {
        const its = [...list.querySelectorAll('.it')];
        if (e.key === 'ArrowDown') { kb = Math.min(its.length - 1, kb + 1); e.preventDefault(); }
        else if (e.key === 'ArrowUp') { kb = Math.max(0, kb - 1); e.preventDefault(); }
        else if (e.key === 'Enter') { its[kb] && its[kb].click(); return; }
        else if (e.key === 'Escape') { close(); return; }
        its.forEach((x, i) => x.classList.toggle('kb', i === kb));
      } });
    const f = items.filter((c) => !q || c.name.toLowerCase().includes(q.toLowerCase()));
    kb = 0;
    list.replaceChildren(...[inp,
      ...f.map((c, i) => h(`div.it${i === 0 ? '.kb' : ''}`, { onclick: () => { close(); if (c.id !== current) o.onPick(c); } },
        c.id === current ? h('span', { style: { color: 'var(--good)' } }, '●') : h('span', { style: { width: '10px' } }),
        h('span', c.name), o.badges ? o.badges(c) : null, h('small', o.meta ? o.meta(c) : ''))),
      f.length ? null : h('div.empty', { style: { padding: '12px' } }, items.length ? 'Nothing matches' : o.emptyLib),
      h('div.sep'),
      h('div.it', { onclick: () => { close(); o.onAdd(); } }, h('span', { style: { color: 'var(--accent)' } }, '+'), o.addLabel),
      current && o.onRemove ? h('div.it', { onclick: () => { close(); o.onRemove(); }, style: { color: 'var(--bad)' } }, h('span', '×'), o.removeLabel) : null].filter(Boolean));
  }
  return {
    el,
    update(its, cur, name, meta) {
      items = its; current = cur;
      btn.classList.toggle('empty', !name);
      btn.replaceChildren(h('div', h('div.pn', name || o.empty), h('div.pm', meta || '')), h('span.chev', '▾'));
      btn.disabled = !!o.disabled && o.disabled();
    },
  };
}

// ---- amps
function ampEd(body, { slot }) {
  const cards = [0, 1].map((s) => {
    const L = 'AB'[s], col = s ? 'var(--c-b)' : 'var(--c-a)';
    const pick = picker({
      empty: 'No capture: choose one', search: 'Search captures…', addLabel: 'Add captures from files…', removeLabel: `Empty amp ${L}`,
      emptyLib: 'The library is empty: add .nam files', meta: (c) => (c.loudness != null ? `${(+c.loudness).toFixed(1)} LUFS` : ''),
      badges: (c) => [0, 1].filter((x) => S.assigned && S.assigned[x] === c.id).map((x) => h(`span.badge.${'ab'[x]}`, 'AB'[x])),
      onPick: (c) => run('load_slot', { slot: s, id: c.id }, `${c.name} loaded into amp ${L}`).then(() => setDirty(true)),
      onAdd: () => pickFiles('.nam'),
      onRemove: () => run('remove_slot', { slot: s }, `Amp ${L} emptied`),
    });
    const ks = Object.entries(AMP).map(([key, m]) => {
      const k = knob({ ...m, big: key === 'input_db' || key === 'output_db', color: col, value: amp(s, key) ?? 0, onInput: (v) => setAmp(s, key, v) });
      k.update = () => { k.set(amp(s, key)); k.disable(!hasParams() || !(S.assigned && S.assigned[s] != null)); };
      return k;
    });
    const tag = h('span.tag');
    const native = h('button.btn.small.ghost', { title: 'Back to how the capture was made (all four at 0 dB)', onclick: () => run('set_amp', { slot: s, native: true }, `Amp ${L} back to native`) }, 'Reset to native');
    const card = h('div.card', { style: { '--bc': col } },
      h('h3', h('span.lanechip', { style: { background: col } }, L), `Amp ${L}`, tag, h('span', { style: { marginLeft: 'auto' } }, native)),
      pick.el, h('div.knobs', { style: { marginTop: '16px' } }, ks.map((k) => k.el)));
    return { card, pick, ks, tag, s };
  });
  const modeRow = h('div.row.wrap');
  body.append(offline(body) || '', h('div.cols', cards.map((c) => c.card)), h('div.row.wrap', { style: { marginTop: '14px', justifyContent: 'space-between' } }, modeRow,
    h('span.note', 'Drive, level, bass and treble belong to each capture and are saved with it. Tip: double-click a knob to zero it, Shift-drag for fine moves.')));
  if (slot != null) cards[slot].card.scrollIntoView({ block: 'nearest' });
  return {
    update() {
      const mode = S.ui && S.ui.mode;
      for (const c of cards) {
        const id = S.assigned && S.assigned[c.s], sl = S.slots && S.slots[c.s];
        const cap = (S.library || []).find((x) => x.id === id);
        const name = sl && sl.valid ? sl.name : cap ? cap.name : null;
        const where = connected() ? 'on the pedal' : 'last loaded';
        c.pick.update(S.library || [], id, name, name ? (cap && cap.loudness != null ? `loudness ${(+cap.loudness).toFixed(1)} LUFS · ${where}` : where) : 'Pick a NAM capture from your library');
        const playing = mode === 'stereo' || mode === 'ab'[c.s];
        c.tag.textContent = !name ? 'empty' : mode === 'stereo' ? (c.s ? 'right' : 'left') : playing ? 'playing' : 'standby';
        c.card.classList.toggle('dim', !!name && !playing);
        upd(c.ks);
      }
      const have = [0, 1].map((s) => !!(S.assigned && S.assigned[s] != null));
      modeRow.replaceChildren(h('span.note', 'Mode:'), ...[['a', 'Amp A in both ears', have[0]], ['b', 'Amp B in both ears', have[1]], ['stereo', 'A left + B right', have[0] && have[1]]].map(([m, t, ok]) =>
        h(`button.btn.small${mode === m ? '.primary' : ''}`, { disabled: !ok || !hasParams(), onclick: () => setMode(m) }, t)));
    },
  };
}
export async function setMode(m) {
  S.ui.mode = m;
  document.dispatchEvent(new Event('modechange'));
  setDirty(true);
  await run('set_mode', { mode: m });
}

// ---- cab IRs
const irCache = new Map();
function irPlot(canvas, id) {
  const ctx = canvas.getContext('2d'), dpr = devicePixelRatio || 1;
  const W = canvas.clientWidth || 400, H = canvas.clientHeight || 120;
  canvas.width = W * dpr; canvas.height = H * dpr; ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, H);
  const fx = (f) => Math.log(f / 20) / Math.log(1000) * W, fy = (d) => 10 + (6 - d) / 46 * (H - 20);
  ctx.strokeStyle = '#1c2026'; ctx.fillStyle = '#5c6470'; ctx.font = '10px system-ui';
  for (const f of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) { ctx.beginPath(); ctx.moveTo(fx(f), 0); ctx.lineTo(fx(f), H); ctx.stroke(); ctx.fillText(f >= 1000 ? f / 1000 + 'k' : f, fx(f) + 3, H - 4); }
  for (const d of [0, -20, -40]) { ctx.beginPath(); ctx.moveTo(0, fy(d)); ctx.lineTo(W, fy(d)); ctx.stroke(); }
  if (!id) { ctx.fillStyle = '#5c6470'; ctx.font = '12px system-ui'; ctx.fillText('No IR loaded', 12, 22); return; }
  const freqs = Array.from({ length: 160 }, (_, i) => 20 * Math.pow(1000, i / 159));
  const draw = (r) => {
    r.forEach((ch, ci) => {
      const mx = Math.max(...ch);
      ctx.beginPath();
      ch.forEach((d, i) => { const x = fx(freqs[i]), y = fy(clamp(d - mx, -40, 6)); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
      ctx.strokeStyle = ci ? 'rgba(192,132,252,.5)' : '#c084fc'; ctx.lineWidth = 2; ctx.stroke();
      if (!ci) { ctx.lineTo(W, H); ctx.lineTo(0, H); ctx.closePath(); ctx.fillStyle = 'rgba(192,132,252,.08)'; ctx.fill(); }
    });
  };
  if (irCache.has(id)) return draw(irCache.get(id));
  invoke('ir_response', { id, freqs }).then((r) => { irCache.set(id, r); draw(r); }).catch(() => {});
}
function cabEd(body) {
  const mix = pk('ir_mix', { big: true });
  const cards = [0, 1].map((s) => {
    const L = 'AB'[s];
    const pick = picker({
      empty: 'No cab IR: choose one', search: 'Search IRs…', addLabel: 'Add IRs (.wav) from files…', removeLabel: `Remove IR ${L}`, emptyLib: 'No IRs yet: add .wav files',
      meta: (c) => `${c.channels > 1 ? 'stereo' : 'mono'} · ${c.taps} taps`,
      badges: (c) => [0, 1].filter((x) => S.ir_assigned && S.ir_assigned[x] === c.id).map((x) => h(`span.badge.${'ab'[x]}`, 'AB'[x])),
      onPick: async (c) => { await run('ir_load', { slot: s, id: c.id }, `${c.name} loaded as cab ${L}`); setDirty(true); if (!param('ir_on')) setParam('ir_on', 1); },
      onAdd: () => pickFiles('.wav'),
      onRemove: () => run('ir_remove', { slot: s }, `Cab ${L} removed`),
      disabled: () => !S.firmware_irs,
    });
    const lvl = pk(s ? 'ir_b_level' : 'ir_a_level', { color: 'var(--c-cab)' });
    const cv = h('canvas.irplot');
    const tag = h('span.tag');
    const card = h('div.card', h('h3', h('span.lanechip', { style: { background: s ? 'var(--c-b)' : 'var(--c-a)' } }, L), `Cab ${L}`, tag, h('span.note', { style: { marginLeft: 'auto', fontWeight: 400 } }, `after amp ${L}`)),
      h('div.row', { style: { alignItems: 'flex-start', gap: '16px' } }, h('div', { style: { flex: 1 } }, pick.el, cv), lvl.el));
    return { s, pick, lvl, cv, tag, card, shown: undefined };
  });
  const warn = h('div.note', { style: { marginBottom: '12px', color: 'var(--warn)', display: 'none' } }, 'The firmware on the pedal has no cab IR support yet: install the EQ/IR firmware first.');
  body.append(warn, h('div.row', { style: { alignItems: 'flex-start', gap: '16px' } },
    h('div.card', { style: { width: '170px', flex: 'none', textAlign: 'center' } }, h('h3', 'Both cabs'), h('div.knobs', { style: { justifyContent: 'center' } }, mix.el)),
    h('div.cols', { style: { flex: 1 } }, cards.map((c) => c.card))),
    h('p.note', { style: { marginTop: '12px' } }, 'IRs are 48 kHz .wav files up to 1024 taps (21 ms); longer ones are trimmed and all are matched in loudness. ',
      'One amp playing uses its own cab; in stereo, cab A is on the left and cab B on the right. A stereo IR with one amp makes the output stereo. ',
      h('b', 'Mix'), ' at 100 % is the cab only; lower blends in the amp with no cab. The curve is the cab\'s frequency response.'));
  const ro = new ResizeObserver(() => cards.forEach((c) => { c.shown = undefined; }));
  cards.forEach((c) => ro.observe(c.cv));
  return {
    update() {
      warn.style.display = S.firmware_irs || !connected() ? 'none' : 'block';
      mix.update();
      for (const c of cards) {
        const ir = S.irs && S.irs[c.s], id = S.ir_assigned && S.ir_assigned[c.s];
        const e = (S.ir_library || []).find((x) => x.id === id);
        const name = ir && ir.valid ? ir.name : null;
        c.pick.update(S.ir_library || [], id, name, name ? `${e && e.channels > 1 ? 'stereo' : 'mono'} · ${ir.taps || (e && e.taps) || 1024} taps${connected() ? ' · on the pedal' : ''}` : 'Pick a cabinet IR');
        c.tag.textContent = name ? (param('ir_on') ? 'on' : 'off') : 'empty';
        if (!c.lvl.busy) c.lvl.update();
        const want = name && e ? id : null;
        if (c.shown !== want) { c.shown = want; requestAnimationFrame(() => irPlot(c.cv, want)); }
      }
    },
    destroy() { ro.disconnect(); },
  };
}

// ---- meters (vertical) shared by input/output
const MIN = -60;
function vmeter(label) {
  const b = h('b'), i = h('i'), m = h('div.vmeter', b, i);
  const v = h('div.mlab.num', '–');
  let hold = -120, holdT = 0;
  return {
    el: h('div', { style: { display: 'flex', flexDirection: 'column', alignItems: 'center' } }, m, v, h('div.mlab', label)),
    set(db, clip) {
      const p = clamp((db - MIN) / -MIN * 100, 0, 100);
      b.style.height = p + '%';
      const now = performance.now();
      if (db > hold || now - holdT > 1500) { hold = db; holdT = now; }
      i.style.bottom = clamp((hold - MIN) / -MIN * 100, 0, 100) + '%';
      v.textContent = hold > -119 ? hold.toFixed(1) : '–';
      m.classList.toggle('clip', !!clip);
    },
  };
}
function scale() {
  return h('div.mscale', { style: { height: '180px' } }, [0, -6, -12, -24, -36, -48, -60].map((d) => h('span', { style: { bottom: ((d - MIN) / -MIN * 100) + '%' } }, d)));
}

// ---- input
function inEd(body) {
  const m = vmeter('IN');
  const gain = h('div.num', { style: { fontSize: '28px', fontWeight: 650 } }, '–');
  const res = h('div.note');
  const btn = h('button.btn.primary', { onclick: calibrate }, 'Calibrate input…');
  body.append(h('div.cols', { style: { gridTemplateColumns: 'auto 1fr' } },
    h('div.card', h('h3', 'Level'), h('div.meterbox', scale(), m.el)),
    h('div.card', h('h3', 'Input gain'), gain, h('p.note', 'The pedal\'s analog input gain. Set it once so your hardest playing peaks around -6 dB on the meter: too low adds noise, too high clips. ',
      'Calibration listens while you play your loudest chords and picks the right gain for your guitar.'), h('div.row', btn), res)));
  async function calibrate() {
    const go = await modal('Calibrate input', [h('p', 'For the next 6 seconds, play the loudest you ever will: hard strums with your hottest pickup and volume up.'),
      h('p.note', 'Nothing changes until you confirm the result.')], [{ label: 'Cancel', value: false }, { label: 'Start listening', value: true, cls: 'primary' }]);
    if (!go) return;
    const r = await run('calibrate_measure', { seconds: 6 });
    if (!r) return;
    const ok = await modal('Calibration result', [h('p', `Loudest peak: ${(+r.peak).toFixed(1)} dBFS at ${r.current_gain_db} dB gain.`),
      h('p', h('b', `Recommended input gain: ${r.recommended_gain_db} dB`), r.recommended_gain_db === r.current_gain_db ? ' (no change needed)' : '')],
      [{ label: 'Keep current', value: false }, { label: `Use ${r.recommended_gain_db} dB`, value: true, cls: 'primary' }]);
    if (ok) await run('calibrate_apply', { gainDb: r.recommended_gain_db }, `Input gain set to ${r.recommended_gain_db} dB`);
  }
  return {
    update() { gain.textContent = S.audio && S.audio.input_gain_db != null ? `${S.audio.input_gain_db > 0 ? '+' : ''}${S.audio.input_gain_db} dB` : '–'; btn.disabled = !connected() || !!S.busy; },
    meters(x) { m.set(x.in ?? -120, (x.in ?? -120) > -0.5); },
  };
}

// ---- output
function outEd(body) {
  const l = vmeter('L'), r = vmeter('R');
  const k = knob({ ...OUTPUT, big: true, value: output(), onInput: (v) => setOutput(v) });
  const lvl = pk('out_level', { big: true });
  const preset = (v, t) => h('button.btn.small', { onclick: () => { setParam('out_level', v); lvl.set(v); } }, t);
  const presets = [preset(0, 'Native (0 dB)'), preset(18, 'Line level (+18 dB)')];
  const lvlNote = h('p.note');
  const clips = h('span.num');
  body.append(h('div.cols', { style: { gridTemplateColumns: 'auto 1fr 1fr' } },
    h('div.card', h('h3', 'Level'), h('div.meterbox', scale(), l.el, r.el)),
    h('div.card', h('h3', 'Pedal output'), h('div.knobs', lvl.el),
      h('div.row', { style: { gap: '8px', marginTop: '8px' } }, ...presets),
      h('p.note', 'Saved in the pedal (Save settings). 0 dB is the native capture level: right for headphones and an amp\'s input. ',
        'Through an effects loop or into a line input, turn it up toward +18 dB (line level). The pedal\'s big knob still works on top.'),
      lvlNote),
    h('div.card', h('h3', 'Volume'), h('div.knobs', k.el),
      h('p.note', 'A volume trim while you work in the app (it is not stored in the pedal). The amps play at their native capture level, the same for every capture, so switching captures does not jump in volume. ',
        'On stage, the pedal\'s big knob is the master volume.'), h('p.note', 'Clipped samples since power-up: ', clips))));
  return {
    update() {
      if (!k.busy) k.set(output()); k.disable(!connected());
      const ok = connected() && supports('out_level');
      if (!lvl.busy) lvl.update();
      lvl.disable(!ok); presets.forEach((b) => { b.disabled = !ok; });
      lvlNote.textContent = connected() && hasParams() && !supports('out_level') ? 'Needs the latest NAM firmware on the pedal.' : '';
    },
    meters(x) { l.set(x.l ?? -120); r.set(x.r ?? -120); clips.textContent = x.clips ?? 0; },
  };
}
export { confirmBox, toast };
