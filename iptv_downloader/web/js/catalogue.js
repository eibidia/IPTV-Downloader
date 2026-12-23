/* Movies and series: the lists, their categories, the search and the covers. */
import { $, $$, S, emit, fill, get, h, isCatalogue, keyOf, norm, on, searchTerms, setText } from './core.js';
import { capital, commas, fmtDate, fmtInt, fmtMins, inline, pct, t } from './i18n.js';
import { describe, describeSeries, seriesTone, stateOf, toneOf } from './queue.js';
import { fillCover, meter, setTitle, stateMessage, toast, toastError, toneCover } from './ui.js';

const empty = () => ({ sel: 'all', cats: [], names: new Map(), items: [], byId: new Map(), filtered: [], rendered: 0,
  fresh: 0, dated: true, since: 0, loaded: false, loading: false, stale: false });
export const CAT = { movies: empty(), series: empty() };

const grid = $('#grid');
const pane = $('#view-catalog');
const sentinel = $('#sentinel');
const cards = new Map();        // id → card already painted
const CHUNK = 120;
let painted = null;             // which of the two lists is on the grid

const showMessage = (message) => stateMessage($('#grid-msg'), message);

export function resetCatalogue() {
  CAT.movies = empty();
  CAT.series = empty();
  grid.replaceChildren();
  cards.clear();
  painted = null;
}
on('reset', resetCatalogue);

// Covers are painted in blocks, as the person goes down.
const watcher = new IntersectionObserver((entries) => {
  if (entries.some((e) => e.isIntersecting)) appendChunk();
}, { root: pane, rootMargin: '700px 0px' });
watcher.observe(sentinel);

export function enterCatalogue(type) {
  const c = CAT[type];
  if (!c.loaded) {
    painted = null;
    $('#cats').replaceChildren();
    grid.replaceChildren();
    cards.clear();
    setTitle($('#cat-title'), t(`nav.${type}`));
    setText($('#cat-count'), '');
    if (c.loading) showLoading();
    else load(type);
    return;
  }
  const same = painted === type;
  if (!same) paintCategories(type);
  applyFilter(type, same);
}
/** Only the words change: the category, the search and the place in the list stay as they were. */
on('language', () => {
  if (!painted) return;
  paintCategories(painted);
  applyFilter(painted, true);
  if (!CAT[painted].filtered.length) showNothing(painted);
});
const showLoading = () => showMessage({ title: t('cat.loading'), text: t('cat.loading_text') });

/** Asks the server for the list. refresh: the server asks the provider again. */
export async function load(type, refresh) {
  const c = CAT[type];
  if (c.loading) return;
  c.loading = true;
  if (!c.loaded) showLoading();
  try {
    const [cats, list] = await Promise.all([
      get(`/api/categories?type=${type}`), get(`/api/${type}${refresh ? '?refresh=1' : ''}`)]);
    if (CAT[type] !== c) return;          // the account changed in the meantime
    c.cats = cats.items;
    c.names = new Map(c.cats.map((x) => [x.id, x.name]));
    c.items = list.items;
    c.byId = new Map();
    c.fresh = 0;
    for (const it of c.items) {
      it.words = norm(it.name);
      c.byId.set(it.id, it);
      if (it.is_new) c.fresh++;
    }
    c.dated = c.items.some((it) => it.added || it.last_modified);
    c.since = list.previous_visit;
    c.loaded = true;
    if (c.sel.startsWith('cat:') && !c.names.has(c.sel.slice(4))) c.sel = 'all';
    if (S.view === type) {
      paintCategories(type);
      applyFilter(type);
    }
    if (refresh) toast(t(`cat.updated_${type}`));
  } catch (e) {
    if (c.loaded) toastError(e);
    else if (S.view === type) {
      showMessage({ title: t('cat.failed'), text: e.message, action: { label: t('act.retry'), run: () => load(type) } });
    }
  } finally {
    c.loading = false;
  }
}

// ---------- Categories ----------

function chosenName(c) {
  if (c.sel === 'all') return t(c.dated ? 'cat.all' : 'cat.everything');
  if (c.sel === 'new' || c.sel === 'following') return t(`cat.${c.sel}`);
  return c.names.get(c.sel.slice(4)) || t('cat.other');
}

