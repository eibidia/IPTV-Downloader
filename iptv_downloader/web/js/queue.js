/* The queue as the page sees it: how long is left, what is told about each title and what can be done with it. */
import { S, can, deviceOf, emit, get, on, post } from './core.js';
import { commas, fmtBytes, fmtClock, fmtDate, fmtMins, fmtPair, fmtSpan, fmtSpeed, keep, pct, rich, say, t } from './i18n.js';
import { toast, toastError } from './ui.js';

// ---------- Bringing the list ----------

/** State for the covers. */
function shortState(it) {
  switch (it.state) {
    case 'queued': case 'waiting_line': case 'paused': return 'queued';
    case 'downloading': case 'converting': return 'active';
    case 'error': return 'error';
    case 'done': return it.file_exists ? 'done' : null;
    default: return null;
  }
}
/** What is known of a title: the last we heard from the queue or, failing that, what the catalogue said. */
export const stateOf = (key, base) => (S.known.has(key) ? S.known.get(key) : base || null);

let running = null;
let again = false;
/** One request at a time. The promise is fulfilled once the list is up to date. */
export function fetchQueue() {
  if (S.screen !== 'app') return Promise.resolve();
  if (running) {
    again = true;
    return running;
  }
  running = (async () => {
    try {
      do {
        again = false;
        let data = null;
        try { data = await get('/api/downloads'); } catch (_) { /* the status poll tells when the connection is lost */ }
        if (data && S.screen === 'app') take(data);
      } while (again && S.screen === 'app');
    } finally {
      running = null;
    }
  })();
  return running;
}

function take(data) {
  S.paused = !!data.paused_all;
  S.defaults = data.opt_defaults;
  const next = new Map();
  const touched = [];
  for (const it of data.items) {
    next.set(it.key, it);
    S.known.set(it.key, shortState(it));
    touched.push(it.key);
  }
  for (const key of S.items.keys()) {
    if (next.has(key)) continue;
    S.known.set(key, null);
    shown.delete(key);
    touched.push(key);
  }
  S.items = next;
  S.bySeries = new Map();
  for (const it of next.values()) {
    if (it.series_id == null || !it.mine) continue;
    if (!S.bySeries.has(it.series_id)) S.bySeries.set(it.series_id, []);
    S.bySeries.get(it.series_id).push(it);
  }
  S.at = Date.now();
  S.loaded = true;
  emit('queue', touched);
}

on('reset', () => {
  S.items = new Map();
  S.bySeries = new Map();
  S.known = new Map();
  S.loaded = false;
  shown.clear();
});

// ---------- How long is left ----------

// What is shown does not dance: if the estimate goes up and down around a minute, it stays where it was.
const shown = new Map(); // key → { mins, clock }
function shownOf(key) {
  if (!shown.has(key)) shown.set(key, {});
  return shown.get(key);
}
/** Minutes to show: always rounded up and, from an hour on, in steps of 5. */
export function minsLeft(key, secs) {
  const raw = secs / 60;
  const step = raw > 60 ? 5 : 1;
  const s = shownOf(key);
  let n = Math.max(1, Math.ceil(raw / step) * step);
  if (s.mins && n > s.mins && raw - s.mins < step * 0.3) n = s.mins;
  s.mins = n;
  return n;
}
/** What time it ends, with the same care. */
export function clockIn(key, secs) {
  const raw = S.at / 1000 + secs;
  const step = secs > 3600 ? 300 : 60;
  const s = shownOf(key);
  if (!s.clock || raw <= s.clock - step * 1.3 || raw >= s.clock + step * 0.3) s.clock = Math.ceil(raw / step) * step;
  return fmtClock(s.clock);
}
/** What is left until everything is ready: the title that ends last, how many remain and how many nobody can tell. */
export function leftAll() {
  let last = null;
  let pending = 0;
  let unknown = 0;
  for (const it of S.items.values()) {
    if (it.ahead == null) continue;
    pending++;
    if (it.ready_s == null) unknown++;
    else if (!last || it.ready_s > last.ready_s) last = it;
  }
  return { last, pending, unknown };
}

