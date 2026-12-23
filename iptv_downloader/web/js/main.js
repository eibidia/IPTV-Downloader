/* The start of the page, what it asks every now and then, the header and the routes. */
import { $, $$, APP, S, can, emit, get, h, isCatalogue, loadSettings, on, post, saveSettings, setText } from './core.js';
import { LANGS, browserLang, commas, fmtDate, fmtMins, number, say, t, useLanguage } from './i18n.js';
import { CAT, applyFilter, enterCatalogue, load as loadCatalogue, resetCatalogue } from './catalogue.js';
import { openKey } from './detail.js';
import { closeMenu, enterDownloads, renderDownloads } from './downloads.js';
import { fetchQueue, leftAll, minsLeft } from './queue.js';
import { confirmQuit, enterSettings } from './settings.js';
import { enterSetup, needs } from './setup.js';
import { sheetOpen } from './sheet.js';
import { fitTitle, refocus, showMessage, showScreen, toast, toastError, viewEl } from './ui.js';

// ---------- Start, sign in and sign out ----------

async function boot() {
  await useLanguage(browserLang());
  try {
    S.session = await get('/api/session');
  } catch (e) {
    if (S.screen === 'boot') showMessage(t('closed.no_connection'), e.status === 0 ? t('closed.not_open') : e.message);
    return;
  }
  const { lang } = S.session;
  if (lang && lang !== document.documentElement.lang) await useLanguage(lang);
  // The server names the folders, so it has to know the language even if nobody has chosen one.
  if (!lang) post('/api/settings', { lang: document.documentElement.lang }).catch(() => { /* English, then */ });
  pollStatus();
  queueLoop();
  enterSetup(S.session.setup, S.session.error && say(S.session.error));
}

on('ready', async () => {
  try {
    await loadSettings();
  } catch (e) {
    toastError(e);
  }
  $('#brand-note').hidden = !S.session.demo;
  showScreen('app');
  showNeeds();
  fetchQueue();
  route();
});

function forget() {
  emit('reset');
  S.settings = null;
  S.view = null;
  S.query = '';
  for (const el of searches) el.value = '';
}

/** The server says there is no account any more. If it was not from here (another tab, for instance), it is explained. */
async function signedOut() {
  if (S.screen !== 'app' || S.leaving) return;
  S.leaving = true;
  try { S.session = await get('/api/session'); } catch (_) { /* what there was will do */ }
  S.leaving = false;
  forget();
  enterSetup('provider', t('login.over'));
}
on('signed-out', signedOut);

on('sign-out', async () => {
  S.leaving = true;
  try {
    S.session = await post('/api/sign-out');
    forget();
    enterSetup('provider');
  } catch (e) {
    toastError(e);
  } finally {
    S.leaving = false;
  }
});

on('quit', async () => {
  let status = S.status || {};
  try { status = await get('/api/status'); } catch (_) { /* the last one known */ }
  if (!await confirmQuit(status)) return;
  S.quitting = true;
  clearTimeout(statusTimer);
  clearTimeout(queueTimer);
  try { await post('/api/quit'); } catch (_) { /* it closes anyway */ }
  document.title = APP;
  showMessage(t('closed.title'), t('closed.text'));
});

/** The languages, each by its own name: under the app's, and under the title of the first run. */
for (const box of $$('.langs')) {
  box.append(...Object.entries(LANGS).map(([lang, name]) => h('button', { type: 'button', lang, text: name,
    onclick: () => emit('pick-language', lang) })));
}
/** The fixed texts change first. Whoever has painted others draws them again on hearing «language». */
on('pick-language', async (lang) => {
  if (lang === document.documentElement.lang) return;
  await useLanguage(lang);
  try { await saveSettings({ lang }); } catch (e) { toastError(e); }
  emit('language');
});

/** ffmpeg is missing: a strip under the header until it is there. */
function showNeeds() {
  const box = needs();
  $('#needs').replaceChildren(...(box ? [box] : []));
  $('#needs').hidden = !box;
}
on('checked', () => { $('#needs').hidden = can('ffmpeg'); });

// ---------- Heartbeat ----------

let statusTimer = 0;
let queueTimer = 0;
let failures = 0;
let lastNotice = 0;
let firstTime = true;
let seen = '';          // what the last status looked like: if it changes, the queue is asked for again