function paintCategories(type) {
  const c = CAT[type];
  const make = (sel, name, count, title) => h('button', {
    class: 'cat', type: 'button', title, 'data-sel': sel, 'aria-current': c.sel === sel ? 'true' : null,
  }, h('span', { class: 'cat-count', text: fmtInt(count) }), h('span', { class: 'cat-name', text: name }));
  const list = [make('all', t(c.dated ? 'cat.all' : 'cat.everything'), c.items.length, t('cat.all_hint'))];
  if (c.dated) list.push(make('new', t('cat.new'), c.fresh, t('cat.new_hint', { date: fmtDate(c.since) })));
  if (type === 'series') {
    list.push(make('following', t('cat.following'), c.items.filter((i) => i.followed).length, t('cat.following_hint')));
  }
  list.push(h('div', { class: 'cats-break', role: 'presentation' }));
  for (const cat of c.cats) list.push(make(`cat:${cat.id}`, cat.name, cat.count));
  $('#cats').replaceChildren(...list);
}

$('#cats').addEventListener('click', (ev) => {
  const chosen = ev.target.closest('.cat');
  if (!chosen || !isCatalogue()) return;
  CAT[S.view].sel = chosen.dataset.sel;
  for (const x of $$('.cat', $('#cats'))) {
    if (x === chosen) x.setAttribute('aria-current', 'true');
    else x.removeAttribute('aria-current');
  }
  applyFilter(S.view);
});

// ---------- What is shown ----------

function matching(c) {
  let list = c.items;
  if (c.sel === 'new') list = list.filter((i) => i.is_new);
  else if (c.sel === 'following') list = list.filter((i) => i.followed);
  else if (c.sel.startsWith('cat:')) list = list.filter((i) => i.category_id === c.sel.slice(4));
  const terms = searchTerms();
  return terms.length ? list.filter((i) => terms.every((term) => i.words.includes(term))) : list;
}

/** same: this list was already on the grid. If nothing changes, the grid is not rebuilt. */
export function applyFilter(type, same) {
  const c = CAT[type];
  const before = c.filtered;
  c.filtered = matching(c);
  painted = type;
  setTitle($('#cat-title'), chosenName(c));
  setText($('#cat-count'), S.query ? t('cat.results', { n: c.filtered.length, query: S.query })
    : t(`cat.count_${type}`, { n: c.filtered.length }));
  if (same && before.length === c.filtered.length && before.every((x, i) => x === c.filtered[i])) {
    updateCards(null);
    return;
  }
  grid.replaceChildren();
  cards.clear();
  c.rendered = 0;
  pane.scrollTop = 0;
  $('#grid-msg').hidden = true;
  if (c.filtered.length) appendChunk();
  else showNothing(type);
}

function showNothing(type) {
  const c = CAT[type];
  const name = chosenName(c);
  if (S.query && c.sel !== 'all') {
    showMessage({ title: t('search.none', { query: S.query }), text: t('cat.none_in', { name }),
      action: { label: t('cat.search_all'), run: () => { c.sel = 'all'; paintCategories(type); applyFilter(type); $('#search').focus(); } } });
  } else if (S.query) showMessage({ title: t('search.none', { query: S.query }), text: t('search.other_words') });
  else if (c.sel === 'new') showMessage({ title: t('cat.no_new'), text: t('cat.no_new_text', { date: fmtDate(c.since) }) });
  else if (c.sel === 'following') showMessage({ title: t('cat.no_follow'), text: t('cat.no_follow_text') });
  else if (c.sel === 'all') showMessage({ title: t(`cat.no_${type}`), text: t('cat.no_titles_text') });
  else showMessage({ title: t('cat.empty', { name }) });
}

function appendChunk() {
  if (!painted || S.screen !== 'app') return;
  const c = CAT[painted];
  if (c.rendered >= c.filtered.length) return;
  const next = c.filtered.slice(c.rendered, c.rendered + CHUNK);
  const block = document.createDocumentFragment();
  for (const it of next) {
    const card = makeCard(it);
    cards.set(it.id, card);
    block.append(card.el);
  }
  c.rendered += next.length;
  grid.append(block);
  if (c.rendered < c.filtered.length) {
    watcher.unobserve(sentinel);        // measured again: if it is still in sight, another block follows
    watcher.observe(sentinel);
  }
}

// ---------- Covers ----------

