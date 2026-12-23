/* Words and numbers in the person's language. The server never sends sentences: it sends {id, args} and they are
   written here, from locales/<language>.json. To add a language, translate that file and add it to LANGS. */

export const LANGS = { en: 'English', es: 'Español' };
const NBSP = '\u00a0';

let words = {};
let english = {};
let locale = 'en';
let plurals = new Intl.PluralRules('en');
let numbers = {};

/** The browser's language, if the app speaks it. */
export const browserLang = () => (navigator.languages || [navigator.language])
  .map((tag) => tag.slice(0, 2).toLowerCase()).find((lang) => lang in LANGS) || 'en';

async function load(lang) {
  const res = await fetch(`/locales/${lang}.json`, { credentials: 'same-origin' });
  return res.ok ? res.json() : {};
}

export async function useLanguage(lang) {
  const chosen = lang in LANGS ? lang : 'en';
  [words, english] = await Promise.all([load(chosen), chosen === 'en' ? {} : load('en')]);
  // «en-GB» and «en-US» write dates and times differently: the browser knows which one it is.
  locale = (navigator.languages || []).find((tag) => tag.slice(0, 2).toLowerCase() === chosen) || chosen;
  plurals = new Intl.PluralRules(locale);
  const decimals = (min, max) => new Intl.NumberFormat(locale, { minimumFractionDigits: min, maximumFractionDigits: max });
  numbers = { whole: decimals(0, 0), one: decimals(1, 1), two: decimals(2, 2),
    percent: new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 0 }) };
  document.documentElement.lang = chosen;
  for (const [attribute, name] of [['data-t', ''], ['data-t-label', 'aria-label'], ['data-t-hint', 'placeholder']]) {
    for (const node of document.querySelectorAll(`[${attribute}]`)) {
      const text = t(node.getAttribute(attribute));
      if (name) node.setAttribute(name, text);
      else node.textContent = text;
    }
  }
  for (const button of document.querySelectorAll('.langs button')) {
    if (button.lang === chosen) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
}

// ---------- Sentences ----------

function template(id, args) {
  const found = words[id] ?? english[id] ?? id;
  return typeof found === 'string' ? found : found[plurals.select(Number(args.n))] ?? found.other;
}
const put = (text, args) => text.replace(/\{(\w+)\}/g, (_, name) => {
  const value = args[name];
  return typeof value === 'number' ? fmtInt(value) : value ?? '';
});

/** The sentence with that id. With several forms, args.n decides which one. */
export const t = (id, args = {}) => put(template(id, args), args);

/** The same, in pieces for fill(): <b>…</b> stands out and <sr>…</sr> is only for screen readers. */
export function rich(id, args = {}) {
  return template(id, args).split(/(<b>.*?<\/b>|<sr>.*?<\/sr>)/).filter(Boolean).map((piece) => {
    const m = /^<(b|sr)>(.*)<\/\1>$/.exec(piece);
    return m ? { [m[1]]: put(m[2], args) } : put(piece, args);
  });
}

/** A message from the server. Its sizes come in bytes, its times in seconds and its titles in pieces. */
export function say(message) {
  if (!message) return '';
  const args = { ...message.args };
  for (const name of ['before', 'after', 'need', 'free']) if (name in args) args[name] = fmtBytes(args[name]);
  if ('at' in args) args.at = fmtClock(args.at);
  if ('item' in args) args.item = fullTitle(args.item);
  if ('codec' in args) args.codec = CODEC_NAME[args.codec] || args.codec;
  if ('status' in args) args.status = String(args.status);
  return t(message.id, args);
}

// ---------- Titles ----------

export const titleOf = (it) => it.title || (it.kind === 'episode' ? t('title.episode', { n: it.episode ?? 0 }) : t('title.untitled'));
/** «Film, 1927» or «Les Vampires, S1 E3». */
export function aboutOf(it) {
  if (it.kind === 'movie') return commas(t('title.movie'), it.year && String(it.year));
  return commas(it.series, t('title.short', { season: String(it.season ?? 0), episode: String(it.episode ?? 0) }));
}
const fullTitle = (it) => (it.kind === 'movie' ? titleOf(it) : commas(it.series, it.title || titleOf(it)));

export const CODEC_NAME = { hevc: 'H.265', h264: 'H.264' };
/** Codec names as people know them: ffmpeg's are lower-case. */
export const codecName = (codec) => CODEC_NAME[codec] || String(codec || '').toUpperCase();

