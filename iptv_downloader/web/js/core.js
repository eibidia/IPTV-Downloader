/* What every module shares: DOM helpers, the state of the page, events and the calls to the server.
   There is no HTML inside JavaScript and no style attributes: the server's content policy blocks them. */
import { say } from './i18n.js';

export const APP = 'IPTV Downloader';

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

/** Creates an element. props: class, text and on<event>; the rest become attributes. Null children are skipped. */
export function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (name === 'class') e.className = value;
    else if (name === 'text') e.textContent = value;
    else if (name.startsWith('on') && typeof value === 'function') e.addEventListener(name.slice(2), value);
    else e.setAttribute(name, value === true ? '' : String(value));
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid);
  return e;
}
export const button = (text, onclick, props) => h('button', { class: 'btn', type: 'button', text, onclick, ...props });

export function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}
/** Text in pieces: strings, { b: bold } and { sr: only for screen readers }. */
export function fill(node, parts) {
  const sig = JSON.stringify(parts);
  if (node._parts === sig) return;
  node._parts = sig;
  node.replaceChildren(...parts.filter(Boolean).map((p) => (typeof p === 'string' ? p
    : p.b ? h('b', { text: p.b }) : h('span', { class: 'sr-only', text: p.sr }))));
}

export const total = (list, fn) => list.reduce((sum, x) => sum + (fn(x) || 0), 0);
/** Without accents or capitals, to search. */
export const norm = (s) => String(s ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

// ---------- State ----------

export const S = {
  screen: 'boot',
  view: null,
  query: '',
  session: null,          // /api/session
  settings: null,         // /api/settings
  status: null,           // /api/status
  items: new Map(),       // the queue: key → item of /api/downloads
  bySeries: new Map(),    // number of a series → its episodes in that list
  at: 0,                  // when that list arrived: its seconds count from then
  known: new Map(),       // key → what the covers show (null, queued, active, done, error)
  loaded: false,
  paused: false,
  defaults: { level: 'balanced', audio: 'all', original: 'trash' },
  leaving: false,         // signing out from this tab
  quitting: false,
};
/** Whether this computer can do something: ffmpeg, optimize, trash, airdrop, passwords. */
export const can = (name) => !!(S.session && S.session.checks && S.session.checks[name]);
/** One of the person's devices; without a name, the usual one. */
export const deviceOf = (id) => (S.settings && S.settings.devices.find((d) => d.id === (id || S.settings.device))) || null;
export const keyOf = (kind, id) => `${kind}-${id}-${S.session && S.session.owner}`;
export const isCatalogue = () => S.view === 'movies' || S.view === 'series';
export const searchTerms = () => norm(S.query).split(/\s+/).filter(Boolean);

// ---------- Events: modules announce what happens and whoever cares listens ----------

const listeners = new Map();
export function on(event, fn) {
  listeners.set(event, [...(listeners.get(event) || []), fn]);
}
export function emit(event, ...args) {
  for (const fn of listeners.get(event) || []) fn(...args);
}

// ---------- Server ----------

export class ApiError extends Error {
  constructor(status, message) {
    super(say(message));
    this.status = status;
    this.id = message.id;
  }
}

async function call(path, init) {
  let res;
  try {
    res = await fetch(path, { credentials: 'same-origin', ...init, headers: { 'X-IPTVD': '1', ...init.headers } });
  } catch (_) {
    throw new ApiError(0, { id: 'err.offline' });
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* no body */ }
  if (res.ok) return data;
  const error = new ApiError(res.status, (data && data.error) || { id: 'err.http', args: { status: res.status } });
  if (error.id === 'err.signed_out') emit('signed-out');
  else if (error.id === 'err.reopen') emit('reopen');
  throw error;
}
export const get = (path) => call(path, {});
export const post = (path, body = {}) => call(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

export async function loadSettings() {
  S.settings = await get('/api/settings');
}
/** Changes some settings and keeps the answer, which brings them all. */
export async function saveSettings(changes) {
  S.settings = await post('/api/settings', changes);
  emit('settings');
}