async function pollStatus() {
  clearTimeout(statusTimer);
  if (S.quitting) return;
  let status = null;
  try {
    status = await get(`/api/status${lastNotice ? `?since=${lastNotice}` : ''}`);
    failures = 0;
    $('#offline').hidden = true;
  } catch (e) {
    if (e.status === 0 && ++failures >= 3) $('#offline').hidden = false;
  }
  statusTimer = setTimeout(pollStatus, 2000);
  if (!status) return;
  S.status = status;
  S.paused = status.paused_all;
  if (!status.signed_in) signedOut();
  if (S.screen !== 'app') return;
  renderTop();
  showNotices(status.notices);
  const sig = JSON.stringify([status.counts, status.paused_all, status.active && [status.active.key, status.active.state],
    status.optimizing && status.optimizing.key, status.opt]);
  if (sig !== seen) {
    seen = sig;
    fetchQueue();
  }
}
on('poll', () => {
  clearTimeout(statusTimer);
  statusTimer = setTimeout(pollStatus, 50);
});

/** While something is under way or a list of its state is on the screen, every second. */
async function queueLoop() {
  if (S.quitting) return;
  const busy = S.status && (S.status.active || S.status.optimizing);
  if (S.screen === 'app' && !document.hidden && (busy || S.view === 'downloads')) await fetchQueue();
  queueTimer = setTimeout(queueLoop, 1000);
}
on('queue', renderTop);

/** On opening, only the last of the recent ones comes out, and not if it was already seen: the rest is in Downloads. */
function showNotices(notices) {
  let fresh = notices.filter((n) => n.id > lastNotice);
  if (firstTime) {
    let seenAt = 0;
    try { seenAt = Number(sessionStorage.getItem('last-notice')) || 0; } catch (_) { /* no storage */ }
    fresh = fresh.slice(-1).filter((n) => n.at > Math.max(Date.now() / 1000 - 600, seenAt));
  }
  firstTime = false;
  if (notices.length) lastNotice = Math.max(lastNotice, notices[notices.length - 1].id);
  for (const n of fresh) {
    // If that offer is already in sight (in its dialog or in the sheet), the notice does not repeat the button.
    const key = n.action && n.action.type === 'optimize' && n.action.key;
    const offer = key && !sheetOpen() && openKey() !== key;
    toast(say(n.message), offer ? { action: { label: t('act.optimize'), run: () => emit('optimize', [key]) } } : {});
    try { sessionStorage.setItem('last-notice', n.at); } catch (_) { /* no storage */ }
  }
}

// ---------- Header: the line, the pause and what is left ----------

function expiry() {
  const acc = S.session.account;
  if (!acc || S.session.provider.kind === 'm3u') return '';
  if (!acc.exp_date) return t('line.no_expiry');
  return t(acc.exp_date * 1000 < Date.now() ? 'line.expired' : 'line.expires', { date: fmtDate(acc.exp_date) });
}

function renderTop() {
  const { status } = S;
  if (!status || S.screen !== 'app') return;
  const { line, counts } = status;
  const most = line.max_connections;      // null when the provider does not say
  const downloading = status.active && status.active.state === 'downloading';
  const used = Math.max(line.active_cons || 0, downloading ? 1 : 0);
  let text = '';
  let note = expiry();
  if (line.busy) {
    text = t('line.busy', { n: most || 1 });
    note = counts.waiting_line ? t('line.waiting', { n: counts.waiting_line }) : t('line.tv');
  } else if (most > 1 && used) text = t('line.using_of', { n: used, most });
  else if (most && downloading) text = t('line.using');
  else if (most) text = t('line.free', { n: most });
  if (S.paused) note = t('line.paused');
  setText($('#line-text'), text);
  setText($('#line-note'), note);

  const pause = $('#btn-pause');
  pause.classList.toggle('solid', S.paused);
  setText(pause, t(S.paused ? 'line.resume' : 'line.pause'));
  pause.title = t(S.paused ? 'line.resume_hint' : most === 1 ? 'line.pause_hint_one' : 'line.pause_hint');
  setText($('#pause-help'), pause.title);

  const left = leftAll();
  const nav = navNote(status, left);
  $('#nav-note').hidden = !nav;
  setText($('#nav-note'), nav);
  if (S.view) {     // in the browser's tab, to see it from another window
    const timed = left.last && !(S.paused && left.unknown);
    document.title = `${timed ? allLeft(left) : t(`nav.${S.view}`)}, ${APP}`;
  }
}