/** «Spanish», «inglés»… for a language code. */
export function languageName(code) {
  if (!code) return t('audio.unknown');
  try {
    return new Intl.DisplayNames([locale], { type: 'language' }).of(code) || code;
  } catch (_) {
    return code;
  }
}
const CHANNELS = { 1: 'audio.mono', 2: 'audio.stereo' };
/** «English 5.1», «español estéreo». */
export function trackName(track) {
  const channels = CHANNELS[track.channels] ? t(CHANNELS[track.channels]) : { 6: '5.1', 8: '7.1' }[track.channels] || '';
  return [languageName(track.lang), track.atmos ? 'Atmos' : channels].filter(Boolean).join(' ');
}

// ---------- Numbers ----------

export const fmtInt = (n) => numbers.whole.format(n);
export const pct = (part) => numbers.percent.format(Math.floor(Math.min(1, Math.max(0, part)) * 100) / 100);
/** So that a quantity is not split between two lines. */
export const keep = (text) => text.replaceAll(' ', NBSP);

export function fmtBytes(n) {
  if (!(n > 0)) return '';
  if (n >= 1e11) return `${numbers.whole.format(n / 1e9)}${NBSP}GB`;
  if (n >= 1e9) return `${numbers.one.format(n / 1e9)}${NBSP}GB`;
  if (n >= 1e8) return `${numbers.whole.format(n / 1e6)}${NBSP}MB`;
  if (n >= 1e6) return `${numbers.one.format(n / 1e6)}${NBSP}MB`;
  return `${numbers.whole.format(n / 1e3)}${NBSP}KB`;
}
/** «2.23 of 5.18 GB»: what is done and the total, in the same unit. */
export function fmtPair(done, all) {
  const [nf, size, unit] = all >= 1e9 ? [numbers.two, 1e9, 'GB'] : [numbers.whole, 1e6, 'MB'];
  return keep(t('size.pair', { done: nf.format(done / size), all: nf.format(all / size), unit }));
}
export function fmtSpeed(bps) {
  if (!(bps > 0)) return '';
  return bps >= 1e6 ? `${numbers.one.format(bps / 1e6)}${NBSP}MB/s` : `${numbers.whole.format(bps / 1e3)}${NBSP}KB/s`;
}
export function fmtRating(text) {
  const n = parseFloat(String(text).replace(',', '.'));
  return Number.isFinite(n) && n > 0 ? numbers.one.format(n) : '';
}
/** «2622 × 1206» */
export const fmtSize = (long, short) => `${long}${NBSP}×${NBSP}${short}`;

// ---------- Time ----------

/** Whole minutes: «12 min», «1 h 5 min». short, for the big figures: «1 h 05». */
export function fmtMins(n, short) {
  const hours = Math.floor(n / 60);
  const mins = n % 60;
  if (!hours) return `${mins}${NBSP}min`;
  if (short && hours >= 10) return `${Math.round(n / 60)}${NBSP}h`;
  if (!mins) return `${hours}${NBSP}h`;
  return short ? `${hours}${NBSP}h${NBSP}${String(mins).padStart(2, '0')}` : `${hours}${NBSP}h ${mins}${NBSP}min`;
}
/** 1 or 2, for the languages where the verb follows: «queda 1 min», «quedan 20 min», «queda 1 h 5 min». */
export const number = (mins) => (mins === 1 || (mins >= 60 && mins < 120) ? 1 : 2);
/** How long something lasts, from seconds: «7 min». */
export const fmtSpan = (secs) => (secs > 0 ? fmtMins(Math.max(1, Math.round(secs / 60))) : '');
/** «at 10:05 PM», «tomorrow at 1:20», «on Thursday at 9:15». The hour goes in n: Spanish says «a la 1» but «a las 2». */
export function fmtClock(epoch) {
  const d = new Date(Math.ceil(epoch / 60) * 60000);
  const time = keep(new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit' }).format(d));
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
  const args = { n: d.getHours(), time };
  if (days <= 0) return t('clock.today', args);
  if (days === 1) return t('clock.tomorrow', args);
  if (days < 7) return t('clock.weekday', { ...args, day: d.toLocaleDateString(locale, { weekday: 'long' }) });
  return t('clock.date', { date: fmtDate(epoch) });
}
export const fmtDate = (epoch) => (epoch
  ? new Date(epoch * 1000).toLocaleDateString(locale, { day: 'numeric', month: 'short', year: 'numeric' }) : '');

// ---------- Lists and capitals ----------

export const commas = (...parts) => parts.filter(Boolean).join(', ');
/** «A», «A and B», «A, B and C». */
export const enumerate = (names) => new Intl.ListFormat(locale, { type: 'conjunction' }).format(names);
export const capital = (s) => (s ? s[0].toLocaleUpperCase(locale) + s.slice(1) : '');
/** To place a label in the middle of a sentence: «Queued» → «queued». Acronyms stay as they are. */
export const inline = (s) => (/^\p{Lu}\p{Ll}/u.test(s) ? s[0].toLocaleLowerCase(locale) + s.slice(1) : s);
