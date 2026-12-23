/* The Downloads view: what is under way and how long it has left, what can be optimized and what is in the folder. */
import { $, $$, S, can, deviceOf, emit, fill, h, norm, on, post, searchTerms, setText, total } from './core.js';
import { aboutOf, commas, fmtBytes, fmtMins, fmtSpan, rich, t, titleOf } from './i18n.js';
import { actionsFor, clockIn, describe, fetchQueue, hasSizes, isFitting, isOffered, leftAll, minsLeft, offerOf, runAction,
  sizeOf, sourceSize, toneOf, usualEstimate, usualLevel, workFor } from './queue.js';
import { fillCover, refocus, stateBlock, stateMessage, toastError, toneCover, viewEl } from './ui.js';

const view = $('#view-downloads');
const SECTIONS = ['now', 'offer', 'ready', 'gone'].map((name) => {
  const el = $(`#sec-${name}`);
  return { name, el, list: $('.dl-list', el) };
});
const rows = new Map();     // key → row already painted

function sectionOf(it) {
  if (it.state !== 'done') return 'now';
  if (!it.file_exists) return 'gone';
  return isFitting(it) ? 'now' : isOffered(it) ? 'offer' : 'ready';
}

// ---------- The order of what is under way ----------

/** What works, what waits, what is stopped and the errors. */
function rank(it) {
  if (it.state === 'done') return it.opt.state === 'running' ? 1 : 2;
  return { downloading: 0, converting: 0, waiting_line: 2, queued: 2, paused: 3, error: 4 }[it.state];
}
let order = [];
/** What waits goes by when it ends, be it a download or an optimization. Two that end almost at the same time do not
    swap places with every calculation: they stay as they were. */
function sortNow(items) {
  const at = new Map(order.map((key, i) => [key, i]));
  const when = (it) => it.ready_s ?? Infinity;
  items.sort((a, b) => rank(a) - rank(b) || (rank(a) === 2 && (when(a) - when(b) || a.ahead - b.ahead)) || 0);
  for (let i = 1; i < items.length; i++) {
    const [a, b] = [items[i - 1], items[i]];
    if (rank(a) === 2 && rank(b) === 2 && at.get(b.key) < at.get(a.key) && when(b) - when(a) < 60) {
      items[i - 1] = b;
      items[i] = a;
    }
  }
  order = items.map((it) => it.key);
}

// ---------- Rows ----------

function makeRow(it) {
  const row = { cover: h('span', { class: 'cover' }), title: h('p', { class: 'row-title' }), sub: h('p', { class: 'row-sub' }),
    state: stateBlock(), actions: h('div', { class: 'row-actions' }), sig: '' };
  fillCover(row.cover, it.cover, titleOf(it));
  row.el = h('li', { class: 'row', 'data-key': it.key }, h('div', { class: 'who' }, row.title, row.sub), row.actions, row.cover, row.state.el);
  return row;
}

function paintRow(row, it, lone) {
  const title = titleOf(it);
  const about = aboutOf(it);
  const info = describe(it);
  const cls = `row ${info.sum ? 'done' : info.big ? 'big' : 'small'}`;
  if (row.el.className !== cls) row.el.className = cls;
  toneCover(row.cover, toneOf(it), info.sum ? null : info.part);
  setText(row.title, title);
  setText(row.sub, commas(about, it.source === 'auto' && t('dl.auto')));
  row.state.update(info, title, info.big);
  const acts = actionsFor(it, lone);
  const sig = JSON.stringify([acts, title]);
  if (sig === row.sig) return;
  row.sig = sig;
  if (menuFrom && row.actions.contains(menuFrom)) closeMenu();
  const spoken = commas(title, about);
  row.actions.replaceChildren(...acts.main.map((a) => h('button', { class: `btn ${a.cls || ''}`, type: 'button',
    text: a.short || a.label, 'aria-label': `${a.short || a.label}: ${spoken}`, 'data-action': a.id })));
  if (acts.more.length) {
    row.actions.append(h('button', { class: 'btn quiet', type: 'button', text: t('act.more'), 'aria-label': `${t('act.more_actions')}: ${spoken}`,
      'aria-haspopup': 'menu', 'aria-expanded': 'false', 'data-action': 'more' }));
  }
}

view.addEventListener('click', (ev) => {
  const pressed = ev.target.closest('.row [data-action]');
  if (!pressed) return;
  const { key } = pressed.closest('.row').dataset;
  if (pressed.dataset.action === 'more') toggleMenu(pressed, key);
  else runAction(key, pressed.dataset.action);
});

