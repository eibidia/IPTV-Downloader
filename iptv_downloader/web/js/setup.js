/* Signing in and the first run: the provider, where to save and which screen to optimize for. */
import { $, $$, APP, S, button, can, emit, get, h, loadSettings, on, post, saveSettings } from './core.js';
import { say, t } from './i18n.js';
import { devicePicker } from './devices.js';
import { folderPicker } from './folders.js';
import { field, radios, refocus, setTitle, showError, showScreen, toast, toastError } from './ui.js';

const STEPS = ['provider', 'folder', 'device'];
const body = $('#setup-body');
let step = 'provider';

/** Shows a step, or enters the app if there is none left. error: why the last account could not get in.
    kept: the step was already there, and this is where it was. */
export async function enterSetup(name, error, kept) {
  if (!name) {
    emit('ready');
    return;
  }
  step = name;
  showScreen('setup');
  document.title = APP;
  if (step !== 'provider' && !S.settings) {
    try { await loadSettings(); } catch (e) { error = e.message; }
  }
  const first = S.session.first_run;
  setTitle($('#setup-title'), t(step === 'provider' && !first ? 'login.title' : `setup.${step}`));
  $('#setup-step').textContent = first ? t('setup.step', { n: STEPS.indexOf(step) + 1, of: STEPS.length }) : '';
  $('#screen-setup').dataset.step = step;
  body.replaceChildren(...{ provider: providerStep, folder: folderStep, device: deviceStep }[step](error, kept).filter(Boolean));
  window.scrollTo(0, 0);
  const at = body.querySelector('[autofocus]');
  if (at) at.focus();
  else refocus($('#setup-title'));      // a screen reader says which step this is, and the Tab key goes on from here
}
/** After a step the server says which one follows. */
async function next() {
  S.session = await get('/api/session');
  await enterSetup(S.session.setup);
}
const lead = (text) => h('p', { class: 'lead', text });

/** In another language the step is drawn again from nothing: what was open and what was typed go back to their place. */
on('language', async () => {
  if (S.screen !== 'setup') return;
  const at = document.activeElement;
  const typed = $$('input', body);
  const more = $('details', body);
  const adding = $('[aria-expanded="true"]', body);       // the name of a new folder
  const path = $('#folder-path', body);
  await enterSetup(step, S.session.error && say(S.session.error), { folder: path && path.value });
  for (const was of typed) {
    const now = $(`#${was.id}`, body);
    if (!now) continue;
    now.value = was.value;
    if (was.checked !== now.checked) now.click();
  }
  if (more) $('details', body).open = more.open;
  if (adding) $('[aria-expanded]', body).click();
  setTimeout(() => refocus(at));      // a form takes the focus for itself a moment after it is drawn
});

// ---------- 1. The provider ----------