// ---------- Fitting to a device ----------

export const LEVELS = ['best', 'balanced', 'small'];
export const sizeOf = (it) => it.file_size || it.bytes_total || it.bytes_done || 0;
/** What weighs the file that would be fitted: the original, when it was kept. */
export const sourceSize = (it) => (it.opt && it.opt.src_size) || sizeOf(it);
const jobOf = (it) => (it.opt && it.opt.state) || null;
export const isFitting = (it) => ['queued', 'running'].includes(jobOf(it));

/** What was measured for a device: { offer, why, estimates }, or null. */
export const measureOf = (it, device) => (device && it.opt && it.opt.measures[device.signature]) || null;
/** Bytes it would take at that level, or 0 if it has not been measured. */
export function estimate(it, device, level, audio) {
  const m = measureOf(it, device);
  const row = m && m.estimates && m.estimates[level];
  return row ? row[audio] || row.all || 0 : 0;
}
export const hasSizes = (it, device) => estimate(it, device, 'balanced', 'all') > 0;
/** Seconds of work, or 0. */
export function workFor(it, device, level) {
  const m = measureOf(it, device);
  return (m && m.estimates && m.estimates[level].secs) || 0;
}
/** That quality would take up less. Without measuring nobody knows, so it is tried. The limit is the server's. */
export const saves = (it, device, level, audio) => !hasSizes(it, device) || estimate(it, device, level, audio) < 0.97 * sourceSize(it);
/** The quality of the last time or, if it saves nothing on this title, the recommended one. */
export const usualLevel = (it, device) => (saves(it, device, S.defaults.level, S.defaults.audio) ? S.defaults.level : 'balanced');
export const usualEstimate = (it, device) => estimate(it, device, usualLevel(it, device), S.defaults.audio);

/** It can be asked for, whatever the device. */
export function optimizable(it) {
  if (!it || it.state !== 'done' || !it.file_exists || !can('optimize')) return false;
  return [null, 'error', 'kept'].includes(jobOf(it)) || !!(it.opt && it.opt.again);
}
/** …and for this one there is no reason against it. */
function fits(it, device) {
  const m = measureOf(it, device);
  return optimizable(it) && !(m && m.offer === 'unsupported') && LEVELS.some((level) => saves(it, device, level, 'one'));
}
/** For the usual device: offer, minor, unsupported, error, measuring, pending, or null when there is nothing to say. */
export function offerOf(it) {
  const device = deviceOf();
  if (!device || !optimizable(it)) return null;
  const job = jobOf(it);
  if (job) return job === 'error' ? 'error' : null;
  const m = measureOf(it, device);
  if (m) return m.offer === 'offer' && !fits(it, device) ? 'minor' : m.offer;
  return it.opt && it.opt.measuring === device.signature ? 'measuring' : 'pending';
}
/** Waiting for an answer to «shall I fit it?». */
export const isOffered = (it) => ['offer', 'error', 'measuring', 'pending'].includes(offerOf(it));

// ---------- What is told about a title ----------

/** What a download that has not finished takes up. */
function sizeText(it) {
  if (it.bytes_total) {
    return it.bytes_done > 0 ? t('size.so_far', { pair: fmtPair(it.bytes_done, it.bytes_total) })
      : t('size.takes', { size: fmtBytes(it.bytes_total) });
  }
  if (!it.size_est) return t('size.unknown');
  return keep(t(it.size_rough ? 'size.rough' : 'size.about', { size: fmtBytes(it.size_est) }));
}
/** When its turn comes. */
function turnText(it) {
  if (it.starts_s == null) return it.ahead > 0 ? t('turn.behind', { n: it.ahead }) : t('turn.next');
  return it.starts_s < 45 ? t('turn.soon') : t('turn.in', { time: fmtMins(minsLeft(`${it.key} turn`, it.starts_s)) });
}
const sentences = (...parts) => parts.filter(Boolean).map((s) => s.replace(/\.$/, '')).join('. ');

