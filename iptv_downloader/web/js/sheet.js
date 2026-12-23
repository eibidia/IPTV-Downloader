/* The «Optimize» sheet: for which device, with what quality, in which languages, and what happens to the original. */
import { $, S, button, can, deviceOf, emit, h, on, post, setText, total } from './core.js';
import { aboutOf, codecName, commas, enumerate, fmtBytes, fmtClock, fmtSize, fmtSpan, languageName, say, t, titleOf, trackName } from './i18n.js';
import { askDevice } from './devices.js';
import { LEVELS, estimate, fetchQueue, hasSizes, isFitting, measureOf, optimizable, saves, sizeOf, sourceSize, workFor } from './queue.js';
import { dropOffers, openDialog, radios, select, showError, toast, toastError } from './ui.js';

const dialog = $('#sheet');
let open = null;        // { keys, device, level, audio, original, items, sized, ui, sig, busy, asked }

export const sheetOpen = () => dialog.open;
dialog.addEventListener('close', () => {
  if (dialog.open) return;
  open = null;
  $('#sheet-in').replaceChildren();
});
on('optimize', openSheet);
on('queue', refresh);

async function openSheet(keys) {
  if (!keys.every((key) => S.items.has(key))) await fetchQueue();
  const ok = keys.filter((key) => optimizable(S.items.get(key)));
  if (!ok.length) {
    toast(t('sheet.gone', { n: keys.length }));
    return;
  }
  const device = deviceOf();
  if (!device) {                    // whoever skipped that step chooses a screen now
    askDevice({ use: true, done: () => openSheet(ok) });
    return;
  }
  open = { ...S.defaults, keys: ok, device, asked: new Set() };
  if (!can('trash')) open.original = 'keep';
  render();
  dropOffers();                     // the notices that offered this very thing are no longer needed
  openDialog(dialog);
  markMore();
}

/** If there are options below the foot, a line separates it: without it, it would look as if there were no more. */
function markMore() {
  dialog.toggleAttribute('data-more', dialog.scrollHeight - dialog.clientHeight - dialog.scrollTop > 1);
}
dialog.addEventListener('scroll', markMore, { passive: true });
window.addEventListener('resize', markMore);

/** If the sizes arrive or something changes while it is open, it is painted again without losing what was chosen. */
function refresh() {
  if (!open || !dialog.open || open.busy) return;
  if (!open.keys.some((key) => optimizable(S.items.get(key)))) dialog.close();
  else if (signature() !== open.sig) repaint();
  else paint();                     // the times at the foot move forward
}
function repaint() {
  const at = document.activeElement;
  const id = at && dialog.contains(at) ? at.id : '';
  render();
  const same = id && document.getElementById(id);
  if (same) same.focus();
}
const signature = () => JSON.stringify([S.settings.devices, open.keys.map((key) => {
  const it = S.items.get(key);
  return optimizable(it) ? [key, sourceSize(it), it.opt && [it.opt.cloud, it.opt.measuring, it.opt.info], measureOf(it, open.device)] : null;
})]);

/** Asks for the sizes on a screen that is not the usual one. One title at a time: the next goes when it ends. */
function askSizes() {
  const { items, device, asked } = open;
  const tag = (it) => `${it.key} ${device.signature}`;
  const lacks = (it) => !measureOf(it, device) && !(it.opt && it.opt.cloud);
  if (items.some((it) => lacks(it) && asked.has(tag(it)))) return;
  const next = items.find(lacks);
  if (!next) return;
  asked.add(tag(next));
  post('/api/measure', { key: next.key, device: device.id }).catch(() => { /* it can be optimized without sizes */ });
}

// ---------- What there is to choose ----------

/** What to say about the languages, or null if there is nothing to choose. */
function audioChoice(items) {
  const lists = items.map((it) => (it.opt && it.opt.info && it.opt.info.audios) || null);
  const mixed = (l) => l.some((a) => a.wanted) && l.some((a) => !a.wanted);
  if (lists.every((l) => l && !mixed(l))) return null;
  if (lists.length === 1 && lists[0]) {
    const names = lists[0].map(trackName);      // the preferred one comes first
    return { all: t('sheet.audio_all_names', { names: enumerate(names) }), one: t('sheet.audio_one_name', { name: names[0] }) };
  }
  return { all: t('sheet.audio_all_hint'), one: t('sheet.audio_one_hint', { language: languageName(S.settings.audio_lang) }) };
}