/** What a «get.php» link has inside: many providers only hand out that. */
function insideLink(text) {
  try {
    const url = new URL(/^https?:\/\//i.test(text) ? text : `http://${text}`);
    const username = url.searchParams.get('username');
    const password = url.searchParams.get('password');
    return username && password ? { server: url.origin, username, password } : null;
  } catch (_) {
    return null;
  }
}

function providerStep(error) {
  const saved = S.session.provider;
  const stored = !!S.session.error;           // the account of the last time could not get in: its password is still kept
  let { kind } = saved;
  const input = (id, props) => h('input', { type: 'text', id: `f-${id}`, autocomplete: 'off', autocapitalize: 'off', autocorrect: 'off',
    spellcheck: 'false', ...props });
  const server = input('server', { value: kind === 'xtream' ? saved.server : '', inputmode: 'url', placeholder: 'http://example.com:8080' });
  const user = input('user', { value: saved.username, autocomplete: 'username' });
  const pass = input('pass', { type: 'password', autocomplete: 'current-password', placeholder: stored ? t('login.stored') : null });
  const link = input('link', { inputmode: 'url', placeholder: stored && kind === 'm3u' ? t('login.stored') : 'http://example.com/list.m3u' });
  const agent = input('agent', { value: saved.user_agent, placeholder: t('login.agent_hint') });
  const insecure = h('input', { type: 'checkbox', id: 'f-insecure' });
  insecure.checked = saved.insecure;
  const found = h('p', { class: 'hint', role: 'status', hidden: true });
  const problem = h('p', { class: 'err', role: 'alert', hidden: true });
  const go = h('button', { class: 'btn solid', type: 'submit', text: t('login.go') });

  const xtream = h('div', { class: 'fields' }, field(t('login.server'), server), found, field(t('login.user'), user), field(t('login.pass'), pass));
  const m3u = h('div', { class: 'fields' }, field(t('login.link'), link, h('p', { class: 'hint', id: 'link-hint', text: t('login.link_hint') })));
  const pick = (value) => {
    kind = value;
    xtream.hidden = kind !== 'xtream';
    m3u.hidden = kind !== 'm3u';
  };
  pick(kind);

  server.addEventListener('input', () => {
    const parts = insideLink(server.value.trim());
    if (!parts) return;
    server.value = parts.server;
    user.value = parts.username;
    pass.value = parts.password;
    found.textContent = t('login.found');
    found.hidden = false;
    go.focus();
  });

  async function submit(ev) {
    ev.preventDefault();
    showError(problem);
    const again = stored && kind === saved.kind;
    const missing = kind === 'm3u' ? (link.value.trim() || again ? null : link)
      : [server, user, ...(again ? [] : [pass])].find((x) => !x.value.trim());
    if (missing) {
      showError(problem, t(kind === 'm3u' ? 'login.empty_link' : 'login.empty'));
      missing.focus();
      return;
    }
    go.disabled = true;
    go.textContent = t('login.going');
    const account = kind === 'm3u' ? { server: link.value.trim() || saved.server, username: link.value.trim() ? '' : saved.username }
      : { server: server.value.trim(), username: user.value.trim(), password: pass.value };
    try {
      S.session = await post('/api/sign-in', { kind, ...account, user_agent: agent.value.trim(), insecure: insecure.checked });
      if (!S.session.remembered && can('passwords')) toast(t('login.not_remembered'));
      await enterSetup(S.session.setup);
    } catch (e) {
      showError(problem, e.message);
      go.disabled = false;
      go.textContent = t('login.go');
      (kind === 'm3u' ? link : pass).focus();
    }
  }
  if (error) showError(problem, error);
  const start = kind === 'm3u' ? link : !server.value ? server : !user.value ? user : pass;
  start.setAttribute('autofocus', '');

  return [
    lead(t(S.session.first_run ? 'login.lead' : 'login.lead_again')),
    needs(),
    h('form', { class: 'form', novalidate: true, onsubmit: submit, oninput: () => showError(problem) },
      h('div', { class: 'choices row', role: 'radiogroup', 'aria-label': t('login.kind') },
        ...radios('kind', [['xtream', t('login.kind_xtream')], ['m3u', t('login.kind_m3u')]], kind, pick)),
      xtream, m3u,
      h('details', { open: !!(saved.user_agent || saved.insecure) }, h('summary', { text: t('login.more') }),
        h('div', { class: 'fields' }, field(t('login.agent'), agent),
          h('div', { class: 'check' }, insecure, h('label', { for: 'f-insecure', text: t('login.insecure') })))),
      problem, go,
      h('p', { class: 'hint', text: t(can('passwords') ? `login.kept_${S.session.system}` : 'login.not_kept') })),
  ];
}

// ---------- 2. Where to save ----------

function folderStep(error, kept) {
  return [lead(t('setup.folder_lead')), error && h('p', { class: 'err', role: 'alert', text: error }),
    folderPicker({ start: (kept && kept.folder) || (S.settings && S.settings.dest_dir), done: () => next().catch(toastError) })];
}

// ---------- 3. The screen ----------

function deviceStep(error, kept) {
  const finish = async () => {
    try {
      await saveSettings({ setup_done: true });
      await next();
    } catch (e) {
      toastError(e);
    }
  };
  return [lead(t('setup.device_lead')), h('p', { class: 'skip-line' }, button(t('setup.device_skip'), finish)),
    devicePicker({ use: true, done: finish, again: !!kept })];
}

// ---------- What the computer lacks ----------

const INSTALL = { mac: 'brew install ffmpeg', windows: 'winget install Gyan.FFmpeg', linux: 'sudo apt install ffmpeg' };
/** The command that installs ffmpeg on this computer. */
export const installCommand = () => INSTALL[S.session.system];

/** Without ffmpeg nothing can be turned into MP4: how to install it, and a button to look again. */
export function needs() {
  if (can('ffmpeg')) return null;
  const box = h('div', { class: 'needs', role: 'status' }, h('strong', { text: t('needs.title') }),
    h('span', { text: t(`needs.text_${S.session.system}`) }), h('code', { text: installCommand() }),
    button(t('needs.check'), async () => {
      try {
        S.session = await get('/api/session');
      } catch (e) {
        toastError(e);
        return;
      }
      if (can('ffmpeg')) {
        box.remove();
        toast(t('needs.found'));
        emit('checked');
      } else toast(t('needs.still'), { error: true });
    }));
  return box;
}
