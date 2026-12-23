/* The Settings view. Everything is saved as soon as it is changed. */
import { $, APP, S, button, can, deviceOf, emit, h, loadSettings, on, post, saveSettings } from './core.js';
import { CODEC_NAME, LANGS, capital, commas, fmtDate, languageName, t, useLanguage } from './i18n.js';
import { askDevice, editDevice, screenText } from './devices.js';
import { askFolder } from './folders.js';
import { openFolder } from './downloads.js';
import { installCommand } from './setup.js';
import { confirmDialog, refocus, select, stateMessage, toast, toastError } from './ui.js';

const REPOSITORY = 'https://github.com/eibidia/IPTV-Downloader';
const body = $('#settings-body');

export async function enterSettings() {
  if (!S.settings) body.replaceChildren(h('div', { class: 'axis' }, h('p', { class: 'soft beside', role: 'status', text: t('set.loading') })));
  else render();
  try {
    await loadSettings();
    if (S.view === 'settings') render();
  } catch (e) {
    if (S.view !== 'settings' || S.settings) return;
    const box = h('div', { class: 'beside' });
    stateMessage(box, { title: t('set.failed'), text: e.message, action: { label: t('act.retry'), run: enterSettings } });
    body.replaceChildren(h('div', { class: 'axis' }, box));
  }
}
on('settings', () => { if (S.view === 'settings') render(); });
on('checked', () => { if (S.view === 'settings') render(); });

/** Saves something and says so. If it fails, the page goes back to what there was. */
async function change(changes, done) {
  try {
    await saveSettings(changes);
    if (done) toast(done);
  } catch (e) {
    toastError(e);
    render();
  }
}

function facts(rows) {
  return h('dl', { class: 'facts' }, ...rows.filter(([, value]) => value)
    .flatMap(([name, value]) => [h('dt', { text: name }), h('dd', null, value)]));
}
const section = (title, ...kids) => h('section', { class: 'set axis' }, h('h2', { text: title }), h('div', { class: 'set-body' }, ...kids));
const hint = (text, cls = 'hint') => h('p', { class: cls, text });
const labelled = (id, text, control) => h('div', { class: 'pair' }, h('label', { for: id, text }), control);

function render() {
  const at = document.activeElement;
  const id = at && body.contains(at) ? at.id : '';
  body.replaceChildren(folder(), devices(), languages(), catalogue(), account(), tools(), closing());
  const same = id && document.getElementById(id);
  if (same) same.focus({ preventScroll: true });
}

// ---------- Sections ----------

function folder() {
  const { settings } = S;
  const about = !settings.dest_ok ? hint(t('set.folder_missing'), 'err') : settings.in_icloud ? hint(t('set.folder_icloud')) : null;
  return section(t('set.folder'), h('p', { class: 'strong', text: settings.dest_name }), about,
    h('div', { class: 'inline' }, button(t('set.change'), () => askFolder(S.settings.dest_dir, () => {
      emit('settings');
      toast(t('set.folder_saved'));
    }), { id: 'set-folder' }), button(t('dl.open_folder'), openFolder)));
}

function devices() {
  const mine = S.settings.devices;
  const usual = S.settings.device;
  const choose = (id) => change({ device: id });
  const row = (d) => h('li', null,
    h('label', null, h('input', { type: 'radio', name: 'usual', id: `usual-${d.id}`, checked: d.id === usual, onchange: () => choose(d.id) }),
      h('span', { text: d.name }), h('span', { class: 'hint', text: commas(screenText(d), CODEC_NAME[d.codec]) })),
    h('span', { class: 'inline' },
      button(t('act.edit'), () => editDevice(d, () => toast(t('set.device_saved'))), { id: `edit-${d.id}`, 'aria-label': `${t('act.edit')}: ${d.name}` }),
      button(t('act.remove_short'), () => remove(d), { 'aria-label': `${t('act.remove_short')}: ${d.name}` })));
  async function remove(d) {
    try {
      S.settings = await post(`/api/devices/${d.id}/remove`);
      emit('settings');
      refocus($('#set-device'));
      toast(t('set.device_removed', { device: d.name }));
    } catch (e) {
      toastError(e);
    }
  }
  const none = h('li', null, h('label', null, h('input', { type: 'radio', name: 'usual', id: 'usual-none', checked: !usual, onchange: () => choose(null) }),
    h('span', { text: t('set.device_none') }), h('span', { class: 'hint', text: t('set.device_none_hint') })));
  return section(t('set.devices'), hint(t(mine.length ? 'set.devices_hint' : 'set.devices_empty')),
    mine.length > 0 && h('ul', { class: 'mine', role: 'radiogroup', 'aria-label': t('set.devices') }, ...mine.map(row), none),
    button(t('set.device_add'), () => askDevice({ use: !deviceOf(), done: (d) => toast(t('set.device_added', { device: d.name })) }), { id: 'set-device' }));
}

