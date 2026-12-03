// Backend: the Tauri commands/events, or a demo pedal when the page runs in a plain browser.
import { createMock } from './mock.js';

const T = window.__TAURI__;
export const isMock = !T || new URLSearchParams(location.search).has('mock');
const impl = isMock
  ? createMock(new URLSearchParams(location.search))
  : { invoke: (c, a) => T.core.invoke(c, a || {}), listen: (e, f) => T.event.listen(e, (ev) => f(ev.payload)) };

export const invoke = (cmd, args) => impl.invoke(cmd, args);
export const listen = (ev, fn) => impl.listen(ev, fn);

export function errText(e) {
  if (e == null) return 'unknown error';
  if (typeof e === 'string') return e;
  return e.message || JSON.stringify(e);
}