/** What is told about a title, always in the same place.
    Under way or waiting: { big, mins or word, part, text, end }; part is what is done, null when it is not known.
    Already downloaded: { sum, takes, note }. bad: something went wrong. */
export function describe(it) {
  const info = { big: false, mins: 0, word: '', part: it.progress || 0, text: '', end: '' };
  const timed = (word) => {
    if (it.ready_s == null) {
      info.word = word;
      return;
    }
    info.mins = minsLeft(it.key, it.ready_s);
    info.end = t('now.ends', { clock: clockIn(it.key, it.ready_s) });
  };
  switch (it.state) {
    case 'queued':
      if (!it.mine) return { ...info, word: t('word.queued'), text: t('now.other_account') };
      timed(t('word.queued'));
      info.text = it.message ? say(it.message) : sentences(S.paused ? t('now.until_resume') : turnText(it), sizeText(it));
      return info;
    case 'waiting_line':
      info.word = t('word.waiting');
      info.text = it.message ? say(it.message) : t('now.until_free');
      return info;
    case 'downloading': {
      const speed = fmtSpeed(it.speed_bps);
      info.big = true;
      info.part = it.progress;
      if (it.bytes_total || !it.bytes_done) {
        timed(t('word.calculating'));
        info.text = commas(speed ? t('now.downloading_at', { speed }) : t('now.downloading'),
          it.bytes_total && fmtPair(it.bytes_done || 0, it.bytes_total));
      } else {
        info.word = t('now.downloading');
        info.text = sentences(commas(speed, t('size.so_far', { pair: fmtBytes(it.bytes_done) })), t('size.untold'));
      }
      if (it.message) {          // trying again: the time left is from before the cut and no longer counts
        info.text = say(it.message);
        info.end = '';
      }
      return info;
    }
    case 'converting':
      info.big = true;
      timed(t('word.calculating'));
      info.text = say(it.message) || t('now.to_mp4');
      return info;
    case 'paused':
      info.word = t('word.paused');
      info.text = sizeText(it);
      return info;
    case 'error':
      return { big: false, word: t('word.error'), text: say(it.error) || t('now.failed'), bad: true };
    case 'done': break;
    default: return { big: false, word: it.state || '', text: '' };
  }

  if (!it.file_exists) return { sum: [it.finished_at ? t('done.on', { date: fmtDate(it.finished_at) }) : t('done.long_ago')] };
  const opt = it.opt || {};
  const size = sizeOf(it);
  const now = size ? t('size.takes', { size: fmtBytes(size) }) : t('done.in_folder');
  const goal = estimate(it, opt.device, opt.level, opt.audio);
  const goalText = goal ? keep(t('size.from_to', { before: fmtBytes(sourceSize(it)), after: fmtBytes(goal) })) : now;
  switch (opt.state) {
    case 'running':
      info.big = true;
      info.part = opt.progress || 0;
      timed(opt.message ? t('word.preparing') : t('word.calculating'));
      info.text = opt.message ? say(opt.message) : sentences(t('now.fitting', { device: opt.device.name }), goalText);
      return info;
    case 'queued':
      info.part = 0;
      timed(t('word.queued'));
      info.text = sentences(turnText(it), goalText);
      return info;
    case 'error':
      return { sum: [say(opt.error) || t('done.not_fitted')], note: t('done.untouched'), bad: true };
    case 'done': {
      const before = fmtBytes(opt.size_before);
      const after = fmtBytes(size || opt.size_after);
      if (opt.note) return { sum: [t('size.takes', { size: after })], note: say(opt.note) };
      if (opt.original === 'keep') {
        return { sum: [t('size.takes', { size: after })], note: opt.again ? t('done.kept_too', { size: before }) : '' };
      }
      return { sum: rich('done.went', { before, after }) };
    }
    case 'kept':
      return { sum: [now], note: say(opt.note) };
    default: break;
  }
  const device = deviceOf();
  const offer = offerOf(it);
  const m = measureOf(it, device);
  switch (offer) {
    case 'offer': {
      const est = usualEstimate(it, device);
      if (!est) return { sum: [now], note: t('done.not_measured') };
      return { sum: rich('done.offer', { before: fmtBytes(sourceSize(it)), after: fmtBytes(est) }),
        takes: fmtSpan(workFor(it, device, usualLevel(it, device))) };
    }
    case 'minor': return { sum: [now], note: t('done.minor') };
    case 'unsupported': return { sum: [now], note: say(m.why) };
    case 'measuring': return { sum: [now], note: t('done.measuring') };
    case 'pending': return { sum: [now], note: opt.cloud ? t('done.in_cloud') : pendingNote() };
    default: return { sum: [now] };
  }
}
/** Fitting goes before measuring: while something is being fitted, the measure waits. */
function pendingNote() {
  const busy = [...S.items.values()].some(isFitting);
  return t(busy ? 'done.pending_busy' : 'done.pending');
}

