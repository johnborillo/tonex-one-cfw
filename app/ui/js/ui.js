// Small UI kit: element builder, knob, toasts, modal dialogs.
export const $ = (id) => document.getElementById(id);

/** h('div.card#x', {attrs/handlers}, ...children) */
export function h(tag, props, ...kids) {
  const m = tag.match(/^([a-z0-9]+)?((?:[.#][\w-]+)*)$/i);
  const el = document.createElement(m[1] || 'div');
  for (const part of (m[2] || '').match(/[.#][\w-]+/g) || []) {
    if (part[0] === '.') el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  if (props && (typeof props !== 'object' || props instanceof Node || Array.isArray(props))) { kids.unshift(props); props = null; }
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'html') el.innerHTML = v;
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
export function svg(tag, attrs, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
  for (const c of kids.flat()) if (c) el.append(c);
  return el;
}
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

// ---------- knob
const A0 = -135, A1 = 135;
function polar(cx, cy, r, deg) { const a = (deg - 90) * Math.PI / 180; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; }
function arc(cx, cy, r, d0, d1) {
  if (Math.abs(d1 - d0) < 0.01) d1 = d0 + 0.01;
  const [x0, y0] = polar(cx, cy, r, Math.min(d0, d1)), [x1, y1] = polar(cx, cy, r, Math.max(d0, d1));
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 ${Math.abs(d1 - d0) > 180 ? 1 : 0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}
/**
 * knob({label, min, max, step, def, fmt, value, color, big, help, onInput(v), onChange(v)})
 * Drag up/down (Shift = fine), mouse wheel, double-click = default, click the value to type one.
 */
export function knob(o) {
  const step = o.step || 1, range = o.max - o.min;
  const bip = o.min < 0 && o.max > 0;
  let value = o.value ?? o.def ?? o.min, disabled = false, dragging = false;
  const track = svg('path', { d: arc(32, 32, 25, A0, A1), stroke: '#333a45', 'stroke-width': 5, fill: 'none', 'stroke-linecap': 'round' });
  const fill = svg('path', { stroke: o.color || 'var(--bc, var(--accent))', 'stroke-width': 5, fill: 'none', 'stroke-linecap': 'round' });
  const cap = svg('circle', { cx: 32, cy: 32, r: 18, fill: 'url(#kgrad)', stroke: '#0a0c10', 'stroke-width': 1 });
  const ptr = svg('line', { x1: 32, y1: 32, x2: 32, y2: 17, stroke: '#f2f3f5', 'stroke-width': 2.5, 'stroke-linecap': 'round' });
  const s = svg('svg', { viewBox: '0 0 64 64', role: 'slider', tabindex: 0, 'aria-label': o.label },
    svg('defs', {}, (() => { const g = svg('radialGradient', { id: 'kgrad', cx: '40%', cy: '30%', r: '75%' }); g.append(svg('stop', { offset: '0%', 'stop-color': '#4a515d' }), svg('stop', { offset: '100%', 'stop-color': '#1d2127' })); return g; })()),
    track, fill, cap, ptr);
  const kv = h('div.kval', { title: 'Click to type a value' });
  const el = h('div.knob', { title: o.help ? `${o.label}: ${o.help}\nDrag, scroll or type. Double-click: ${o.fmt ? o.fmt(o.def ?? o.min) : o.def}` : '' },
    s, h('div.kl', o.label), kv);
  if (o.big) el.classList.add('big');
  const deg = (v) => A0 + (A1 - A0) * (v - o.min) / range;
  function draw() {
    const d = deg(value), z = bip ? deg(0) : A0;
    fill.setAttribute('d', arc(32, 32, 25, z, d));
    const [x, y] = polar(32, 32, 15, d);
    ptr.setAttribute('x2', x.toFixed(2)); ptr.setAttribute('y2', y.toFixed(2));
    kv.textContent = o.fmt ? o.fmt(value) : String(value);
    s.setAttribute('aria-valuenow', value);
  }
  const snapv = (v) => { v = clamp(Math.round(v / step) * step, o.min, o.max); return +v.toFixed(step < 1 ? (step < 0.1 ? 2 : 1) : 0); };
  function set(v, fire) {
    v = snapv(v);
    if (v === value) return;
    value = v; draw();
    if (fire) o.onInput && o.onInput(v);
  }
  let startY = 0, startV = 0, moved = false;
  s.addEventListener('pointerdown', (e) => {
    if (disabled || o.readOnly) return;
    s.setPointerCapture(e.pointerId); dragging = true; moved = false; startY = e.clientY; startV = value; e.preventDefault();
  });
  s.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const dy = startY - e.clientY;
    if (Math.abs(dy) > 1) moved = true;
    set(startV + dy * range / (e.shiftKey ? 900 : 180), true);
  });
  const end = () => { if (dragging) { dragging = false; if (moved) o.onChange && o.onChange(value); } };
  s.addEventListener('pointerup', end); s.addEventListener('pointercancel', end);
  s.addEventListener('wheel', (e) => {
    if (disabled || o.readOnly) return;
    e.preventDefault();
    const n = e.deltaY < 0 ? 1 : -1, st = e.shiftKey ? step : Math.max(step, +(range / 48).toPrecision(1));
    set(value + n * st, true); o.onChange && o.onChange(value);
  }, { passive: false });
  s.addEventListener('dblclick', () => { if (disabled || o.readOnly || o.def == null) return; set(o.def, true); o.onChange && o.onChange(value); });
  s.addEventListener('keydown', (e) => {
    if (disabled || o.readOnly) return;
    const k = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 10, PageDown: -10 }[e.key];
    if (k) { e.preventDefault(); set(value + k * step * (e.shiftKey ? 1 : (range / step > 60 ? 5 : 1)), true); o.onChange && o.onChange(value); }
  });
  kv.addEventListener('click', () => {
    if (disabled || o.readOnly) return;
    const inp = h('input', { value: String(value), style: { width: '62px', background: 'transparent', border: 0, textAlign: 'center', outline: 'none' } });
    kv.textContent = ''; kv.append(inp); inp.focus(); inp.select();
    const done = (ok) => {
      if (ok) { const v = parseFloat(inp.value.replace(',', '.')); if (isFinite(v)) { set(v, true); o.onChange && o.onChange(value); } }
      draw();
    };
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') inp.blur(); if (e.key === 'Escape') { inp.dataset.cancel = 1; inp.blur(); } });
    inp.addEventListener('blur', () => done(!inp.dataset.cancel));
  });
  draw();
  return {
    el,
    get value() { return value; },
    get busy() { return dragging || kv.querySelector('input') != null; },
    set(v) { if (!dragging && v != null && isFinite(v)) { value = snapv(v); draw(); } },
    flash() { el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash'); },
    disable(b) { disabled = b; el.classList.toggle('dis', !!b); },
  };
}

// ---------- toasts / modal
export function toast(text, kind = 'ok', ms = 4200) {
  const t = h('div.toast', text);
  if (kind !== 'ok') t.classList.add(kind);
  $('toasts').append(t);
  setTimeout(() => { t.style.transition = 'opacity .3s'; t.style.opacity = 0; setTimeout(() => t.remove(), 320); }, kind === 'err' ? ms * 1.8 : ms);
}
export function modal(title, body, buttons) {
  return new Promise((resolve) => {
    const m = $('modal'), bg = $('modalbg');
    m.replaceChildren(h('h3', title), ...(Array.isArray(body) ? body : [body]),
      h('div.acts', buttons.map((b) => h(`button.btn${b.cls ? '.' + b.cls : ''}`, { onclick: () => close(b.value) }, b.label))));
    bg.classList.add('open');
    const key = (e) => { if (e.key === 'Escape') close(null); };
    document.addEventListener('keydown', key);
    function close(v) { bg.classList.remove('open'); document.removeEventListener('keydown', key); resolve(v); }
    const first = m.querySelector('.btn.primary') || m.querySelector('.btn');
    first && first.focus();
  });
}
export const confirmBox = (title, text, ok = 'OK', danger = false) =>
  modal(title, h('p', text), [{ label: 'Cancel', value: false }, { label: ok, value: true, cls: danger ? 'danger' : 'primary' }]);

export function fmtAgo(sec) {
  if (!sec) return '';
  const d = Date.now() / 1000 - sec;
  if (d < 90) return 'just now';
  if (d < 3600) return `${Math.round(d / 60)} min ago`;
  if (d < 86400 * 2) return `${Math.round(d / 3600)} h ago`;
  return new Date(sec * 1000).toLocaleDateString();
}
