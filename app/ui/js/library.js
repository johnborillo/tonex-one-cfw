// Library page: NAM captures and cab IRs stored on this PC.
import { h, $, toast, confirmBox, fmtAgo } from './ui.js';
import { S, on, run, refreshState, setDirty } from './store.js';
import { invoke, errText } from './api.js';

function b64(file) {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).replace(/^data:[^,]*,/, ''));
    r.onerror = () => rej(r.error);
    r.readAsDataURL(file);
  });
}
/** add .nam / .wav files to the library */
export async function addFiles(files) {
  let n = 0;
  for (const f of files) {
    const ext = f.name.toLowerCase().split('.').pop();
    if (ext !== 'nam' && ext !== 'wav') { toast(`${f.name}: only .nam captures and .wav IRs`, 'err'); continue; }
    try {
      const e = await invoke(ext === 'nam' ? 'add_capture' : 'add_ir', { filename: f.name, data: await b64(f) });
      n++;
      toast(`Added ${e && e.name ? e.name : f.name}`);
    } catch (err) { toast(`${f.name}: ${errText(err)}`, 'err'); }
  }
  if (n) await refreshState();
}
export function pickFiles(accept) {
  const inp = $('filepick');
  inp.accept = accept || '.nam,.wav';
  inp.value = '';
  inp.onchange = () => addFiles([...inp.files]);
  inp.click();
}

function list(kind) {
  const isIr = kind === 'ir';
  const search = h('input.search', { placeholder: 'Search…', oninput: () => render() });
  const body = h('div.list');
  const drop = h('div.drop', { tabindex: 0, onclick: () => pickFiles(isIr ? '.wav' : '.nam') },
    h('b', isIr ? 'Drop cab IRs (.wav) here' : 'Drop NAM captures (.nam) here'), h('br'), 'or click to browse');
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('hot'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('hot'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); e.stopPropagation(); drop.classList.remove('hot'); addFiles([...e.dataTransfer.files]); });
  const card = h('div.libcard',
    h('div.libhead', h('h2', isIr ? 'Cab IRs' : 'Amp captures'), search,
      h('button.btn.small', { onclick: () => pickFiles(isIr ? '.wav' : '.nam') }, '+ Add')),
    drop, body,
    h('p.note', { style: { marginTop: '12px' } }, isIr
      ? 'Loaded IRs play right away. Use Save to pedal → "Save amps, cab IRs and settings" so the pedal powers up with them.'
      : 'NAM A2 captures (standard and lite run on the pedal). Loading one is live right away; Save to pedal → "Save amps…" keeps it after power-off.'));
  let renaming = null;
  function render() {
    if (!S) return;
    const items = (isIr ? S.ir_library : S.library) || [];
    const asg = (isIr ? S.ir_assigned : S.assigned) || {};
    const q = search.value.trim().toLowerCase();
    const f = items.filter((c) => !q || c.name.toLowerCase().includes(q)).slice().sort((a, b) => a.name.localeCompare(b.name));
    if (!items.length) { body.replaceChildren(h('div.empty', isIr ? 'No IRs yet.' : 'No captures yet. Get .nam files from TONE3000 or your own captures.')); return; }
    body.replaceChildren(...f.map((c) => {
      const slots = [0, 1].filter((s) => asg[s] === c.id);
      const nameEl = renaming === c.id
        ? h('input.rn', { value: c.name, onkeydown: (e) => { if (e.key === 'Enter') e.target.blur(); if (e.key === 'Escape') { renaming = null; render(); } }, onblur: (e) => finishRename(c, e.target.value) })
        : h('span', { title: 'Double-click to rename', ondblclick: () => { renaming = c.id; render(); body.querySelector('input.rn')?.select(); } }, c.name);
      const meta = isIr ? `${c.channels > 1 ? 'Stereo' : 'Mono'} · ${c.taps} taps · added ${fmtAgo(c.added)}`
        : `${c.loudness != null ? `Loudness ${(+c.loudness).toFixed(1)} LUFS · ` : ''}added ${fmtAgo(c.added)}`;
      const load = (s) => h(`button.btn.small${slots.includes(s) ? '.primary' : ''}`, {
        title: isIr ? `Use as cab ${'AB'[s]}` : `Load into amp ${'AB'[s]}`, disabled: !!S.busy || S.device !== 'nam' || (isIr && !S.firmware_irs),
        onclick: async () => {
          if (slots.includes(s)) return;
          await run(isIr ? 'ir_load' : 'load_slot', { slot: s, id: c.id }, `${c.name} → ${isIr ? 'cab' : 'amp'} ${'AB'[s]}`);
          setDirty(true);
        } }, `${slots.includes(s) ? '● ' : ''}${'AB'[s]}`);
      return h('div.li',
        h('div', { style: { minWidth: 0 } }, h('div.ln', nameEl, ...slots.map((s) => h(`span.badge.${'ab'[s]}`, `${isIr ? 'Cab ' : 'Amp '}${'AB'[s]}`))), h('div.lm', meta)),
        h('div.acts', h('span.note', { style: { alignSelf: 'center', marginRight: '2px' } }, isIr ? 'Cab' : 'Amp'), load(0), load(1),
          h('button.btn.small.ghost', { title: 'Rename', onclick: () => { renaming = c.id; render(); body.querySelector('input.rn')?.select(); } }, '✎'),
          h('button.btn.small.ghost.danger', { title: 'Delete from this PC', onclick: () => del(c, slots) }, '🗑')));
    }));
  }
  async function finishRename(c, name) {
    renaming = null;
    name = name.trim();
    if (name && name !== c.name) await run(isIr ? 'ir_rename' : 'rename_capture', { id: c.id, name }, 'Renamed');
    await refreshState();
  }
  async function del(c, slots) {
    const ok = await confirmBox(`Delete ${c.name}?`, `This removes the file from the library on this PC.${slots.length ? ' It stays on the pedal until you load something else there.' : ''}`, 'Delete', true);
    if (!ok) return;
    await run(isIr ? 'ir_delete' : 'delete_capture', { id: c.id }, 'Deleted');
    await refreshState();
  }
  return { card, render };
}

export function initLibrary() {
  const caps = list('cap'), irs = list('ir');
  const root = h('div', { style: { color: 'var(--muted)', fontSize: '12px', marginTop: '14px' } });
  $('page-library').replaceChildren(h('div.libgrid', caps.card, irs.card), root,
    h('div.row', { style: { marginTop: '6px' } }, h('button.btn.small.ghost', { onclick: async () => { await invoke('reload_library'); await refreshState(); toast('Library reloaded'); } }, 'Reload library from disk')));
  on('state', () => {
    if (document.activeElement && document.activeElement.matches('#page-library input.rn')) return;
    caps.render(); irs.render();
    root.textContent = S.library_root ? `Library folder: ${S.library_root} (shared with the Python app)` : '';
  });
}