/** The same in one line, for episodes: «6 min, 43%», «in 14 min», «Downloaded». */
export function shortStatus(it) {
  const info = describe(it);
  if (info.sum) return [t(!it.file_exists ? 'mark.missing' : jobOf(it) === 'done' ? 'mark.fitted' : 'mark.done')];
  if (info.bad) return [{ b: info.word }];
  if (info.big) return [{ b: info.mins ? fmtMins(info.mins) : info.word }, info.part != null && `, ${pct(info.part)}`];
  return info.mins ? rich('mark.in', { time: fmtMins(info.mins) }) : [info.word];
}
export const STATE_NAME = { queued: 'word.queued', active: 'now.downloading', done: 'mark.done', error: 'word.error' };

/** Cover: grey when you do not have it, in colour when you do, halfway while it comes down or is being fitted. */
export function toneOf(it) {
  if (it.state !== 'done') return 'down';
  if (!it.file_exists) return '';
  return isFitting(it) ? 'opt' : 'mine';
}

const isWorking = (it) => ['downloading', 'converting'].includes(it.state) || (it.state === 'done' && jobOf(it) === 'running');
const isPending = (it) => isWorking(it) || ['queued', 'waiting_line'].includes(it.state) || (it.state === 'done' && isFitting(it));

/** A series, told as a single title. busy: what is left, as in describe(); have: episodes you have; bad and paused:
    the ones that got stuck. What is left is what the last episode takes to be ready. Episodes finished since the
    oldest pending one was asked for count as done: that way the bar never goes backwards. */
export function describeSeries(id) {
  const eps = S.bySeries.get(id) || [];
  const count = (test) => eps.filter(test).length;
  const out = {
    busy: null, have: count((d) => d.state === 'done' && d.file_exists),
    bad: count((d) => d.state === 'error'), paused: count((d) => d.state === 'paused'),
  };
  const wait = eps.filter(isPending);
  if (!wait.length) return out;
  const asked = (d) => (d.state === 'done' ? d.opt.queued_at : d.added_at) || Infinity;
  const ended = (d) => Math.max(d.finished_at || 0, (jobOf(d) === 'done' && d.opt.finished_at) || 0);
  const since = Math.min(...wait.map(asked));
  const ready = count((d) => d.state === 'done' && d.file_exists && !isPending(d) && ended(d) >= since);
  const done = wait.reduce((sum, d) => sum + ((d.state === 'done' ? d.opt.progress : d.progress) || 0), ready);
  const now = wait.find(isWorking);
  const what = now ? (now.state === 'done' ? 'series.fitting' : 'series.downloading') : 'series.queued';
  const info = { big: !!now, mins: 0, word: '', part: done / (ready + wait.length), end: '',
    text: commas(t(what, { n: wait.length }), ready && t('series.ready', { n: ready })) };
  out.busy = info;
  if (wait.every((d) => d.ready_s != null)) {
    const secs = Math.max(...wait.map((d) => d.ready_s));
    info.mins = minsLeft(`series-${id}`, secs);
    info.end = t('now.ends', { clock: clockIn(`series-${id}`, secs) });
  } else {
    info.word = t(now ? 'word.calculating' : wait.some((d) => d.state === 'waiting_line') ? 'word.waiting' : 'word.queued');
  }
  return out;
}
export const seriesTone = (s) => (s.have ? 'mine' : s.busy ? 'down' : '');

