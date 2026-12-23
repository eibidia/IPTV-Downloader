/* Choosing a screen: the phones and tablets of the list, grouped by brand, or the measures typed by hand. What is
   chosen stays among the person's own devices. */
import { $$, S, button, can, emit, get, h, norm, post } from './core.js';
import { CODEC_NAME, commas, fmtSize, t } from './i18n.js';
import { closePanel, field, openPanel, radios, showError, stateMessage } from './ui.js';

let groups = null;
const groupName = (g) => g.name || t(g.key);
/** «2622 × 1206, HDR» */
export const screenText = (d) => commas(fmtSize(d.long, d.short), d.hdr && 'HDR');

async function save(body) {
  const { saved, ...settings } = await post('/api/devices', body);
  S.settings = settings;
  emit('settings');
  return settings.devices.find((d) => d.id === saved);
}

let last = {};      // where the list was left: the brand, what was searched for and the form that was open
/** The list, as an element with two columns: brands on the left and their models on the right.
    done(device) is called once it is saved. use: it becomes the usual one. again: it goes on from where it was left. */
export function devicePicker({ use, done, again }) {
  if (!again) last = {};
  const at = last;
  const brands = h('nav', { class: 'cats', 'aria-label': t('device.brands') });
  const search = h('input', { type: 'search', class: 'search', id: 'device-search', autocomplete: 'off', spellcheck: 'false',
    value: at.query || '', placeholder: t('device.search'), 'aria-label': t('device.search') });
  const list = h('ul', { class: 'models' });
  const message = h('div', { hidden: true });
  const right = h('div', { class: 'pick-list' });
  const el = h('div', { class: 'axis picker' }, h('div', { class: 'side' }, brands), right);
  const edit = (device) => {
    at.form = { device };
    right.replaceChildren(deviceForm(device, { use, done, back: showList }));
  };
  const byHand = button(t('device.by_hand'), () => edit(null));

  function showList() {
    at.form = null;
    right.replaceChildren(h('div', { class: 'tools' }, search, byHand), list, message);
    paint();
  }
  function paint() {
    at.query = search.value;
    const terms = norm(search.value).split(/\s+/).filter(Boolean);
    const found = terms.length
      ? groups.flatMap((g) => g.devices.filter((d) => terms.every((term) => norm(`${groupName(g)} ${d.name}`).includes(term))))
      : at.brand.devices;
    list.replaceChildren(...found.map((d) => h('li', null, h('button', { type: 'button', onclick: () => edit(d) },
      h('span', { text: d.name }), h('span', { class: 'soft', text: screenText(d) })))));
    message.hidden = true;
    if (!found.length) {
      stateMessage(message, { title: t('search.none', { query: search.value.trim() }), text: t('device.none_found'),
        action: { label: t('device.by_hand'), run: () => edit(null) } });
    }
    for (const b of $$('.cat', brands)) {
      if (!terms.length && b.dataset.id === at.brand.id) b.setAttribute('aria-current', 'true');
      else b.removeAttribute('aria-current');
    }
  }
  async function start() {
    right.replaceChildren(h('p', { class: 'soft', role: 'status', text: t('device.loading') }));
    try {
      groups = groups || (await get('/api/devices')).groups;
    } catch (e) {
      const box = h('div');
      stateMessage(box, { title: t('device.failed'), text: e.message, action: { label: t('act.retry'), run: start } });
      right.replaceChildren(box);
      return;
    }
    at.brand = at.brand || groups[0];
    brands.replaceChildren(...groups.map((g) => h('button', { class: 'cat', type: 'button', 'data-id': g.id, onclick: () => {
      at.brand = g;
      search.value = '';
      showList();
    } }, h('span', { class: 'cat-name', text: groupName(g) }))));
    const { form } = at;
    showList();
    if (form) edit(form.device);
  }
  search.addEventListener('input', paint);
  start();
  return el;
}

/** The last step: the video format and, for a screen that is not on the list, its name and its measures.
    device: one from the list, one of the person's own (it has a codec) or null to type everything. */
function deviceForm(device, { use, done, back }) {
  const own = device && device.codec ? device : null;
  const typed = !device || (own && !own.model);
  const codecs = (S.session.checks.codecs || []);
  let codec = own ? own.codec : codecs.includes('hevc') || !codecs.length ? 'hevc' : 'h264';
  const text = (id, value, props) => h('input', { type: 'text', id: `device-${id}`, value, autocomplete: 'off', spellcheck: 'false', ...props });
  const number = (id, value) => text(id, value, { inputmode: 'numeric', class: 'short' });
  const name = text('name', own ? own.name : '', { maxlength: 40, placeholder: t('device.name_hint') });
  const width = number('width', own ? own.long : '');
  const height = number('height', own ? own.short : '');
  const hdr = h('input', { type: 'checkbox', id: 'device-hdr' });
  hdr.checked = !!(own && own.hdr);
  const hdrLine = h('div', { class: 'check' }, hdr, h('label', { for: 'device-hdr', text: t('device.hdr') }));
  const error = h('p', { class: 'err', role: 'alert', hidden: true });
  const go = h('button', { class: 'btn solid', type: 'submit', text: t(own ? 'act.save' : use ? 'device.use' : 'device.add') });
  const pickCodec = (value) => {
    codec = value;
    hdrLine.hidden = value !== 'hevc';      // H.264 has no HDR worth the name
  };
  const format = h('div', { class: 'choices', role: 'radiogroup', 'aria-labelledby': 'device-format' },
    h('p', { id: 'device-format', class: 'soft', text: t('device.format') }),
    ...radios('codec', ['hevc', 'h264'].map((c) => [c, CODEC_NAME[c], t(`device.${c}_hint`), can('optimize') && !codecs.includes(c)]), codec, pickCodec));
  pickCodec(codec);

  const form = h('form', { class: 'form', novalidate: true, onsubmit: async (ev) => {
    ev.preventDefault();
    showError(error);
    go.disabled = true;
    try {
      const body = { codec, use: !!use };
      if (own) body.id = own.id;
      if (typed) Object.assign(body, { name: name.value.trim(), width: width.value.trim(), height: height.value.trim(), hdr: hdr.checked });
      else if (!own) body.model = device.id;
      done(await save(body));
    } catch (e) {
      showError(error, e.message);
      if (e.id === 'device.no_name') name.focus();
      else if (e.id === 'device.bad_size') width.focus();
    } finally {
      go.disabled = false;
    }
  } },
  h('div', null, h('h3', { text: device ? device.name : t('device.by_hand') }),
    h('p', { class: 'soft', text: device ? screenText(device) : t('device.by_hand_text') })),
  typed && field(t('device.name'), name),
  typed && h('div', { class: 'measures' }, field(t('device.width'), width), h('span', { 'aria-hidden': 'true', text: '×' }), field(t('device.height'), height)),
  format, typed && hdrLine, error,
  h('div', { class: 'acts-row' }, go, back && button(t('device.back'), back)));
  setTimeout(() => {
    if (!form.isConnected) return;
    (typed ? name : go).focus({ preventScroll: true });
    if (typed) name.select();
  });
  return form;
}

/** In a dialog of its own: picks a device from the list and gives it back once saved. */
export function askDevice({ use, done }) {
  openPanel(t('device.pick'), devicePicker({ use, done: (device) => { closePanel(); done(device); } }));
}
/** Changes one of the person's own. */
export function editDevice(device, done) {
  openPanel(t('device.edit'), h('div', { class: 'axis' }, h('div', { class: 'beside' },
    deviceForm(device, { done: (saved) => { closePanel(); done(saved); } }))));
}