function aboutText(items) {
  if (items.length > 1) {
    const names = items.slice(0, 3).map(titleOf);
    if (items.length > 3) names.push(t('sheet.and_more', { n: items.length - 3 }));
    return enumerate(names);
  }
  const info = items[0].opt && items[0].opt.info;
  return commas(aboutOf(items[0]), info && `${fmtSize(info.video.width, info.video.height)} ${codecName(info.video.codec)}${info.video.hdr ? ' HDR' : ''}`,
    info && fmtSpan(info.minutes * 60));
}

/** Why there are no sizes, when there are none. */
function fineText(items, sized, device) {
  const missing = items.filter((it) => !hasSizes(it, device));
  if (!missing.length) return '';
  if (items.length > 1) {
    return t(missing.every((it) => it.opt && it.opt.cloud) ? 'sheet.some_in_cloud' : 'sheet.some_unmeasured', { n: missing.length });
  }
  const [it] = missing;
  if (it.opt && it.opt.cloud) return t('sheet.in_cloud');
  if (measureOf(it, device)) return t('sheet.unmeasured');
  if (it.opt && it.opt.measuring === device.signature) return t('sheet.measuring');
  return t([...S.items.values()].some(isFitting) ? 'sheet.measure_later' : 'sheet.measure_soon');
}

function render() {
  open.sig = signature();
  open.device = deviceOf(open.device.id) || deviceOf();
  const { device } = open;
  const items = open.items = open.keys.map((key) => S.items.get(key)).filter(optimizable);
  const sized = open.sized = items.filter((it) => hasSizes(it, device));
  const one = items.length === 1 ? items[0] : null;
  const many = one ? 1 : 2;
  askSizes();

  const levels = new Map();
  const levelRows = LEVELS.map((id) => {
    const row = { size: h('span', { class: 'size' }), hint: h('span', { class: 'hint' }), about: t(`level.${id}_hint`) };
    row.input = h('input', { type: 'radio', name: 'level', id: `level-${id}`, value: id, checked: open.level === id,
      onchange: () => { open.level = id; paint(); } });
    levels.set(id, row);
    return h('label', { class: 'lvl axis' }, h('span', { class: 'name' }, t(`level.${id}`), row.input),
      h('span', { class: 'out' }, sized.length > 0 && row.size, row.hint));
  });

  const block = (id, title, ...kids) => h('div', { class: 'pick axis', role: 'radiogroup', 'aria-labelledby': `pick-${id}` },
    h('p', { id: `pick-${id}`, text: title }), h('div', null, ...kids));
  const pick = (name) => (value) => { open[name] = value; paint(); };
  const audio = audioChoice(items);
  open.asksAudio = !!audio;
  const devices = select({ id: 'sheet-device', onchange: (ev) => changeDevice(ev.target.value) },
    [...S.settings.devices.map((d) => [d.id, d.name]), ['', t('sheet.other_device')]], device.id);

  const ui = open.ui = {
    levels,
    from: h('p', { class: 'xl from' }), to: h('p', { class: 'xl to' }),
    lasts: h('p', { class: 'xl from', text: t('sheet.in') }), mins: h('p', { class: 'xl to' }),
    when: h('p', { class: 'hint' }), error: h('p', { class: 'err', role: 'alert', hidden: true }),
    go: h('button', { class: 'btn solid', type: 'submit', id: 'sheet-go' }),
  };
  const refused = one && measureOf(one, device) && measureOf(one, device).offer === 'unsupported';
  const fine = refused ? '' : fineText(items, sized, device);
  const about = aboutText(items);
  $('#sheet-in').replaceChildren(h('form', { class: 'sheet-in axis', onsubmit: submit },
    h('header', null, h('h2', { id: 'sheet-title', text: one ? t('sheet.title', { title: titleOf(one) }) : t('sheet.title_many', { n: items.length }) }),
      about && h('p', { class: 'facts-line', text: about })),
    h('div', { class: 'pick axis' }, h('p', null, h('label', { for: 'sheet-device', text: t('sheet.for') })), h('div', null, devices.el)),
    h('div', { class: 'sheet-figs axis' }, ui.from, ui.to, ui.lasts, ' ', ui.mins),
    h('div', { class: `levels${sized.length ? '' : ' no-sizes'}`, role: 'radiogroup', 'aria-label': t('sheet.quality') }, ...levelRows),
    fine && h('p', { class: 'hint fine', role: 'status', text: fine }),
    audio && block('audio', t('sheet.audio'), ...radios('audio', [['all', t('sheet.audio_all'), audio.all],
      ['one', t('sheet.audio_one', { language: languageName(S.settings.audio_lang) }), audio.one]], open.audio, pick('audio'))),
    can('trash') ? block('original', t('sheet.original', { n: many }), ...radios('original', [
      ['trash', t(`sheet.trash_${S.session.system}`), t('sheet.trash_hint')],
      ['keep', t('sheet.keep', { n: many }), t('sheet.keep_hint')]], open.original, pick('original')))
      : h('p', { class: 'hint fine', text: t('sheet.no_trash') }),
    ui.error,
    h('div', { class: 'sheet-foot axis' }, h('div', null, ui.when, button(t('act.cancel'), () => dialog.close(), { id: 'sheet-cancel' }), ui.go))));
  if (refused) showError(ui.error, say(measureOf(one, device).why));
  ui.go.disabled = !!refused;
  paint();
}