// ---------- What can be done with each one ----------

/** main: buttons in sight. more: the rest, in the menu. lone: its offer is the only one on the screen. */
export function actionsFor(it, lone) {
  const act = (id, label, cls, short) => ({ id, label: t(label), cls, short: short && t(short) });
  switch (it.state) {
    case 'queued': case 'waiting_line': case 'downloading':
      return { main: [act('pause', 'act.pause'), act('cancel', 'act.cancel')], more: [] };
    case 'converting':
      return { main: [act('cancel', 'act.cancel')], more: [] };
    case 'paused':
      return { main: [act('resume', 'act.resume'), act('cancel', 'act.cancel')], more: [] };
    case 'error':
      return { main: [act('retry', 'act.retry'), act('cancel', 'act.drop')], more: [] };
    case 'done': break;
    default: return { main: [], more: [] };
  }
  const remove = act('remove', 'act.remove');
  if (!it.file_exists) {
    return { main: [...(it.mine ? [act('again', 'act.again', '', 'act.download')] : []), act('remove', 'act.drop')], more: [] };
  }
  const share = [act('reveal', `act.reveal_${S.session.system}`)];
  if (can('airdrop')) share.unshift(act('airdrop', 'act.airdrop', '', 'act.airdrop_short'));
  if (isFitting(it)) {
    return { main: [act('opt-cancel', jobOf(it) === 'running' ? 'act.stop' : 'act.cancel')], more: share };
  }
  const offer = offerOf(it);
  if (isOffered(it)) {
    return {
      main: [act('optimize', offer === 'error' ? 'act.retry' : 'act.optimize', lone && offer === 'offer' ? 'solid' : '')],
      more: [...share, act('opt-keep', 'act.leave'), remove],
    };
  }
  const other = !optimizable(it) ? [] : [act('optimize', !deviceOf() ? 'act.optimize_for'
    : offer === 'minor' || jobOf(it) === 'kept' ? 'act.optimize_anyway' : 'act.optimize_other')];
  return { main: [share[0]], more: [...share.slice(1), ...other, remove] };
}

const busyKeys = new Set();
export async function runAction(key, id) {
  const it = S.items.get(key);
  if (!it || busyKeys.has(key)) return;
  if (id === 'optimize') {
    emit('optimize', [key]);
    return;
  }
  busyKeys.add(key);
  try {
    if (id === 'again') {
      await enqueue([{ kind: it.kind, id: it.id, series_id: it.series_id }], it.kind);
    } else {
      try { await post(`/api/downloads/${key}/${id}`); } catch (e) { toastError(e); }
      emit('poll');
      await fetchQueue();
    }
  } finally {
    busyKeys.delete(key);
  }
}

/** kind: movie or episode. path: another way of asking, such as a whole season. */
export async function enqueue(items, kind, path = '/api/queue', body = { items }) {
  try {
    toast(queuedText(await post(path, body), kind));
  } catch (e) {
    toastError(e);
  }
  emit('poll');
  await fetchQueue();
}
function queuedText(r, kind) {
  if (!r.added) return t(r.keys && !r.keys.length ? 'added.gone' : `added.${kind}_there`);
  return sentences(t(`added.${kind}`, { n: r.added }), r.skipped && t('added.skipped', { n: r.skipped }),
    S.paused && t('added.paused', { n: r.added }));
}