/** «25 min left» or, when somebody's time is not known, «More than 25 min». */
function allLeft({ last, unknown }) {
  const mins = minsLeft(last.key, last.ready_s);
  return t(unknown ? 'left.at_least' : 'left.time', { n: number(mins), time: fmtMins(mins) });
}
/** «25 min left, 1 failed», «Paused», «3 queued», «5 to optimize». */
function navNote({ counts, opt }, left) {
  const parts = [];
  if (S.paused && left.unknown) parts.push(t('word.paused'));
  else if (left.last) parts.push(allLeft(left));
  else if (left.pending) parts.push(t('left.queued', { n: left.pending }));
  else if (counts.paused) parts.push(t('count.paused', { n: counts.paused }));
  if (counts.error) parts.push(t('count.error', { n: counts.error }));
  if (!parts.length && opt.offers && can('optimize')) parts.push(t('count.offers', { n: opt.offers }));
  return commas(...parts);
}

$('#btn-pause').addEventListener('click', async () => {
  try {
    await post(S.paused ? '/api/queue/resume' : '/api/queue/pause');
  } catch (e) {
    toastError(e);
  }
  emit('poll');
  fetchQueue();
});

// ---------- Routes ----------

const VIEWS = ['movies', 'series', 'downloads', 'settings'];
const searches = [$('#search'), $('#search-dl')];     // the catalogue's and the one in Downloads
const searchBox = () => searches[isCatalogue() ? 0 : 1];

window.addEventListener('hashchange', () => { if (S.screen === 'app') route(); });

function route() {
  const wanted = location.hash.replace(/^#\/?/, '') || 'movies';
  const view = VIEWS.includes(wanted) ? wanted : 'movies';
  if (view !== wanted) history.replaceState(null, '', '#/movies');
  const changed = S.view !== view;
  S.view = view;
  closeMenu();
  for (const a of $$('.nav a')) {
    if (a.dataset.view === view) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  $('#view-catalog').hidden = !isCatalogue();
  $('#view-downloads').hidden = view !== 'downloads';
  $('#view-settings').hidden = view !== 'settings';
  measureBar();
  document.title = `${t(`nav.${view}`)}, ${APP}`;
  renderTop();
  if (isCatalogue()) {
    const text = t(`search.${view}`);
    searchBox().placeholder = text;
    searchBox().setAttribute('aria-label', text);
  }
  if (changed) {
    for (const el of searches) el.value = '';
    S.query = '';
  }
  if (isCatalogue()) enterCatalogue(view);
  else if (view === 'downloads') enterDownloads();
  else enterSettings();
  // On opening the app, or if the button that was pressed went away with the view before.
  const at = document.activeElement;
  if (!$('dialog[open]') && (at === document.body || !at.getClientRects().length)) refocus(viewEl());
}

/** What the scroll bar takes up (0 if it floats): with it, the right side of the content lines up with the header. */
function measureBar() {
  const v = viewEl();
  if (v) document.documentElement.style.setProperty('--bar', `${v.offsetWidth - v.clientWidth}px`);
}
window.addEventListener('resize', () => {
  measureBar();
  for (const id of ['#cat-title', '#setup-title']) fitTitle($(id));
});

on('language', () => {
  if (S.screen !== 'app') return;
  showNeeds();
  route();
});
on('catalogue', resetCatalogue);

$('#skip').addEventListener('click', () => viewEl().focus());
$('#btn-refresh').addEventListener('click', async () => {
  const refresh = $('#btn-refresh');
  if (refresh.getAttribute('aria-busy') || !isCatalogue()) return;
  refresh.setAttribute('aria-busy', 'true');
  setText(refresh, t('cat.refreshing'));
  await loadCatalogue(S.view, true);
  refresh.removeAttribute('aria-busy');
  setText(refresh, t('cat.refresh'));
});

let searchTimer = 0;
for (const el of searches) {
  el.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      S.query = searchBox().value.trim();
      if (S.view === 'downloads') renderDownloads();
      else if (isCatalogue() && CAT[S.view].loaded) applyFilter(S.view);
    }, 150);
  });
}
document.addEventListener('keydown', (ev) => {
  if (ev.key !== '/' || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const at = ev.target;
  if (at && (['INPUT', 'SELECT', 'TEXTAREA'].includes(at.tagName) || at.isContentEditable)) return;
  if (S.screen !== 'app' || S.view === 'settings' || $('dialog[open]')) return;
  ev.preventDefault();
  searchBox().focus();
});

boot();
