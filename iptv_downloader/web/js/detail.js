/* The dialog of a movie or a series. */
import { $, $$, S, button, fill, get, h, keyOf, on, post } from './core.js';
import { capital, commas, fmtDate, fmtRating, fmtSpan, t } from './i18n.js';
import { CAT, setFollowed, settleFollowed } from './catalogue.js';
import { STATE_NAME, actionsFor, describe, describeSeries, enqueue, runAction, seriesTone, shortStatus, stateOf, toneOf } from './queue.js';
import { fillCover, openDialog, stateBlock, stateMessage, toast, toastError, toneCover } from './ui.js';

const dialog = $('#detail');
const inside = $('#detail-in');
let open = null;        // what is being shown: { type, it, key, body, cover, state… }

/** The title whose dialog is open, so that notices do not repeat what is already in sight. */
export const openKey = () => (open && open.key) || null;

dialog.addEventListener('close', () => {
  if (dialog.open) return;          // the event comes a moment later, and another title may already be there
  open = null;
  inside.replaceChildren();
  settleFollowed();
});
on('open', show);
on('queue', refresh);

function show(type, it) {
  const movie = type === 'movies';
  const when = fmtDate(movie ? it.added : it.last_modified);
  const rating = fmtRating(it.rating);
  const facts = [
    commas(it.year && String(it.year), rating && t('detail.rating', { rating })),
    commas(CAT[type].names.get(it.category_id), when && t(movie ? 'detail.added' : 'detail.updated', { date: when })),
  ];
  const cover = h('span', { class: 'cover' });
  fillCover(cover, it.cover, it.name);
  const body = h('div', { class: 'd-body' });
  inside.className = 'detail-in axis';
  inside.replaceChildren(
    h('div', { class: 'd-top' }, button(t('act.close'), () => dialog.close(), { autofocus: true })),
    cover,
    h('div', null, h('h2', { id: 'detail-title', text: it.name }),
      ...facts.filter(Boolean).map((text) => h('p', { class: 'facts-line', text: capital(text) })), body));
  open = { type, it, body, cover, state: stateBlock() };
  if (movie) {
    open.key = keyOf('movie', it.id);
    open.buttons = h('div', { class: 'd-buttons' });
    body.append(open.state.el, open.buttons);
  } else loadEpisodes(open);
  refresh();
  openDialog(dialog);
}

function refresh() {
  if (!open) return;
  if (open.type === 'movies') refreshMovie(open);
  else {
    refreshSeries(open);
    refreshEpisodes(open);
  }
}

// ---------- A movie ----------

const MAIN = new Set(['optimize', 'resume', 'retry', 'again']);
function refreshMovie(ctx) {
  const d = S.items.get(ctx.key);
  const state = stateOf(ctx.key, ctx.it.state);
  const info = d && state ? describe(d) : null;
  ctx.state.el.hidden = !state;
  if (state) ctx.state.update(info || { sum: [t(STATE_NAME[state])] }, ctx.it.name, true);
  toneCover(ctx.cover, d && state ? toneOf(d) : state === 'done' ? 'mine' : '', info && !info.sum ? info.part : null);
  const acts = d && state ? actionsFor(d, true) : null;
  const sig = JSON.stringify([state, acts]);
  if (ctx.sig === sig) return;
  ctx.sig = sig;
  const focused = ctx.buttons.contains(document.activeElement);
  const out = [];
  if (!state) {
    out.push(button(t('act.download'), () => enqueue([{ kind: 'movie', id: ctx.it.id }], 'movie'), { class: 'btn solid' }));
  } else if (acts) {
    for (const a of [...acts.main, ...acts.more]) {
      if (a.id === 'remove' || a.id === 'opt-keep') continue;     // that is decided in Downloads
      out.push(button(a.label, () => runAction(ctx.key, a.id), { class: `btn${!out.length && MAIN.has(a.id) ? ' solid' : ''}` }));
    }
  }
  if (state && state !== 'done') out.push(h('a', { class: 'btn', href: '#/downloads', text: t('detail.see_downloads'), onclick: () => dialog.close() }));
  ctx.buttons.replaceChildren(...out);
  if (focused && out.length) out[0].focus();
}

// ---------- A series ----------

/** The whole series: the same that is told about a movie while something is missing. */
function refreshSeries(ctx) {
  const s = describeSeries(ctx.it.id);
  ctx.state.el.hidden = !s.busy;
  if (s.busy) ctx.state.update(s.busy, ctx.it.name, true);
  toneCover(ctx.cover, seriesTone(s), s.busy && s.busy.part);
}

async function loadEpisodes(ctx) {
  ctx.body.replaceChildren(h('p', { class: 'soft', role: 'status', text: t('detail.loading') }));
  try {
    ctx.info = await get(`/api/series/${ctx.it.id}`);
    if (open === ctx) fillSeries(ctx);
  } catch (e) {
    if (open !== ctx) return;             // it was closed in the meantime
    const box = h('div');
    stateMessage(box, { title: t('detail.failed'), text: e.message, action: { label: t('act.retry'), run: () => loadEpisodes(ctx) } });
    ctx.body.replaceChildren(box);
  }
}