function makeCard(it) {
  const card = { it, sig: '', cover: h('span', { class: 'cover' }), meta: h('span', { class: 'meta' }), live: null };
  fillCover(card.cover, it.cover, it.name);
  card.el = h('button', { class: 'card', type: 'button', title: it.name, 'data-id': it.id },
    card.cover, h('span', { class: 'title', text: it.name }), card.meta);
  paintCard(card);
  return card;
}

const waiting = (info) => (info.mins ? t('card.in', { time: fmtMins(info.mins) }) : inline(info.word));
const running = (info, what) => ({ left: info.mins ? fmtMins(info.mins, true) : '', done: info.part == null ? '' : pct(info.part), what });

/** { tone, part, live: { left, done, what }, note } */
function cardState(it) {
  const fresh = it.is_new ? t('card.new') : '';
  if (painted === 'series') {
    const s = describeSeries(it.id);
    const tone = seriesTone(s);
    if (s.busy && s.busy.big) return { tone, part: s.busy.part, live: running(s.busy, s.busy.text) };
    if (s.busy) return { tone, note: waiting(s.busy) };
    return { tone, note: commas(s.bad && t('count.error', { n: s.bad }), s.paused && t('count.paused', { n: s.paused }),
      it.followed && t('card.following'), s.have && t('card.have', { n: s.have })) || fresh };
  }
  const key = keyOf('movie', it.id);
  const state = stateOf(key, it.state);
  if (!state) return { note: fresh };
  const d = S.items.get(key);
  if (!d) return { tone: state === 'done' ? 'mine' : '', note: t(`card.${state}`) };
  const info = describe(d);
  if (info.sum) return { tone: 'mine', note: t(d.opt && d.opt.state === 'done' ? 'card.fitted' : 'card.done') };
  if (info.big) {
    const what = t(d.state === 'done' ? 'card.fitting' : d.state === 'converting' ? 'now.to_mp4' : 'now.downloading');
    return { tone: toneOf(d), part: info.part, live: running(info, what) };
  }
  return { tone: d.state === 'done' ? 'mine' : 'down', part: info.part || null, note: waiting(info) };
}

function paintCard(card) {
  const s = cardState(card.it);
  const sig = JSON.stringify(s);
  if (card.sig === sig) return;
  card.sig = sig;
  toneCover(card.cover, s.tone, s.part);
  if (!s.live) {
    if (card.live) {
      card.live.bar.el.remove();
      card.live.nums.remove();
      card.live = null;
    }
    const year = card.it.year ? String(card.it.year) : '';
    fill(card.meta, [year, year && s.note && ', ', s.note && { b: year ? s.note : capital(s.note) }]);
    return;
  }
  if (!card.live) {
    card.live = { bar: meter(), nums: h('span', { class: 'nums' }) };
    card.cover.after(card.live.bar.el, card.live.nums);
  }
  card.live.bar.set(s.part, `${s.live.what}: ${card.it.name}`);
  card.live.nums.hidden = !s.live.left && !s.live.done;
  card.live.nums.replaceChildren(h('b', { text: s.live.left }), h('span', { text: s.live.done }));
  fill(card.meta, [s.live.what]);
}

/** Brings the covers of those keys up to date, or every painted one when keys is null. */
function updateCards(keys) {
  // A removed episode no longer says which series it was from: with series, all of them are looked at.
  if (keys === null || painted === 'series') {
    for (const card of cards.values()) paintCard(card);
    return;
  }
  for (const key of keys) {
    const card = key.startsWith('movie-') && cards.get(Number(key.split('-')[1]));
    if (card) paintCard(card);
  }
}
on('queue', (keys) => { if (isCatalogue()) updateCards(keys); });

grid.addEventListener('click', (ev) => {
  const el = ev.target.closest('.card');
  const card = el && cards.get(Number(el.dataset.id));
  if (card && isCatalogue()) emit('open', S.view, card.it);
});

// ---------- Series being followed ----------

export function setFollowed(id, followed) {
  const c = CAT.series;
  const it = c.byId.get(id);
  if (it) it.followed = followed;
  const count = $('#cats .cat[data-sel="following"] .cat-count');
  if (count) setText(count, fmtInt(c.items.filter((i) => i.followed).length));
  const card = painted === 'series' && cards.get(id);
  if (card) paintCard(card);
  if (painted === 'series' && c.sel === 'following') c.stale = true;    // rebuilt when the dialog closes
}
export function settleFollowed() {
  if (!CAT.series.stale) return;
  CAT.series.stale = false;
  if (S.view === 'series') applyFilter('series');
}