function languages() {
  const app = select({ id: 'set-lang', onchange: async (ev) => {
    const lang = ev.target.value;
    await useLanguage(lang);
    await change({ lang });
    emit('language');
  } }, Object.entries(LANGS), S.settings.lang);
  const names = S.settings.audio_langs.map((code) => [code, capital(languageName(code))]).sort((a, b) => a[1].localeCompare(b[1]));
  const audio = select({ id: 'set-audio', onchange: (ev) => change({ audio_lang: ev.target.value }) }, names, S.settings.audio_lang);
  return section(t('set.languages'), labelled('set-lang', t('set.lang'), app.el), labelled('set-audio', t('set.audio'), audio.el), hint(t('set.audio_hint')));
}

function catalogue() {
  const adult = h('input', { type: 'checkbox', id: 'set-adult', onchange: () => {
    change({ hide_adult: adult.checked }, t(adult.checked ? 'set.adult_off' : 'set.adult_on')).then(() => emit('catalogue'));
  } });
  adult.checked = S.settings.hide_adult;
  return section(t('set.catalogue'), h('div', { class: 'check' }, adult, h('label', { for: 'set-adult', text: t('set.adult') })));
}

// Panels answer in English; whatever is not known is shown as it comes.
const STATUS = { active: 1, expired: 1, banned: 1, disabled: 1, trial: 1 };
function account() {
  const { provider } = S.session;
  const acc = S.session.account || {};
  const status = String(acc.status || '').toLowerCase();
  const line = S.status && S.status.line;
  const most = acc.max_connections;
  return section(t('set.account'),
    facts([
      [t('set.server'), provider.server], [t('login.user'), provider.username],
      [t('set.kind'), t(provider.kind === 'm3u' ? 'login.kind_m3u' : 'set.kind_xtream')],
      [t('set.status'), STATUS[status] ? t(`status.${status}`) : acc.status],
      [t('set.expires'), provider.kind === 'm3u' ? '' : acc.exp_date ? fmtDate(acc.exp_date) : t('set.no_expiry')],
      [t('set.connections'), most && (line && line.active_cons != null ? t('set.in_use', { n: line.active_cons, most }) : t('set.at_most', { n: most }))],
    ]),
    button(t('set.sign_out'), () => emit('sign-out')), hint(t('set.sign_out_hint')));
}

function tools() {
  const state = (name, id, code) => (can(name) ? t('set.available') : h('span', { class: 'err' }, t(id), code && ' ', code && h('code', { text: code })));
  const { codecs } = S.session.checks;
  return section(t('set.tools'), facts([
    [t('set.tool_mp4'), state('ffmpeg', 'set.no_ffmpeg', installCommand())],
    [t('set.tool_optimize'), can('ffmpeg') && (can('optimize') ? codecs.map((c) => CODEC_NAME[c]).join(', ') : state('optimize', 'set.no_encoders'))],
    [t('set.tool_trash'), state('trash', 'sheet.no_trash')],
    [t('set.tool_passwords'), !S.session.demo && state('passwords', 'login.not_kept')],      // the demo keeps none
    [t('set.tool_airdrop'), S.session.system === 'mac' && state('airdrop', 'set.no_airdrop')],
  ]));
}

function closing() {
  return section(t('set.close'), button(t('set.quit', { app: APP }), () => emit('quit')), hint(t('set.quit_hint')),
    h('p', { class: 'hint' }, `${t('set.version', { app: APP, version: S.session.version })} `,
      h('a', { href: REPOSITORY, target: '_blank', rel: 'noopener', text: t('set.code') })));
}

/** «Close the app?», only if there is something it would interrupt. */
export async function confirmQuit(status) {
  const c = status.counts || {};
  const text = [];
  if (c.active > 0 || (!status.paused_all && (c.queued > 0 || c.waiting_line > 0))) text.push(t('quit.downloads'));
  if (status.optimizing) text.push(t('quit.optimizing'));
  else if (status.opt && status.opt.queued > 0) text.push(t('quit.queued'));
  return !text.length || confirmDialog({ title: t('quit.title', { app: APP }), text: text.join(' '), ok: t('quit.ok') });
}
