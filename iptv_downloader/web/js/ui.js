/* The pieces the screens are made of: notices, dialogs, covers, bars and big titles. */
import { $, $$, S, fill, h, on, setText } from './core.js';
import { fmtMins, number, pct, rich, t } from './i18n.js';

// ---------- Screens ----------

export function showScreen(name) {
  S.screen = name;
  for (const s of ['boot', 'message', 'setup', 'app']) $(`#screen-${s}`).hidden = s !== name;
  if (name !== 'app') for (const d of $$('dialog[open]')) d.close();
}
/** A screen with nothing but a title and a sentence. */
export function showMessage(title, text) {
  $('#message-title').textContent = title;
  $('#message-text').textContent = text;
  showScreen('message');
}

/** A big title. If some word does not fit whole, it goes down in size. */
export function setTitle(node, text) {
  setText(node, text);
  fitTitle(node);
}
export function fitTitle(node) {
  node.style.overflowWrap = 'normal';   // without splitting words, to see whether they fit
  for (const size of ['', 'm', 's']) {
    node.dataset.fit = size;
    if (node.scrollWidth <= node.clientWidth) break;
  }
  node.style.overflowWrap = '';
}

// ---------- Focus ----------

// The focus mark is only needed when the keyboard is in use.
let usingKeys = false;
document.addEventListener('keydown', () => { usingKeys = true; }, true);
document.addEventListener('pointerdown', () => { usingKeys = false; }, true);
export const refocus = (el) => el && el.focus({ preventScroll: true, focusVisible: usingKeys });
/** The part that scrolls. With the focus on it, the arrows and the space bar move it. */
export const viewEl = () => $('.view:not([hidden])');

// ---------- Notices ----------

const toastsEl = $('#toasts');

/** With a dialog open nothing outside can be pressed, so notices move into the one on top. */
function placeToasts() {
  const open = $$('dialog[open]');
  const host = open.length ? open[open.length - 1] : document.body;
  if (toastsEl.parentNode !== host) {
    if (toastsEl.matches(':popover-open')) toastsEl.hidePopover();
    host.append(toastsEl);
  }
  const want = toastsEl.children.length > 0;
  const now = toastsEl.matches(':popover-open');
  if (want && !now) toastsEl.showPopover();
  else if (!want && now) toastsEl.hidePopover();
}

const NARROW = matchMedia('(max-width: 60em)');      // the same width at which the axis folds in style.css
/** options: error, action: { label, run }. */
export function toast(text, options = {}) {
  const ms = options.action ? 12000 : options.error ? 8000 : 5000;
  let timer = 0;
  const stop = () => clearTimeout(timer);
  const close = () => { stop(); el.remove(); placeToasts(); };
  const arm = () => { stop(); timer = setTimeout(close, ms); };
  const el = h('div', {
    class: `toast${options.error ? ' error' : ''}`,
    onpointerenter: stop, onpointerleave: arm, onfocusin: stop, onfocusout: arm,
  }, h('p', { text }), options.action && h('button', {
    class: 'btn', type: 'button', text: options.action.label, onclick: () => { close(); options.action.run(); },
  }));
  toastsEl.append(el);
  // More of them would cover what is under way, and in a narrow window a second one already does.
  while (toastsEl.children.length > (NARROW.matches ? 1 : 3)) toastsEl.firstElementChild.remove();
  placeToasts();
  arm();
}
export const toastError = (e) => toast(e.message, { error: true });
export function dropOffers() {
  for (const el of $$('.toast:has(button)', toastsEl)) el.remove();
}

// ---------- Dialogs ----------