function changeDevice(id) {
  if (id) {
    open.device = deviceOf(id);
    repaint();
    return;
  }
  const { keys } = open;
  $('#sheet-device').value = open.device.id;
  askDevice({ done: (device) => {
    if (!open || open.keys !== keys) return;
    open.device = device;
    repaint();
  } });
}

// ---------- Figures ----------

/** The ones that would take up less with that quality: the rest are left alone. */
const goingWith = (level) => open.items.filter((it) => saves(it, open.device, level, open.audio));

/** «Starts at 22:02, when the other two end. Ends at 22:09.» secs: 0 when nobody knows how long it takes. */
function whenText(secs) {
  const ahead = [...S.items.values()].filter(isFitting);
  const now = S.at / 1000;
  if (!ahead.length) return secs ? t('when.now', { clock: fmtClock(now + secs) }) : t('when.now_untimed');
  const n = ahead.length;
  if (ahead.some((it) => it.ready_s == null)) return t('when.after', { n });
  const free = now + Math.max(...ahead.map((it) => it.ready_s));
  const start = t('when.after_at', { n, clock: fmtClock(free) });
  return secs ? `${start} ${t('when.ends', { clock: fmtClock(free + secs) })}` : start;
}

/** Sizes, time and what can be chosen, according to what has been chosen. */
function paint() {
  const { sized, items, ui, audio, device } = open;
  const one = items.length === 1;
  const after = (id) => total(sized, (it) => (one || saves(it, device, id, audio) ? estimate(it, device, id, audio) : sizeOf(it)));
  for (const [id, row] of ui.levels) {
    const n = goingWith(id).length;
    row.input.disabled = !n;
    setText(row.size, fmtBytes(after(id)));
    const left = items.length - n;
    setText(row.hint, !left ? row.about : n ? `${row.about} ${t('sheet.some_same', { n: left, all: items.length })}` : t('sheet.no_saving', { n: items.length }));
  }
  // What was chosen the last time may be no use for this title.
  if (ui.levels.get(open.level).input.disabled) {
    open.level = ['balanced', 'small', 'best'].find((id) => !ui.levels.get(id).input.disabled) || open.level;
  }
  for (const [id, row] of ui.levels) {
    row.input.checked = id === open.level;
    row.input.toggleAttribute('autofocus', id === open.level);
  }
  const going = goingWith(open.level);
  const known = going.filter((it) => hasSizes(it, device));
  const secs = total(known, (it) => workFor(it, device, open.level));
  setText(ui.from, sized.length ? t('offer.from', { size: fmtBytes(total(sized, sourceSize)) }) : t('offer.takes', { n: items.length }));
  setText(ui.to, sized.length ? t('offer.to', { size: fmtBytes(after(open.level)) }) : fmtBytes(total(items, sourceSize)));
  ui.lasts.hidden = ui.mins.hidden = !secs;
  setText(ui.mins, known.length < going.length ? t('sheet.more_than', { time: fmtSpan(secs) }) : fmtSpan(secs));
  setText(ui.when, whenText(known.length < going.length ? 0 : secs));
  setText(ui.go, one ? t('act.optimize') : t('sheet.go', { n: going.length }));
  markMore();
}

async function submit(ev) {
  ev.preventDefault();
  const ctx = open;
  if (!ctx || ctx.busy) return;
  ctx.busy = true;
  ctx.ui.go.textContent = t('sheet.adding');
  const body = { keys: goingWith(ctx.level).map((it) => it.key), device: ctx.device.id, level: ctx.level, original: ctx.original };
  if (ctx.asksAudio) body.audio = ctx.audio;
  try {
    const r = await post('/api/optimize', body);
    dialog.close();
    const left = r.skipped ? ` ${t('sheet.skipped', { n: r.skipped })}` : '';
    toast(t('sheet.queued', { n: r.queued }) + left);
  } catch (e) {
    if (open !== ctx) toastError(e);
    else {
      ctx.busy = false;
      render();
      showError(ctx.ui.error, e.message);
      ctx.ui.go.focus();
    }
  }
  emit('poll');
  fetchQueue();
}
