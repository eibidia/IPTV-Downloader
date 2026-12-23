/* Choosing where to save. A web page cannot ask the system for a folder, so this walks through the disk instead. */
import { $$, S, button, get, h, post } from './core.js';
import { t } from './i18n.js';
import { closePanel, openPanel, showError } from './ui.js';

const PLACES = { movies: 1, downloads: 1, icloud: 1, onedrive: 1, home: 1 };
const placeName = (p) => (PLACES[p.key] ? t(`folder.place_${p.key}`) : p.name);

/** Two columns: starting points on the left and what is inside the folder on the right. done(settings) once saved. */
export function folderPicker({ start, done }) {
  const places = h('nav', { class: 'cats', 'aria-label': t('folder.places') });
  const path = h('input', { type: 'text', id: 'folder-path', class: 'path', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
    'aria-label': t('folder.path') });
  const list = h('ul', { class: 'models folders' });
  const error = h('p', { class: 'err', role: 'alert', hidden: true });
  const up = button(t('folder.up'), () => go(here.parent));
  const fresh = h('input', { type: 'text', id: 'folder-new', autocomplete: 'off', placeholder: t('folder.new_name'), 'aria-label': t('folder.new_name') });
  const newLine = h('form', { class: 'inline', hidden: true, onsubmit: create }, fresh,
    h('button', { class: 'btn', type: 'submit', text: t('folder.create') }));
  const newButton = button(t('folder.new'), () => {
    newLine.hidden = !newLine.hidden;
    newButton.setAttribute('aria-expanded', String(!newLine.hidden));
    if (!newLine.hidden) fresh.focus();
  }, { 'aria-expanded': 'false' });
  const save = button(t('folder.save_here'), choose, { class: 'btn solid' });
  const el = h('div', { class: 'axis picker' }, h('div', { class: 'side' }, places),
    h('div', { class: 'pick-list' },
      h('form', { class: 'path-line', onsubmit: (ev) => { ev.preventDefault(); go(path.value.trim()); } }, path),
      h('div', { class: 'tools' }, up, newButton), newLine, list, error,
      h('div', { class: 'acts-row' }, save, h('p', { class: 'hint', text: t('folder.inside') }))));
  let here = { path: null, parent: null };

  /** focus: put it on the list, because the button that was pressed is no longer there. */
  async function go(where, focus) {
    if (!where) return;
    showError(error);
    try {
      here = await get(`/api/folders?path=${encodeURIComponent(where)}`);
    } catch (e) {
      showError(error, e.message);
      return;
    }
    path.value = here.path;
    up.disabled = !here.parent;
    newButton.disabled = save.disabled = !here.writable;
    if (!here.writable) showError(error, t('folder.no_writing'));
    list.replaceChildren(...here.folders.map((f) => h('li', null, h('button', { type: 'button', text: f.name, onclick: () => go(f.path, true) }))));
    if (!here.folders.length) list.append(h('li', { class: 'soft', text: t('folder.empty') }));
    list.scrollTop = 0;
    for (const b of $$('.cat', places)) {
      if (b.dataset.path === here.path) b.setAttribute('aria-current', 'true');
      else b.removeAttribute('aria-current');
    }
    if (focus) (list.querySelector('button') || save).focus({ preventScroll: true });
  }
  async function create(ev) {
    ev.preventDefault();
    try {
      const made = await post('/api/folders', { parent: here.path, name: fresh.value.trim() });
      fresh.value = '';
      newLine.hidden = true;
      newButton.setAttribute('aria-expanded', 'false');
      await go(made.path);
      save.focus();
    } catch (e) {
      showError(error, e.message);
      fresh.focus();
    }
  }
  async function choose() {
    // What counts is what is written: somebody may have typed a path and pressed the button without Enter.
    const typed = path.value.trim();
    save.disabled = true;
    try {
      S.settings = await post('/api/settings', { dest_dir: typed || here.path });
      done(S.settings);
    } catch (e) {
      showError(error, e.message);
    } finally {
      save.disabled = false;
    }
  }

  (async () => {
    try {
      const first = await get('/api/folders');
      places.replaceChildren(...first.places.map((p) => h('button', { class: 'cat', type: 'button', title: p.path, 'data-path': p.path,
        onclick: () => go(p.path) }, h('span', { class: 'cat-name', text: placeName(p) }))));
      await go(start || (first.places[0] && first.places[0].path));
      if (!here.path && first.places.length) await go(first.places[0].path);     // the one it had is gone
    } catch (e) {
      showError(error, e.message);
    }
  })();
  return el;
}

/** In a dialog of its own, from Settings. */
export function askFolder(start, done) {
  openPanel(t('folder.title'), folderPicker({ start, done: (settings) => { closePanel(); done(settings); } }));
}