const openers = new WeakMap();      // the id of what opened each dialog
export function openDialog(dialog) {
  if (!dialog.open) {
    openers.set(dialog, document.activeElement.id);
    dialog.showModal();
  }
  dialog.scrollTop = 0;
  placeToasts();
}
for (const dialog of $$('dialog')) {
  // A click outside closes it, but only if it also started outside: selecting text must not close anything.
  const outside = (ev) => {
    if (ev.target !== dialog) return false;
    const r = dialog.getBoundingClientRect();
    return ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom;
  };
  let pressed = false;
  dialog.addEventListener('pointerdown', (ev) => { pressed = outside(ev); });
  dialog.addEventListener('click', (ev) => { if (pressed && outside(ev)) dialog.close(); });
  dialog.addEventListener('close', () => {
    placeToasts();
    if (dialog.open) return;
    // If what opened it is gone (the button of a notice), the focus has nowhere to go back to.
    // And it may stay for a moment on a control inside, which is no longer visible.
    const at = document.activeElement;
    if (at !== document.body && !dialog.contains(at)) return;
    const opener = document.getElementById(openers.get(dialog));    // Settings are drawn again after each change
    const under = $$('dialog[open]').pop();
    if (opener && opener.getClientRects().length) refocus(opener);
    else refocus(under ? $('.d-buttons .btn', under) || $('button', under) : viewEl());
  });
}

export function confirmDialog({ title, text, ok }) {
  const dialog = $('#confirm');
  $('#confirm-title').textContent = title;
  $('#confirm-text').textContent = text;
  $('#confirm-ok').textContent = ok;
  dialog.returnValue = 'cancel';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ok'), { once: true });
    openDialog(dialog);
  });
}

const panel = $('#panel');
panel.addEventListener('close', () => { if (!panel.open) $('#panel-in').replaceChildren(); });
/** A dialog with a title and whatever is put in it. */
export function openPanel(title, content) {
  $('#panel-in').replaceChildren(
    h('div', { class: 'axis' }, h('h2', { id: 'panel-title', class: 'beside-title', text: title })), content);
  openDialog(panel);
}
export const closePanel = () => panel.close();

// ---------- Messages in place of a list ----------

export function stateMessage(box, { title, text, action }) {
  // Lists are painted every second: if the message is the same it is left alone, or its button would lose the focus.
  box.run = action && action.run;
  const sig = JSON.stringify([title, text, action && action.label]);
  if (!box.hidden && box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  box.classList.add('state-msg');
  box.replaceChildren(h('strong', { text: title }));
  if (text) box.append(h('span', { text }));
  if (action) box.append(h('button', { class: 'btn solid', type: 'button', text: action.label, onclick: () => box.run() }));
  box.hidden = false;
}

// ---------- Forms ----------

/** A label, its field and, if needed, a line of help underneath. */
export function field(label, input, hint) {
  if (hint) input.setAttribute('aria-describedby', hint.id);
  return h('div', { class: 'field' }, h('label', { for: input.id, text: label }), input, hint);
}
/** Options with a circle: [[value, label, hint]]. Returns the element; `pick` gets the value chosen. */
export function radios(name, options, chosen, pick) {
  return options.map(([value, label, hint, disabled]) => h('label', null,
    h('input', { type: 'radio', name, value, id: `${name}-${value}`, checked: value === chosen, disabled,
      onchange: () => pick(value) }),
    h('span', { text: label }), hint && h('span', { class: 'hint', text: hint })));
}
/** A list of choices that opens: [[value, label]]. */
export function select(props, options, chosen) {
  const el = h('select', props, ...options.map(([value, label]) => h('option', { value, text: label, selected: value === chosen })));
  return { el: h('span', { class: 'select' }, el), select: el };
}
export function showError(node, text) {
  node.textContent = text || '';
  node.hidden = !text;
}

// ---------- Covers ----------

const PREFIX = /^(?:\[[^\]]{1,12}\]\s*|(?:[A-Z]{2,3}|4K|UHD|FHD|HD)\s*[|:\-]\s*)+/;
function initials(name) {
  const found = String(name || '').replace(PREFIX, '').split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  return found.length ? found.slice(0, 2).map((word) => Array.from(word)[0]).join('').toUpperCase() : '?';
}