/** A row can change section, or go, while it is being used with the keyboard: the focus is not lost. */
function rememberFocus() {
  const at = document.activeElement;
  if (!at || !view.contains(at)) return () => {};
  const li = at.closest('.row');
  const index = li ? $$('.row', view).indexOf(li) : 0;
  return () => {
    if (at === document.activeElement && at.getClientRects().length) return;
    const row = li && rows.get(li.dataset.key);
    const shown = $$('.row', view).filter((x) => !x.hidden);
    const home = row ? row.el : shown[Math.min(index, shown.length - 1)];
    refocus((home && ($(`[data-action="${at.dataset.action}"]`, home) || $('button', home))) || viewEl());
  };
}

// ---------- The whole view ----------

export function enterDownloads() {
  renderDownloads();
  fetchQueue();
}
on('queue', () => { if (S.view === 'downloads') renderDownloads(); });
on('settings', () => { if (S.view === 'downloads') renderDownloads(); });
on('reset', () => {
  for (const row of rows.values()) row.el.remove();
  rows.clear();
  order = [];
});

export function renderDownloads() {
  const restoreFocus = rememberFocus();
  const groups = { now: [], offer: [], ready: [], gone: [] };
  for (const it of S.items.values()) groups[sectionOf(it)].push(it);
  sortNow(groups.now);
  const offers = groups.offer.filter((it) => offerOf(it) === 'offer');
  const terms = searchTerms();
  const visible = {};
  for (const [key, row] of rows) {
    if (S.items.has(key)) continue;
    row.el.remove();
    rows.delete(key);
  }
  for (const { name, el, list } of SECTIONS) {
    const items = groups[name];
    // Those that no longer belong here leave first: that way only the ones that change place move.
    const here = new Set(items.map((it) => it.key));
    for (const li of [...list.children]) if (!here.has(li.dataset.key)) li.remove();
    visible[name] = 0;
    items.forEach((it, i) => {
      if (!rows.has(it.key)) rows.set(it.key, makeRow(it));
      const row = rows.get(it.key);
      paintRow(row, it, offers.length === 1);
      const words = terms.length ? norm(`${titleOf(it)} ${aboutOf(it)}`) : '';
      row.el.hidden = !terms.every((term) => words.includes(term));
      if (!row.el.hidden) visible[name]++;
      if (list.children[i] !== row.el) list.insertBefore(row.el, list.children[i] || null);
    });
    el.hidden = !visible[name];
  }
  const device = deviceOf();
  setText($('#dest'), S.settings && S.settings.dest_dir ? t('dl.in', { folder: S.settings.dest_name }) : '');
  setText($('#h-offer'), device ? t('dl.offers', { device: device.name }) : '');
  $('#caps').hidden = groups.now.every((it) => it.state === 'error');
  renderLeft();
  renderOffers(offers, device);
  renderSaved(groups.ready);
  $('#btn-clear-gone').hidden = groups.gone.length < 2 || terms.length > 0;
  const go = $('#btn-go-offers');       // with a season in the queue, the offers are a long way down
  go.hidden = !visible.now || !visible.offer || !offers.length;
  setText(go, t('dl.see_offers', { n: offers.length }));

  const box = $('#dl-msg');
  if (!S.loaded) stateMessage(box, { title: t('dl.loading') });
  else if (!S.items.size) {
    stateMessage(box, { title: t('dl.none'), text: device && can('optimize') ? t('dl.none_device', { device: device.name }) : t('dl.none_text'),
      action: { label: t('dl.see_movies'), run: () => { location.hash = '#/movies'; } } });
  } else if (!Object.values(visible).some(Boolean)) {
    stateMessage(box, { title: t('search.none', { query: S.query }), text: t('search.other_words') });
  } else box.hidden = true;
  restoreFocus();
}

/** «Everything ready in 25 min, at 22:05». What cannot be worked out is said. */
function renderLeft() {
  const { last, pending, unknown } = leftAll();
  const p = $('#left-sum');
  p.hidden = !pending;
  if (!pending) return;
  const items = [...S.items.values()];
  const args = last && { time: fmtMins(minsLeft(last.key, last.ready_s)), clock: clockIn(last.key, last.ready_s) };
  const waits = items.some((it) => it.state === 'waiting_line');
  if (unknown && (S.paused || waits)) {
    fill(p, [t(S.paused ? 'left.paused' : 'left.waiting', { n: unknown }), ...(last ? ['. ', ...rich('left.fitting', args)] : [])]);
  } else if (last && unknown) fill(p, rich('left.more', { ...args, n: unknown }));
  else if (last) fill(p, rich('left.all', args));
  else fill(p, [items.some((it) => it.state === 'downloading') ? t('left.working_out') : t('left.queued', { n: pending })]);
}

// ---------- Several offers at once ----------

const sum = { from: h('p', { class: 'xl from' }), to: h('p', { class: 'xl to' }), text: h('p', { class: 'offer-text' }), keys: [] };
sum.button = h('button', { class: 'btn solid', type: 'button', onclick: () => emit('optimize', sum.keys) });
$('#offer-sum').append(sum.from, h('div', { class: 'offer-to' }, sum.to, sum.button), sum.text);