function fillSeries(ctx) {
  const { info } = ctx;
  const follow = h('input', { type: 'checkbox', id: 'follow', 'aria-describedby': 'follow-help' });
  follow.checked = info.followed;
  follow.addEventListener('change', async () => {
    try {
      info.followed = (await post('/api/follow', { series_id: info.id, follow: follow.checked })).followed;
      setFollowed(info.id, info.followed);
      toast(t(info.followed ? 'follow.on' : 'follow.off'));
    } catch (e) {
      toastError(e);
    }
    follow.checked = info.followed;
  });
  ctx.body.replaceChildren(ctx.state.el, ...[
    info.plot && h('p', { class: 'plot', text: info.plot }),
    h('div', { class: 'follow' }, follow, h('label', { for: 'follow', text: t('follow.label') }),
      h('p', { class: 'hint', id: 'follow-help', text: t('follow.hint') })),
    !info.seasons.length && h('p', { class: 'soft', text: t('detail.no_episodes') }),
  ].filter(Boolean));
  if (!info.seasons.length) return;

  ctx.tabs = h('div', { class: 'seasons', role: 'tablist', 'aria-label': t('detail.seasons'), 'aria-orientation': 'vertical' },
    ...info.seasons.map((s) => h('button', { type: 'button', role: 'tab', text: t('detail.season', { n: String(s.season) }),
      'data-season': s.season, 'aria-controls': 'season-panel', onclick: () => pickSeason(ctx, s) })));
  ctx.tabs.addEventListener('keydown', (ev) => {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[ev.key];
    if (!step) return;
    ev.preventDefault();
    const { seasons } = info;
    const next = (seasons.indexOf(ctx.season) + step + seasons.length) % seasons.length;
    pickSeason(ctx, seasons[next]);
    ctx.tabs.children[next].focus();
  });
  ctx.panel = h('div', { role: 'tabpanel', id: 'season-panel' });
  inside.append(ctx.tabs, ctx.panel);
  pickSeason(ctx, info.seasons[0]);
}

function pickSeason(ctx, season) {
  ctx.season = season;
  for (const tab of $$('[role="tab"]', ctx.tabs)) {
    const chosen = Number(tab.dataset.season) === season.season;
    tab.setAttribute('aria-selected', String(chosen));
    tab.tabIndex = chosen ? 0 : -1;
  }
  ctx.panel.setAttribute('aria-label', t('detail.season', { n: String(season.season) }));
  ctx.rows = new Map();
  const list = h('ol', { class: 'eps' });
  for (const ep of season.episodes) {
    const cell = h('span', { class: 'ep-cell' });
    const name = ep.title || t('title.episode', { n: ep.num });
    list.append(h('li', null, h('span', { class: 'ep-num', text: String(ep.num) }),
      h('span', { class: 'ep-title' }, name, ep.secs && h('span', { class: 'ep-dur', text: `, ${fmtSpan(ep.secs)}` })), cell));
    ctx.rows.set(keyOf('episode', ep.id), { ep, name, cell });
  }
  ctx.whole = button(t('detail.download_season'), async () => {
    if (ctx.busy) return;
    ctx.busy = true;
    await enqueue(null, 'episode', '/api/queue/season', { series_id: ctx.info.id, season: season.season });
    ctx.busy = false;
  });
  ctx.panel.replaceChildren(h('div', { class: 'season-bar' },
    h('p', { text: t('count.episodes', { n: season.episodes.length }) }), ctx.whole), list);
  refreshEpisodes(ctx);
}

function refreshEpisodes(ctx) {
  if (!ctx.rows) return;
  let missing = 0;
  for (const [key, row] of ctx.rows) {
    const d = S.items.get(key);
    const state = stateOf(key, row.ep.state);
    if (!state) missing++;
    const parts = !state ? [] : d ? shortStatus(d) : [t(STATE_NAME[state])];
    const sig = JSON.stringify([state, parts]);
    if (row.sig === sig) continue;
    row.sig = sig;
    if (row.state === state && row.text) {      // only the count changes: the buttons are left alone
      fill(row.text, parts);
      continue;
    }
    row.state = state;
    row.text = null;
    const focused = row.cell.contains(document.activeElement);
    const labelled = (id, run) => button(t(id), run, { 'aria-label': `${t(id)}: ${row.name}` });
    if (!state) {
      row.cell.replaceChildren(labelled('act.download',
        () => enqueue([{ kind: 'episode', id: row.ep.id, series_id: ctx.info.id }], 'episode')));
    } else {
      row.text = h('span', { tabindex: '-1' });
      fill(row.text, parts);
      row.cell.replaceChildren(row.text);
      if (state === 'error') row.cell.append(labelled('act.retry', () => runAction(key, 'retry')));
    }
    if (focused) row.cell.firstElementChild.focus();
  }
  ctx.whole.hidden = missing === 0;
}
