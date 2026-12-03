// EQ editor: live spectrum (before the EQ, grey; after it, blue) behind the EQ curve, with
// handles to drag, plus faders. Spectrum frames: 120 bins at 20·2^(i/12) Hz, byte = 2·(dBFS+120).
import { h, knob, clamp } from './ui.js';
import { S, param, setParam, on, supports, connected } from './store.js';
const can = () => supports('eq_on');
import { invoke } from './api.js';
import { P, EQ_BANDS, EQ_HZ, EQ_LABEL } from './params.js';
import { stages, response, magDb } from './eqmath.js';

const NB = 120, BIN_HZ = Array.from({ length: NB }, (_, i) => 20 * Math.pow(2, i / 12));
const EQ_DB = 15, SP_TOP = 0, SP_BOT = -96;
let analyzerWanted = true;          // remembered while the app runs

export function mountEq(body) {
  // ---- toolbar
  const posSeg = h('div.seg', { role: 'radiogroup', 'aria-label': 'EQ position' },
    h('button', { 'data-p': 0, title: 'Shape your guitar before it hits the amp (like a pedal EQ in front)' }, 'Before amp'),
    h('button', { 'data-p': 1, title: 'Shape the amp + cab sound (like a studio EQ after the mic)' }, 'After amp'));
  posSeg.addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) setParam('eq_position', +b.dataset.p); });
  const anBtn = h('button.toggle', { title: 'Show what the pedal hears, before and after the EQ' }, h('span.led'), 'Analyzer');
  anBtn.addEventListener('click', () => { analyzerWanted = !analyzerWanted; syncSpectrum(); paintToolbar(); });
  const holdBtn = h('button.toggle', { title: 'Hold the peaks for a moment so you can read them' }, h('span.led'), 'Peak hold');
  let peakHold = false;
  holdBtn.addEventListener('click', () => { peakHold = !peakHold; holdBtn.classList.toggle('on', peakHold); });
  const flat = h('button.btn.small', { title: 'All 10 bands back to 0 dB (cuts stay)', onclick: () => EQ_BANDS.forEach((b) => param(b) && setParam(b, 0)) }, 'Flatten bands');
  const hint = h('span.note', 'Drag a dot up or down, or draw across the bands. Double-click: 0 dB. Drag LC / HC sideways for the cuts.');
  body.append(h('div.eqtools', posSeg, anBtn, holdBtn, flat, h('span', { style: { flex: 1 } }), hint));

  // ---- canvas
  const cv = h('canvas', { tabindex: 0, 'aria-label': 'EQ curve and spectrum' });
  const tip = h('div.eqtip');
  const legB = h('span'), legA = h('span'), msg = h('div.eqmsg');
  const legend = h('div.eqlegend', h('span', h('i', { style: { background: 'rgba(170,178,190,.75)' } }), legB), h('span', h('i', { style: { background: '#60a5fa' } }), legA),
    h('span', h('i', { style: { background: '#f2f5f9' } }), 'EQ curve'));
  const wrap = h('div.eqcanvaswrap', cv, legend, msg, tip);
  body.append(wrap);

  // ---- faders
  const faders = EQ_BANDS.map((b, i) => {
    const inp = h('input', { type: 'range', min: -12, max: 12, step: 0.1, value: 0, 'aria-label': `${EQ_LABEL[i]} Hz` });
    const fv = h('div.fv', '0.0');
    inp.addEventListener('input', () => { setParam(b, +(+inp.value).toFixed(1)); fv.textContent = fmt1(+inp.value); });
    inp.addEventListener('dblclick', () => { inp.value = 0; setParam(b, 0); });
    return { inp, fv, el: h('div.fader', fv, inp, h('div.fl', EQ_LABEL[i])) };
  });
  const lcBtn = h('button.toggle', { onclick: () => setParam('eq_lowcut_on', param('eq_lowcut_on') ? 0 : 1) }, h('span.led'), 'Low cut');
  const hcBtn = h('button.toggle', { onclick: () => setParam('eq_highcut_on', param('eq_highcut_on') ? 0 : 1) }, h('span.led'), 'High cut');
  const lcK = knob({ ...P.eq_lowcut_hz, label: 'Freq', value: 80, color: 'var(--c-eq)', onInput: (v) => { setParam('eq_lowcut_hz', v); if (!param('eq_lowcut_on')) setParam('eq_lowcut_on', 1); } });
  const hcK = knob({ ...P.eq_highcut, label: 'Freq', value: 8, color: 'var(--c-eq)', onInput: (v) => { setParam('eq_highcut', v); if (!param('eq_highcut_on')) setParam('eq_highcut_on', 1); } });
  body.append(h('div.faders', h('div.cutbox', lcBtn, lcK.el), ...faders.map((f) => f.el), h('div.cutbox', hcBtn, hcK.el)),
    h('p.note', { style: { marginTop: '12px' } }, 'Bands are one octave wide (±12 dB); 16k is a high shelf. Cuts are 12 dB/octave. Grey is the sound going into the EQ, blue is what comes out, so you can see each move. ',
      h('b', 'Before amp'), ' works like an EQ pedal in front of the amp (try cutting lows for a tighter drive); ', h('b', 'After amp'), ' polishes the finished tone, like a mixing EQ.'));

  // ---- state
  const fr = Array.from({ length: 260 }, (_, i) => 20 * Math.pow(1000, i / 259));
  const dispB = new Float32Array(NB).fill(-120), dispA = new Float32Array(NB).fill(-120);
  const tgtB = new Float32Array(NB).fill(-120), tgtA = new Float32Array(NB).fill(-120);
  const pkB = new Float32Array(NB).fill(-120), pkA = new Float32Array(NB).fill(-120);
  let lastFrame = 0, asked = 0, sentOn = false, frames = 0, lastNone = false, framePos = null;
  let W = 0, H = 0, dpr = 1, drag = null, hover = null, raf = 0, last = performance.now();
  const ctx = cv.getContext('2d');

  function eqState() {
    return { gains: EQ_BANDS.map((b) => +param(b) || 0), lc_on: !!param('eq_lowcut_on'), lc_hz: +param('eq_lowcut_hz') || 80, hc_on: !!param('eq_highcut_on'), hc_khz: +param('eq_highcut') || 8 };
  }
  const L = 38, R = 44, T = 14, B = 24;
  const x = (f) => L + Math.log(f / 20) / Math.log(1000) * (W - L - R);
  const fx = (px) => 20 * Math.pow(1000, clamp((px - L) / (W - L - R), 0, 1));
  const y = (db) => T + (EQ_DB - db) / (2 * EQ_DB) * (H - T - B);
  const dby = (py) => EQ_DB - (py - T) / (H - T - B) * 2 * EQ_DB;
  const ys = (db) => T + (SP_TOP - db) / (SP_TOP - SP_BOT) * (H - T - B);

  function resize() {
    dpr = devicePixelRatio || 1;
    W = cv.clientWidth; H = cv.clientHeight;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  }
  const ro = new ResizeObserver(resize); ro.observe(cv); resize();

  function handles(e) {
    const hs = EQ_HZ.map((f, i) => ({ kind: 'band', i, x: x(f), y: y(clamp(e.gains[i], -12, 12)) }));
    hs.push({ kind: 'lc', x: x(e.lc_hz), y: y(0), on: e.lc_on });
    hs.push({ kind: 'hc', x: x(e.hc_khz * 1000), y: y(0), on: e.hc_on });
    return hs;
  }
  function smoothPath(pts, close) {
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length - 1; i++) {
      const mx = (pts[i][0] + pts[i + 1][0]) / 2, my = (pts[i][1] + pts[i + 1][1]) / 2;
      ctx.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
    }
    const p = pts[pts.length - 1]; ctx.lineTo(p[0], p[1]);
    if (close) { ctx.lineTo(p[0], H - B); ctx.lineTo(pts[0][0], H - B); ctx.closePath(); }
  }
  function specPts(arr) {
    const pts = [];
    for (let i = 0; i < NB; i++) if (BIN_HZ[i] <= 20000) pts.push([x(BIN_HZ[i]), ys(clamp(arr[i], SP_BOT, SP_TOP))]);
    return pts;
  }

  function draw() {
    const now = performance.now(), dt = Math.min(0.1, (now - last) / 1000); last = now;
    // ballistics: fast rise, ~28 dB/s fall
    for (let i = 0; i < NB; i++) {
      for (const [d, t, p] of [[dispB, tgtB, pkB], [dispA, tgtA, pkA]]) {
        d[i] = t[i] > d[i] ? d[i] + (t[i] - d[i]) * 0.7 : Math.max(t[i], d[i] - 28 * dt);
        p[i] = d[i] > p[i] ? d[i] : p[i] - 6 * dt;
      }
    }
    if (!W || !H) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const e = eqState(), eqOn = !!param('eq_on');
    // grid
    ctx.font = '10.5px system-ui, sans-serif'; ctx.textBaseline = 'middle';
    for (const f of [20, 30, 40, 50, 60, 80, 100, 200, 300, 400, 500, 600, 800, 1000, 2000, 3000, 4000, 5000, 6000, 8000, 10000, 20000]) {
      const major = [100, 1000, 10000].includes(f);
      ctx.strokeStyle = major ? '#1f252d' : '#151a20'; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(Math.round(x(f)) + 0.5, T); ctx.lineTo(Math.round(x(f)) + 0.5, H - B); ctx.stroke();
    }
    ctx.fillStyle = '#6b7380'; ctx.textAlign = 'center';
    for (const f of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) ctx.fillText(f >= 1000 ? `${f / 1000}k` : `${f}`, x(f), H - B / 2);
    ctx.textAlign = 'right';
    for (const d of [12, 6, 0, -6, -12]) {
      ctx.strokeStyle = d === 0 ? '#2c333d' : '#171c22';
      ctx.beginPath(); ctx.moveTo(L, Math.round(y(d)) + 0.5); ctx.lineTo(W - R, Math.round(y(d)) + 0.5); ctx.stroke();
      ctx.fillStyle = d === 0 ? '#9aa3b0' : '#6b7380'; ctx.fillText(`${d > 0 ? '+' : ''}${d}`, L - 8, y(d));
    }
    ctx.textAlign = 'left'; ctx.fillStyle = '#4b535e';
    for (const d of [-12, -24, -48, -72, -96]) if (d >= SP_BOT) ctx.fillText(`${d}`, W - R + 8, clamp(ys(d), T + 6, H - B - 6));
    ctx.save(); ctx.translate(W - 8, (H - B + T) / 2); ctx.rotate(Math.PI / 2); ctx.textAlign = 'center'; ctx.fillText('dBFS', 0, 0); ctx.restore();

    // spectrum and curves stay inside the plot
    ctx.save(); ctx.beginPath(); ctx.rect(L, T - 2, W - L - R, H - T - B + 2); ctx.clip();
    const live = performance.now() - lastFrame < 1500;
    if (live || dispB.some((v) => v > -110)) {
      const pb = specPts(dispB), pa = specPts(dispA);
      let g = ctx.createLinearGradient(0, T, 0, H - B);
      g.addColorStop(0, 'rgba(160,168,180,.30)'); g.addColorStop(1, 'rgba(160,168,180,.04)');
      smoothPath(pb, true); ctx.fillStyle = g; ctx.fill();
      smoothPath(pb, false); ctx.strokeStyle = 'rgba(170,178,190,.55)'; ctx.lineWidth = 1.2; ctx.stroke();
      g = ctx.createLinearGradient(0, T, 0, H - B);
      g.addColorStop(0, 'rgba(96,165,250,.32)'); g.addColorStop(1, 'rgba(96,165,250,.03)');
      smoothPath(pa, true); ctx.fillStyle = g; ctx.fill();
      smoothPath(pa, false); ctx.strokeStyle = '#60a5fa'; ctx.lineWidth = 1.6; ctx.stroke();
      if (peakHold) {
        ctx.setLineDash([2, 3]);
        smoothPath(specPts(pkA), false); ctx.strokeStyle = 'rgba(147,197,253,.7)'; ctx.lineWidth = 1; ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    // EQ curve: each stage faint, the total bold
    const st = stages(e);
    const sel = drag || hover;
    for (const s of st) {
      const isSel = sel && sel.kind === s.kind && (s.kind !== 'band' || sel.i === s.idx);
      if (!isSel) continue;
      ctx.beginPath();
      fr.forEach((f, i) => { const yy = y(clamp(magDb(s.q, f), -EQ_DB - 3, EQ_DB + 3)); i ? ctx.lineTo(x(f), yy) : ctx.moveTo(x(f), yy); });
      ctx.lineTo(W - R, y(0)); ctx.lineTo(L, y(0)); ctx.closePath();
      ctx.fillStyle = 'rgba(255,255,255,.07)'; ctx.fill();
    }
    const resp = response(st, fr);
    ctx.beginPath();
    fr.forEach((f, i) => { const yy = y(clamp(resp[i], -EQ_DB - 3, EQ_DB + 3)); i ? ctx.lineTo(x(f), yy) : ctx.moveTo(x(f), yy); });
    ctx.save();
    ctx.lineTo(x(20000), y(0)); ctx.lineTo(x(20), y(0)); ctx.closePath();
    ctx.fillStyle = eqOn ? 'rgba(96,165,250,.13)' : 'rgba(150,150,150,.05)'; ctx.fill();
    ctx.restore();
    ctx.beginPath();
    fr.forEach((f, i) => { const yy = y(clamp(resp[i], -EQ_DB - 3, EQ_DB + 3)); i ? ctx.lineTo(x(f), yy) : ctx.moveTo(x(f), yy); });
    ctx.strokeStyle = eqOn ? '#f2f5f9' : '#6b7380'; ctx.lineWidth = 2.4; ctx.setLineDash(eqOn ? [] : [6, 5]); ctx.stroke(); ctx.setLineDash([]);
    if (eqOn) { ctx.shadowColor = 'rgba(96,165,250,.5)'; ctx.shadowBlur = 10; ctx.stroke(); ctx.shadowBlur = 0; }
    ctx.restore();

    // handles
    for (const hd of handles(e)) {
      const act = sel && sel.kind === hd.kind && (hd.kind !== 'band' || sel.i === hd.i);
      if (hd.kind === 'band') {
        const g0 = e.gains[hd.i];
        ctx.beginPath(); ctx.arc(hd.x, hd.y, act ? 9 : 7, 0, 2 * Math.PI);
        ctx.fillStyle = Math.abs(g0) < 0.05 ? (eqOn ? '#2b3a52' : '#2a2f37') : (eqOn ? '#60a5fa' : '#59606b');
        ctx.fill(); ctx.lineWidth = act ? 2.5 : 1.5; ctx.strokeStyle = act ? '#fff' : 'rgba(255,255,255,.75)'; ctx.stroke();
        ctx.fillStyle = act ? '#fff' : '#8b94a1'; ctx.textAlign = 'center';
        ctx.font = '600 10px system-ui, sans-serif';
        ctx.fillText(EQ_LABEL[hd.i], hd.x, hd.y + (g0 >= 0 ? 17 : -17));
      } else {
        const lbl = hd.kind === 'lc' ? 'LC' : 'HC';
        ctx.beginPath(); ctx.roundRect(hd.x - 12, hd.y - 9, 24, 18, 5);
        ctx.fillStyle = hd.on ? (eqOn ? '#60a5fa' : '#59606b') : 'rgba(20,24,30,.9)'; ctx.fill();
        ctx.strokeStyle = act ? '#fff' : hd.on ? 'rgba(255,255,255,.75)' : '#4a5260'; ctx.lineWidth = act ? 2 : 1.3; ctx.setLineDash(hd.on ? [] : [3, 2]); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = hd.on ? '#0b1220' : '#8b94a1'; ctx.font = '700 9.5px system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.fillText(lbl, hd.x, hd.y + 0.5);
      }
    }
  }
  function loop() { if (!document.hidden && body.isConnected) draw(); raf = requestAnimationFrame(loop); }
  raf = requestAnimationFrame(loop);

  // ---- pointer
  function hit(px, py) {
    let best = null, bd = 15;
    for (const hd of handles(eqState())) { const d = Math.hypot(hd.x - px, hd.y - py); if (d < bd) { bd = d; best = hd; } }
    return best;
  }
  const nearestBand = (px) => { let bi = 0, bd = 1e9; EQ_HZ.forEach((f, i) => { const d = Math.abs(x(f) - px); if (d < bd) { bd = d; bi = i; } }); return bi; };
  const pt = (ev) => { const r = cv.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
  const setBand = (i, g) => setParam(EQ_BANDS[i], +clamp(Math.round(g * 10) / 10, -12, 12).toFixed(1));
  function setCut(kind, px) {
    const f = fx(px);
    if (kind === 'lc') { setParam('eq_lowcut_hz', clamp(Math.round(f), 20, 300)); if (!param('eq_lowcut_on')) setParam('eq_lowcut_on', 1); }
    else { setParam('eq_highcut', clamp(Math.round(f / 100) / 10, 2, 20)); if (!param('eq_highcut_on')) setParam('eq_highcut_on', 1); }
  }
  cv.addEventListener('pointerdown', (ev) => {
    if (!can()) return;
    const [px, py] = pt(ev);
    if (px < L || px > W - R) return;
    cv.setPointerCapture(ev.pointerId);
    const hd = hit(px, py);
    if (hd) drag = { ...hd, oy: py - hd.y, ox: px - hd.x };
    else { const i = nearestBand(px); drag = { kind: 'band', i, oy: 0, paint: true }; setBand(i, dby(py)); }
    if (!param('eq_on')) setParam('eq_on', 1);
    ev.preventDefault();
  });
  cv.addEventListener('pointermove', (ev) => {
    const [px, py] = pt(ev);
    if (drag) {
      if (drag.kind === 'band') {
        if (drag.paint) { const i = nearestBand(px); drag.i = i; }
        setBand(drag.i, dby(py - drag.oy) * (ev.shiftKey ? 1 : 1));
      } else setCut(drag.kind, px - drag.ox);
      showTip(px, py, drag);
      return;
    }
    hover = hit(px, py);
    cv.style.cursor = hover ? (hover.kind === 'band' ? 'ns-resize' : 'ew-resize') : 'crosshair';
    showTip(px, py, hover);
  });
  const endDrag = () => { drag = null; };
  cv.addEventListener('pointerup', endDrag); cv.addEventListener('pointercancel', endDrag);
  cv.addEventListener('pointerleave', () => { hover = null; tip.style.display = 'none'; });
  cv.addEventListener('dblclick', (ev) => {
    const [px, py] = pt(ev);
    const hd = hit(px, py);
    if (!hd) return;
    if (hd.kind === 'band') setBand(hd.i, 0);
    else setParam(hd.kind === 'lc' ? 'eq_lowcut_on' : 'eq_highcut_on', hd.on ? 0 : 1);
  });
  cv.addEventListener('wheel', (ev) => {
    const [px, py] = pt(ev);
    const hd = hit(px, py) || (px > L && px < W - R ? { kind: 'band', i: nearestBand(px) } : null);
    if (!hd || !can()) return;
    ev.preventDefault();
    const n = ev.deltaY < 0 ? 1 : -1;
    if (hd.kind === 'band') setBand(hd.i, (+param(EQ_BANDS[hd.i]) || 0) + n * (ev.shiftKey ? 0.1 : 0.5));
    else if (hd.kind === 'lc') setParam('eq_lowcut_hz', clamp((+param('eq_lowcut_hz') || 80) + n * (ev.shiftKey ? 1 : 5), 20, 300));
    else setParam('eq_highcut', +clamp((+param('eq_highcut') || 8) + n * (ev.shiftKey ? 0.1 : 0.5), 2, 20).toFixed(1));
    showTip(px, py, hd);
  }, { passive: false });

  function binAt(f) { return clamp(Math.round(12 * Math.log2(f / 20)), 0, NB - 1); }
  function showTip(px, py, hd) {
    const e = eqState();
    let text;
    if (hd && hd.kind === 'band') text = `<b>${EQ_LABEL[hd.i]}${hd.i === 9 ? ' shelf' : ' Hz'}</b> · ${fmt1(e.gains[hd.i])} dB`;
    else if (hd && hd.kind === 'lc') text = `<b>Low cut</b> · ${e.lc_on ? `${Math.round(e.lc_hz)} Hz` : 'off (drag to use)'}`;
    else if (hd && hd.kind === 'hc') text = `<b>High cut</b> · ${e.hc_on ? `${e.hc_khz.toFixed(1)} kHz` : 'off (drag to use)'}`;
    else {
      const f = fx(px), b = binAt(f), eqv = response(stages(e), [f])[0];
      const live = performance.now() - lastFrame < 1500;
      text = `<b>${f >= 1000 ? (f / 1000).toFixed(2) + ' kHz' : Math.round(f) + ' Hz'}</b> · EQ ${fmt1(eqv)} dB` +
        (live ? ` · in ${dispB[b].toFixed(0)} · out ${dispA[b].toFixed(0)} dBFS` : '');
    }
    tip.innerHTML = text; tip.style.display = 'block';
    tip.style.left = clamp(px, 90, W - 90) + 'px'; tip.style.top = Math.max(py, 40) + 'px';
  }

  // ---- spectrum feed
  const offSpx = on('spectrum', (f) => {
    if (f.none) { lastNone = true; framePos = f.pos ?? framePos; return; }
    lastNone = false; frames++; lastFrame = performance.now(); framePos = f.pos;
    for (let i = 0; i < NB; i++) { tgtB[i] = f.before[i] / 2 - 120; tgtA[i] = f.after[i] / 2 - 120; }
  });
  function visible() { return body.isConnected && document.getElementById('page-rig').classList.contains('on') && !document.hidden; }
  function syncSpectrum() {
    const want = analyzerWanted && connected() && visible();
    if (want !== sentOn) { sentOn = want; asked = performance.now(); invoke('spectrum', { on: want }).catch(() => {}); }
  }
  const tick = setInterval(() => { syncSpectrum(); paintMsg(); if (performance.now() - lastFrame > 1500) { tgtA.fill(-120); tgtB.fill(-120); } }, 400);
  document.addEventListener('visibilitychange', syncSpectrum);

  function paintMsg() {
    const pos = param('eq_position') ? 1 : 0;
    legB.textContent = pos ? 'Amp + cab (into EQ)' : 'Your guitar (into EQ)';
    legA.textContent = pos ? 'After EQ (to reverb)' : 'After EQ (into amp)';
    let m = '';
    if (!connected()) m = 'Connect the pedal to see the spectrum';
    else if (S.params && Object.keys(S.params).length && !can()) m = 'The firmware on the pedal has no EQ yet: install the EQ/IR firmware';
    else if (!analyzerWanted) m = 'Analyzer off';
    else if (performance.now() - lastFrame < 1500) {
      if (Math.max(...dispB) < -80) m = 'Play something…';
      else if (!param('eq_on')) m = 'EQ is off: both traces are the same';
    } else if (lastNone) m = 'Waiting for sound…';
    else if (performance.now() - asked > 3000 && !S.firmware_spectrum) m = 'The pedal\'s firmware has no analyzer yet (needs the latest firmware)';
    else m = 'Starting the analyzer…';
    msg.textContent = m;
  }
  function paintToolbar() {
    const p = param('eq_position') ? 1 : 0;
    posSeg.querySelectorAll('button').forEach((b) => { b.classList.toggle('on', +b.dataset.p === p); b.disabled = !can(); });
    anBtn.classList.toggle('on', analyzerWanted);
    flat.disabled = !can();
  }
  return {
    update() {
      paintToolbar(); paintMsg();
      faders.forEach((f, i) => { if (document.activeElement !== f.inp) { const v = +param(EQ_BANDS[i]) || 0; f.inp.value = v; f.fv.textContent = fmt1(v); } f.inp.disabled = !can(); });
      lcBtn.classList.toggle('on', !!param('eq_lowcut_on')); hcBtn.classList.toggle('on', !!param('eq_highcut_on'));
      if (!lcK.busy) lcK.set(param('eq_lowcut_hz')); if (!hcK.busy) hcK.set(param('eq_highcut'));
      for (const k of [lcK, hcK]) k.disable(!can());
      lcBtn.disabled = hcBtn.disabled = !can();
    },
    destroy() {
      cancelAnimationFrame(raf); clearInterval(tick); ro.disconnect(); offSpx();
      document.removeEventListener('visibilitychange', syncSpectrum);
      if (sentOn) { sentOn = false; invoke('spectrum', { on: false }).catch(() => {}); }
    },
  };
}
const fmt1 = (v) => `${v > 0 ? '+' : ''}${(+v).toFixed(1)}`;