function renderOffers(offers, device) {
  const box = $('#offer-sum');
  box.hidden = offers.length < 2 || !!S.query;
  if (box.hidden) return;
  sum.keys = offers.map((it) => it.key);
  const sized = offers.filter((it) => hasSizes(it, device));
  const before = total(sized, sourceSize);
  const after = Math.min(before, total(sized, (it) => usualEstimate(it, device)));
  setText(sum.from, sized.length ? t('offer.from', { size: fmtBytes(before) }) : t('offer.takes', { n: offers.length }));
  setText(sum.to, sized.length ? t('offer.to', { size: fmtBytes(after) }) : fmtBytes(total(offers, sizeOf)));
  const secs = total(sized, (it) => workFor(it, device, usualLevel(it, device)));
  const blind = offers.length - sized.length;
  const parts = [];
  if (sized.length) parts.push(t('offer.what', { n: sized.length, device: device.name }));
  if (secs) parts.push(t('offer.time', { time: fmtSpan(secs) }));
  if (blind) parts.push(t(sized.length ? 'offer.others' : 'offer.blind', { n: blind }));
  setText(sum.text, parts.join(' '));
  setText(sum.button, t('offer.all', { n: offers.length }));
}

function renderSaved(ready) {
  const done = ready.filter((it) => it.opt && it.opt.state === 'done' && it.opt.original !== 'keep' && !it.opt.note);
  const saved = total(done, (it) => it.opt.size_before - sizeOf(it));
  const p = $('#ready-sum');
  p.hidden = !(saved > 0) || !!S.query;
  if (!p.hidden) fill(p, rich('dl.saved', { size: fmtBytes(saved), n: done.length }));
}

// ---------- Buttons at the top ----------

export async function openFolder() {
  try { await post('/api/open-folder'); } catch (e) { toastError(e); }
}
$('#btn-open-dest').addEventListener('click', openFolder);
$('#btn-go-offers').addEventListener('click', () => {
  $('#sec-offer').scrollIntoView({ block: 'start' });
  $('#h-offer').focus({ preventScroll: true });
});
$('#btn-clear-gone').addEventListener('click', async () => {
  const keys = [...S.items.values()].filter((it) => sectionOf(it) === 'gone').map((it) => it.key);
  try {
    for (const key of keys) await post(`/api/downloads/${key}/remove`);
  } catch (e) {
    toastError(e);
  }
  await fetchQueue();
  if (!document.activeElement || document.activeElement === document.body) refocus(viewEl());
});

// ---------- The «More» menu ----------

const menu = $('#menu');
let menuFrom = null;    // the button that opened it
let menuTop = 0;        // where that button was: if it moves, the menu closes
let pressed = null;     // button pressed with its menu already open: that click only closes it

document.addEventListener('pointerdown', () => { pressed = menuFrom; }, true);

function toggleMenu(from, key) {
  const again = pressed === from;
  pressed = null;
  closeMenu();
  const it = S.items.get(key);
  if (again || !it) return;
  menu.replaceChildren(...actionsFor(it, false).more.map((a) => h('button', { type: 'button', role: 'menuitem', tabindex: '-1', text: a.label,
    onclick: () => { closeMenu(); runAction(key, a.id); } })));
  menuFrom = from;
  from.setAttribute('aria-expanded', 'true');
  menu.showPopover();
  const b = from.getBoundingClientRect();
  const m = menu.getBoundingClientRect();
  menuTop = b.top;
  const under = b.bottom + 8;
  menu.style.left = `${Math.max(8, Math.min(b.right - m.width, innerWidth - m.width - 8))}px`;
  menu.style.top = `${under + m.height > innerHeight - 8 ? Math.max(8, b.top - m.height - 8) : under}px`;
  menu.firstElementChild.focus();
}

export function closeMenu() {
  if (menu.matches(':popover-open')) menu.hidePopover();      // gives the focus back to the button
  if (menuFrom) menuFrom.setAttribute('aria-expanded', 'false');
  menuFrom = null;
}
menu.addEventListener('beforetoggle', (ev) => {
  if (ev.newState !== 'closed' || !menuFrom) return;
  menuFrom.setAttribute('aria-expanded', 'false');
  menuFrom = null;
});
menu.addEventListener('keydown', (ev) => {
  const items = [...menu.children];
  const i = items.indexOf(document.activeElement);
  const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: -1 }[ev.key];
  if (ev.key === 'Tab') closeMenu();
  if (to === undefined) return;
  ev.preventDefault();
  items[(to + items.length) % items.length].focus();
});
view.addEventListener('scroll', () => {
  if (menuFrom && Math.abs(menuFrom.getBoundingClientRect().top - menuTop) > 4) closeMenu();
}, { passive: true });
window.addEventListener('resize', closeMenu);