export function fillCover(cover, url, name) {
  if (!url) {
    cover.replaceChildren(h('span', { class: 'initials', text: initials(name) }));
    return;
  }
  const img = h('img', { src: url, alt: '', loading: 'lazy', decoding: 'async' });
  img.dataset.initials = initials(name);
  cover.replaceChildren(img);
}
document.addEventListener('error', (ev) => {
  const img = ev.target;
  if (!img || img.tagName !== 'IMG') return;
  if (img.dataset.initials) img.replaceWith(h('span', { class: 'initials', text: img.dataset.initials }));
  else img.remove();
}, true);

const cssPct = (part) => `${Math.round(Math.min(1, Math.max(0, part)) * 1000) / 10}%`;

/** Grey: you do not have it. In colour: you do. While it comes down, the colour rises to where it has got (part, 0 to 1). */
export function toneCover(cover, tone, part) {
  cover.dataset.tone = tone || '';
  const base = cover.firstElementChild;
  let rise = $('.rise', cover);
  if (!base || part == null || (tone !== 'down' && tone !== 'opt')) {
    if (rise) rise.remove();
    return;
  }
  if (!rise) {
    rise = base.tagName === 'IMG' ? h('img', { class: 'rise', src: base.src, alt: '', decoding: 'async' })
      : h('span', { class: 'initials rise', text: base.textContent });
    cover.append(rise);
  }
  rise.style.setProperty('--left', cssPct(1 - part));
}

// ---------- How long is left ----------

export function meter() {
  const done = h('span');
  const el = h('div', { class: 'meter', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100' }, done);
  return {
    el,
    /** part: from 0 to 1, or null when it is not known. */
    set(part, label) {
      done.style.width = cssPct(part || 0);
      if (part != null) el.setAttribute('aria-valuenow', String(Math.floor(part * 100)));
      else el.removeAttribute('aria-valuenow');
      el.setAttribute('aria-label', label);
    },
  };
}

/** Right of the axis: how long is left, how much is done and the bar, or what the file takes up. Rows and dialogs
    share it. `info` comes from describe() in queue.js. */
export function stateBlock() {
  const left = h('b');
  const done = h('span');
  const fig = h('p', { class: 'fig' }, left, done);
  const bar = meter();
  const text = h('span');
  const end = h('span');
  const foot = h('p', { class: 'foot' }, text, end);
  const sum = h('p', { class: 'sum' });
  const note = h('p', { class: 'note' });
  const el = h('div', { class: 'state' }, fig, bar.el, foot, sum, note);
  let last = '';
  return {
    el,
    /** short: «1 h 05» instead of «1 h 5 min», for the biggest figures. */
    update(info, title, short) {
      const sig = JSON.stringify([info, title, short]);
      if (sig === last) return;
      last = sig;
      const job = !info.sum;
      el.classList.toggle('bad', !!info.bad);
      fig.hidden = foot.hidden = !job;
      bar.el.hidden = !job || info.part === undefined;
      sum.hidden = job;
      note.hidden = !info.note;
      setText(note, info.note || '');
      if (!job) {
        const size = h('span');
        fill(size, info.sum);
        const takes = h('span', { class: 'mins' });
        if (info.takes) fill(takes, rich('done.takes', { time: info.takes }));
        sum.replaceChildren(...(info.takes ? [takes] : []), size);
        return;
      }
      left.className = `${info.mins ? '' : 'word'}${info.bad ? ' bad' : ''}`;
      fill(left, info.mins ? rich('left.figure', { n: number(info.mins), time: fmtMins(info.mins, short) }) : [info.word]);
      fill(done, info.part == null ? [] : rich('left.done', { part: pct(info.part) }));
      if (info.part !== undefined) bar.set(info.part, title);
      setText(text, info.text);
      setText(end, info.end || '');
    },
  };
}

on('reopen', () => showMessage(t('reopen.title'), t('reopen.text')));
