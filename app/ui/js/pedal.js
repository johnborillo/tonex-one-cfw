// Pedal page: its live knobs, saving, system info, tools and the controls cheatsheet.
import { h, $, knob, esc, confirmBox } from './ui.js';
import { S, on, run, connected, hasParams } from './store.js';
import { invoke } from './api.js';
import { saveQuick, saveFull } from './main.js';

export function markdown(src) {
  const lines = src.replace(/\r/g, '').split('\n');
  const inl = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/\*([^*]+)\*/g, '<i>$1</i>');
  let out = '', i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^#{1,4} /.test(l)) { const n = l.match(/^#+/)[0].length; out += `<h${n}>${inl(l.slice(n + 1))}</h${n}>`; i++; }
    else if (/^---+\s*$/.test(l)) { out += '<hr>'; i++; }
    else if (l.startsWith('|')) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith('|')) rows.push(lines[i++]);
      const cells = (r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
      out += '<table><thead><tr>' + cells(rows[0]).map((c) => `<th>${inl(c)}</th>`).join('') + '</tr></thead><tbody>' +
        rows.slice(2).map((r) => '<tr>' + cells(r).map((c) => `<td>${inl(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>';
    } else if (/^\s*([-*]|\d+\.) /.test(l)) {
      const ord = /^\s*\d+\./.test(l); const items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.) /.test(lines[i])) {
        let t = lines[i++].replace(/^\s*([-*]|\d+\.) /, '');
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*]|\d+\.) /.test(lines[i])) t += ' ' + lines[i++].trim();
        items.push(`<li>${inl(t)}</li>`);
      }
      out += ord ? `<ol>${items.join('')}</ol>` : `<ul>${items.join('')}</ul>`;
    } else if (!l.trim()) i++;
    else {
      let p = l; i++;
      while (i < lines.length && lines[i].trim() && !/^(#|\||---|\s*([-*]|\d+\.) )/.test(lines[i])) p += ' ' + lines[i++];
      out += `<p>${inl(p)}</p>`;
    }
  }
  return out;
}

export function initPedal() {
  const page = $('page-pedal');
  // live knobs
  const mk = (label, min, max, fmt) => knob({ label, min, max, step: 0.5, def: 0, value: 0, fmt, readOnly: true, color: 'var(--accent)' });
  const fdb = (v) => (v == null ? 'mute' : `${v > 0 ? '+' : ''}${(+v).toFixed(1)} dB`);
  const kv = mk('Volume', -40, 6, fdb), kd = mk('Drive', -12, 12, fdb), kb = mk('Bass', -12, 12, fdb), kt = mk('Treble', -12, 12, fdb);
  kv.el.classList.add('big', 'ro'); [kd, kb, kt].forEach((k) => k.el.classList.add('ro'));
  const chips = h('div.layerchips', ['Normal', 'Amp A', 'Amp B'].map((t) => h('span', t)));
  const frozen = h('span.pill', { style: { display: 'none' } }, h('span.dot.warn'), 'Knobs frozen (hold ALT 3 s to unfreeze)');
  const ctlNote = h('div.note');

  // save
  const lastSave = h('div.note');
  const saveA = h('button.btn.primary', { onclick: () => saveQuick() }, 'Save settings');
  const saveB = h('button.btn', { onclick: () => saveFull() }, 'Save amps, cab IRs and settings…');

  // system
  const sys = h('dl.kv');
  let kit = null;
  invoke('kit_info').then((k) => { kit = k; paint(); }).catch(() => {});

  // tools
  const reset = h('button.btn', { onclick: async () => { if (await confirmBox('Reset all effects?', 'Gate, compressor, EQ, cab and reverb go back to their defaults (off). Amps and captures are not touched.', 'Reset', true)) run('fx_reset', null, 'Effects reset'); } }, 'Reset all effects');
  const tonex = h('button.btn', { onclick: async () => {
    if (await confirmBox('Switch to ToneX?', 'The pedal restarts its stock ToneX firmware until the next power-up (unplug and replug for NAM again). Unsaved changes are lost.', 'Switch to ToneX')) run('back_to_tonex');
  } }, 'Switch to ToneX…');
  const refresh = h('button.btn.ghost', { onclick: () => run('refresh', null, 'Asked the pedal for its state') }, 'Refresh from pedal');

  const help = h('div.help', 'Loading…');
  invoke('help_markdown').then((md) => { help.innerHTML = markdown(md); }).catch(() => { help.textContent = 'Help not available.'; });

  page.replaceChildren(h('div.pgrid',
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: '18px' } },
      h('div.panel', h('h2', 'Pedal knobs'), h('div.sub', 'What the pedal\'s own knobs are set to right now (they update as you turn them).'),
        h('div.row', { style: { gap: '22px', alignItems: 'flex-start' } }, kv.el, kd.el, kb.el, kt.el),
        h('div.row', { style: { marginTop: '14px', gap: '12px' } }, h('span.note', 'Layer:'), chips, frozen), ctlNote),
      h('div.panel', h('h2', 'Save to the pedal'), h('div.sub', 'Changes in the app are live right away; saving makes the pedal power up with them.'),
        h('div', { style: { display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '12px 16px', alignItems: 'center' } },
          saveA, h('div.note', h('b', 'Instant.'), ' Mode, each amp\'s drive/level/bass/treble, and all effects. Same as holding ALT + footswitch for 2 s.'),
          saveB, h('div.note', h('b', 'About 3 minutes.'), ' Also stores the loaded captures and cab IRs in the pedal\'s flash. Keep the pedal plugged in until it finishes.')),
        h('div', { style: { marginTop: '12px' } }, lastSave)),
      h('div.panel', h('h2', 'Tools'), h('div.sub', 'Nothing here touches your captures.'), h('div.row.wrap', reset, tonex, refresh))),
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: '18px' } },
      h('div.panel', h('h2', 'System'), sys),
      h('div.panel', h('h2', 'Pedal controls cheatsheet'), h('div.sub', 'Footswitch, ALT button and knobs on the pedal itself.'), help))));

  function paint() {
    if (!S) return;
    const m = S.master || {};
    const live = connected() && m.on != null;
    kv.set(m.volume_db ?? -40); kd.set(m.drive_db ?? 0); kb.set(m.bass_db ?? 0); kt.set(m.treble_db ?? 0);
    [kv, kd, kb, kt].forEach((k) => k.disable(!live));
    chips.querySelectorAll('span').forEach((c, i) => c.classList.toggle('on', live && (m.layer ?? 0) === i));
    frozen.style.display = live && m.frozen ? '' : 'none';
    ctlNote.textContent = live ? '' : 'Shown when the pedal is connected with the NAM firmware.';
    const ps = S.pedal_save || {};
    lastSave.textContent = ps.seq ? `Last save on the pedal: #${ps.seq}${ps.op === 'W' ? ' (RAM test)' : ''}` : '';
    saveA.disabled = saveB.disabled = !connected() || !!S.busy || !hasParams();
    reset.disabled = tonex.disabled = refresh.disabled = !connected() || !!S.busy;
    const d = S.dsp || {}, a = S.audio || {};
    const up = a.uptime_ms ? `${Math.floor(a.uptime_ms / 3600000)} h ${Math.floor(a.uptime_ms / 60000) % 60} min` : '–';
    const rows = [
      ['Pedal', { nam: 'NAM firmware', tonex: 'Stock ToneX firmware', absent: 'Not connected', searching: 'Searching…', loading: 'Busy' }[S.device] || S.device],
      ['Firmware', a.firmware || '–'], ['Started from', d.pedal_mode ? 'flash (installed)' : d.pedal_mode === false ? 'RAM (test load)' : '–'],
      ['DSP load', d.cpu != null ? `${d.cpu} %` : '–'], ['Sample rate', d.rate ? `${d.rate} Hz` : '–'],
      ['Late blocks', d.late ?? '–'], ['Audio errors', a.fifo_errors ?? '–'], ['Up time', up],
      ['Cab IRs', S.firmware_irs ? 'supported' : '–'], ['EQ analyzer', S.firmware_spectrum ? 'supported' : '–'],
      ['App', kit ? kit.version : '–'], ['Library', kit ? kit.library : S.library_root || '–'],
      ['Installer kit', kit ? kit.kit || 'not found (Save amps needs it)' : '–'], ['Python', kit ? kit.python || 'not found (Save amps needs it)' : '–'],
    ];
    sys.replaceChildren(...rows.flatMap(([k, v]) => [h('dt', k), h('dd', String(v))]));
  }
  on('state', paint);
  paint();
}
