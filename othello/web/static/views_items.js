// Processing: the by-hand work queues for Stage 2 (files and readers, translation,
// entities, copies) and corrections to social posts (transcript, private person flag).
import {
  api, append, attempt, badge, button, card, clear, confirmAction, el, field, fmtBytes, fmtTime, fmtTimeApprox, modal, notice, pageHead,
  readableTypes, safeLink, select, state, table, fill, toast, uploadFile,
} from './lib.js';

const VIEWS = [
  ['', 'All items'], ['files', 'Files and readers'], ['needs_translation', 'Needs translation'], ['needs_entities', 'Needs entities'],
  ['duplicate_suggestions', 'Copies to confirm'], ['unassigned', 'Not in an event'], ['social', 'Social posts'],
  ['private_accounts', 'Private accounts'],
];
const PAGE = 50;

export async function itemsView(main, params) {
  const view = params.get('view') || '';
  const container = el('div');
  fill(main, container);
  let offset = Number(params.get('offset') || 0);
  let query = params.get('q') || '';

  const tabs = el('nav', { class: 'tabs', 'aria-label': 'Queues' }, VIEWS.map(([key, label]) =>
    el('a', { href: `#/items${key ? `?view=${key}` : ''}`, class: key === view ? 'active' : '' }, label)));

  async function render() {
    fill(container, 
      pageHead('Processing', 'Stage 2: reading files, copies, translation and entities. Work through any queue by hand, or let the profile do it automatically.',
        toolButtons(view, render)),
      tabs);
    if (view === 'duplicate_suggestions') { container.append(await duplicatesPanel(render)); return; }
    if (view === 'files') { container.append(await filesPanel(params, render)); return; }
    const search = el('input', { type: 'search', placeholder: 'Search headlines, captions, accounts', value: query });
    search.addEventListener('change', () => { query = search.value; offset = 0; render(); });
    const apiView = view === 'social' ? '' : view;
    const kind = view === 'social' ? 'social' : '';
    const qs = new URLSearchParams({ limit: PAGE, offset });
    if (apiView) qs.set('view', apiView);
    if (kind) qs.set('kind', kind);
    if (query) qs.set('q', query);
    const data = await api('GET', `/items?${qs}`);
    const list = el('div', { class: 'stack' }, data.items.map((item) => itemCard(item, view, render)));
    const pager = el('div', { class: 'actions' },
      button('Previous', () => { offset = Math.max(0, offset - PAGE); render(); }, { disabled: offset === 0, small: true }),
      el('span', { class: 'small muted' }, `${data.total ? offset + 1 : 0}–${Math.min(offset + PAGE, data.total)} of ${data.total}`),
      button('Next', () => { offset += PAGE; render(); }, { disabled: offset + PAGE >= data.total, small: true }));
    container.append(el('div', { class: 'form-row', style: 'margin-bottom:.8rem' }, field('Search', search)),
      data.items.length ? list : notice('ok', emptyMessage(view)), pager);
  }
  await render();
}

function emptyMessage(view) {
  return {
    needs_translation: 'Nothing is waiting for translation.',
    needs_entities: 'Nothing is waiting for entity tagging.',
    unassigned: 'Every article is in an event.',
    private_accounts: 'No posts are flagged as private people.',
  }[view] || 'No items match.';
}

function toolButtons(view, render) {
  const out = [];
  if (view === 'needs_translation') {
    out.push(button('Translate with the model now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'translation' }),
      'Translation started. Progress shows on the Pipeline page.')));
    out.push(button('Retry failed', async () => { const r = await attempt(() => api('POST', '/translation/retry')); if (r) { render(); } }));
  }
  if (view === 'needs_entities') {
    out.push(button('Tag with the model now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'entities' }),
      'Entity tagging started. It uses the model only if the profile sets entities to automatic.')));
    out.push(button('Retry failed', async () => { const r = await attempt(() => api('POST', '/entities/retry')); if (r) { render(); } }));
  }
  if (view === 'files') {
    out.push(button('Read waiting files now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'reading' }),
      'Reading has started. Progress shows on the Pipeline page.'), { kind: 'primary' }));
    out.push(el('a', { class: 'button', href: '#/sources' }, 'Add files'));
  }
  if (view === 'duplicate_suggestions') {
    out.push(button('Check for copies now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'dedup' }), 'Started.')));
  }
  return out;
}

function statusBadges(item) {
  const kindBadge = { social: [item.platform || 'post', 'purple'], document: ['added file', 'info'] }[item.kind] || ['article', ''];
  const out = [badge(kindBadge[0], kindBadge[1])];
  if (item.readings_done) out.push(badge(`${item.readings_done} file${item.readings_done === 1 ? '' : 's'} read`, 'ok'));
  if (item.readings_open) out.push(badge(`${item.readings_open} file${item.readings_open === 1 ? '' : 's'} to read`, 'warn'));
  const t = item.translation_status;
  if (t === 'done') out.push(badge('translated', 'ok'));
  else if (t === 'pending') out.push(badge('translation waiting', 'warn'));
  else if (t === 'failed') out.push(badge('translation failed', 'danger'));
  if (item.entities_status === 'pending') out.push(badge('entities waiting', 'warn'));
  else if (item.entities_status === 'failed') out.push(badge('entities failed', 'danger'));
  if (item.near_dup_status === 'duplicate') out.push(badge(`copy of #${item.duplicate_of}`, 'info'));
  if (item.near_dup_status === 'suggested') out.push(badge('possible copy', 'warn'));
  if (item.kind === 'social' && item.account_is_public === 0) out.push(badge('private person', 'danger'));
  return out;
}

function itemCard(item, view, render) {
  const detail = el('div', { class: 'stack' });
  const wrap = el('article', { class: 'card' },
    el('div', { class: 'chips' }, statusBadges(item), el('span', { class: 'small muted', style: 'margin-left:.4rem' },
      `#${item.id} · ${item.outlet_name || item.outlet || ''} · ${fmtTimeApprox(item.published_at, item.published_at_approx)}`,
      item.language ? ` · ${item.language}` : '')),
    el('div', { class: 'headline', style: 'font-family:var(--serif);font-size:1.05rem;margin-top:.3rem' }, safeLink(item.url, item.headline)),
    item.headline_translated ? el('div', { class: 'translation' }, `Translation: ${item.headline_translated}`) : null,
    detail);
  detail.append(translationEditor(item, render), entityEditor(item, render));
  if (item.kind === 'social') detail.append(socialEditor(item, render));
  append(detail, fileActions(item, render));
  return wrap;
}

// Files for one item: attach a file (for example the video of a social post), read the article page when the
// profile allows it, and see what was read.
function fileActions(item, render) {
  const types = Object.values(readableTypes()).flat();
  const picker = el('input', { type: 'file', class: 'hidden', accept: types.map((t) => `.${t}`).join(','), 'aria-label': `File for item ${item.id}` });
  picker.addEventListener('change', async () => {
    const file = picker.files && picker.files[0];
    if (!file) return;
    const result = await attempt(() => uploadFile(file, item.id));
    picker.value = '';
    if (result) {
      toast(result.duplicate ? 'That file was already added to this item.' : 'File added. It is read when the reading stage runs.', 'ok');
      render();
    }
  });
  const out = [];
  if (types.length) {
    out.push(button(item.kind === 'social' ? 'Add the video or picture' : 'Add a file for this item', () => picker.click(), { small: true }), picker);
  }
  const pages = state.me.profile.settings.readers.text;
  if (item.kind === 'article' && pages.enabled && pages.article_pages === 'on_request' && !state.me.offline) {
    out.push(button('Read the full article', async () => {
      const r = await attempt(() => api('POST', `/items/${item.id}/read-article`));
      if (r) { toast(r.status === 'done' ? `Read ${r.text.length} characters from the page.` : (r.error || 'The page could not be read.'), r.status === 'done' ? 'ok' : 'error'); render(); }
    }, { small: true, title: 'Fetches this one page from the internet and keeps only its text.' }));
  }
  if (item.readings_done || item.readings_open) {
    out.push(el('a', { class: 'button small', href: `#/items?view=files&item=${item.id}` }, 'See what was read'));
  }
  return out.length ? el('div', { class: 'actions' }, out) : null;
}

const READER_BADGES = { text: ['document', ''], picture: ['picture', 'info'], video: ['video or audio', 'purple'] };
const READING_STATUS = {
  pending: ['not read yet', ''], waiting: ['waiting for a person', 'warn'], done: ['read', 'ok'], failed: ['could not be read', 'danger'],
  skipped: ['removed', ''],
};
const FILE_FILTERS = [['', 'All files'], ['waiting', 'Waiting for a person'], ['failed', 'Could not be read'], ['pending', 'Not read yet'],
  ['done', 'Read']];
const AUDIO_ONLY = ['mp3', 'm4a', 'wav', 'ogg', 'flac'];

async function filesPanel(params, render) {
  const status = params.get('status') || '';
  const itemId = params.get('item') || '';
  const qs = new URLSearchParams({ limit: 100 });
  if (status) qs.set('status', status);
  if (itemId) qs.set('item_id', itemId);
  const data = await api('GET', `/readings?${qs}`);
  const base = `#/items?view=files${itemId ? `&item=${itemId}` : ''}`;
  const filters = el('div', { class: 'chips' }, FILE_FILTERS.map(([key, label]) =>
    el('a', { class: `chip${key === status ? ' active' : ''}`, href: `${base}${key ? `&status=${key}` : ''}` }, label)));
  const list = data.readings.length ? el('div', { class: 'stack' }, data.readings.map((r) => readingCard(r, render)))
    : notice('ok', status || itemId ? 'No files match.' : 'No files yet. ', status || itemId ? null : el('a', { href: '#/sources' }, 'Add files on the Sources page.'));
  return el('div', { class: 'stack' },
    el('p', { class: 'small muted' }, 'The readers turn added files into text. Documents are read directly, pictures are described by the ',
      'picture model, and videos are transcribed by the speech model. Check or correct what was read here: the text is used to match ',
      'files to events, and short excerpts go to the drafting model. Only the text is kept, never the file.'),
    filters,
    itemId ? el('p', { class: 'small' }, `Showing the files of item #${itemId}. `, el('a', { href: '#/items?view=files' }, 'Show all files')) : null,
    list,
    data.total > data.readings.length ? el('p', { class: 'small muted' }, `Showing ${data.readings.length} of ${data.total}.`) : null);
}

function clock(seconds) {
  const s = Math.round(seconds || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rest = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${rest}` : `${m}:${rest}`;
}

function readingFacts(r) {
  const d = r.details || {};
  const out = [];
  if (d.width && d.height) out.push(`${d.width} × ${d.height}`);
  if (d.taken_at) out.push(`taken ${fmtTime(d.taken_at)}`);
  if (d.duration_seconds) out.push(clock(d.duration_seconds));
  if (d.has_audio === false) out.push('no sound');
  if (d.pages) out.push(`${d.pages} page${d.pages === 1 ? '' : 's'}`);
  if (d.frames_described) out.push(`${d.frames_described} frames described`);
  return out;
}

function preview(r) {
  if (!r.file_kept || !['picture', 'video'].includes(r.reader)) return null;
  const src = `/api/readings/${r.id}/preview`;
  if (r.reader === 'picture') return el('div', { class: 'preview' }, el('img', { src, alt: `The picture ${r.file_name || ''}`, loading: 'lazy' }));
  const tag = AUDIO_ONLY.includes(r.file_ext) ? 'audio' : 'video';
  return el('div', { class: 'preview' }, el(tag, { src, controls: true, preload: 'metadata' }));
}

function waitingMessage(r) {
  if (r.reader === 'picture') return 'Look at the picture and describe what it shows. Copy any text you can read in it exactly. Do not identify people from how they look, and do not guess what cannot be seen.';
  if (r.reader === 'video') return 'Play the file, then type what is said (and, if it helps, what it shows).';
  return 'Type the text of this file.';
}

function readingCard(r, render) {
  const [readerLabel, readerKind] = READER_BADGES[r.reader] || [r.reader, ''];
  const [statusLabel, statusKind] = READING_STATUS[r.status] || [r.status, ''];
  const meta = [`#${r.id}`, r.file_name || '', r.file_size ? fmtBytes(r.file_size) : '', ...readingFacts(r),
    r.read_at ? `read ${fmtTime(r.read_at)}` : ''].filter(Boolean).join(' · ');
  const body = el('div', { class: 'stack' });
  if (r.error) append(body, notice('danger', r.error));
  if (r.details && r.details.note) append(body, notice('warn', r.details.note));
  const byHand = r.status === 'waiting' || r.status === 'failed' || (r.status === 'pending' && r.reader !== 'text');
  if (byHand) {
    const text = el('textarea', { rows: 5, placeholder: r.reader === 'video' ? 'What is said in the video' : 'Description or text' });
    append(body, [r.status === 'waiting' ? notice('warn', waitingMessage(r)) : null,
      r.status === 'pending' ? el('p', { class: 'small muted' }, 'Not read yet: the reading stage reads it with the model chosen in your profile. ',
        'You can also describe it yourself now.') : null,
      field(r.reader === 'video' ? 'Transcript' : r.reader === 'picture' ? 'Description' : 'Text', text,
        'Handy or any other speech-to-text tool can type into this box.'),
      el('div', { class: 'actions' }, button('Save', async () => {
        if (await attempt(() => api('PUT', `/readings/${r.id}`, { text: text.value }), 'Saved. It is now used for matching and drafting.')) render();
      }, { kind: 'primary', small: true }))]);
  } else if (r.status === 'done') {
    append(body, [el('div', { class: 'read-text' }, r.excerpt || ''),
      el('p', { class: 'small muted' }, `Read by: ${r.method || 'unknown'}`,
        r.characters > (r.excerpt || '').length ? ` · showing the first ${(r.excerpt || '').length} of ${r.characters} characters` : '')]);
  } else if (r.status === 'pending') {
    append(body, el('p', { class: 'small muted' }, 'Waiting for the reading stage. Press “Read waiting files now”, or run the pipeline.'));
  }
  const actions = [];
  if (r.status === 'done') actions.push(button('Correct the text', () => correctText(r, render), { small: true }));
  if (r.status !== 'pending' && r.origin !== 'article_page' && r.file_kept) {
    actions.push(button(r.status === 'done' ? 'Read again' : 'Try again', async () => {
      if (r.status === 'done' && !(await confirmAction('Read this file again? The current text, including any corrections, is replaced.', 'Read again'))) return;
      if (await attempt(() => api('POST', `/readings/${r.id}/retry`), 'It will be read when the reading stage runs next.')) render();
    }, { small: true }));
  }
  actions.push(button('Remove', async () => {
    const what = r.origin === 'folder' ? 'The file in your folder is left alone.' : r.origin === 'upload' ? 'An uploaded file that is still waiting is deleted.' : '';
    if (!(await confirmAction(`Remove “${r.file_name || r.item_headline}” from the readers? What was read is no longer used. ${what}`, 'Remove'))) return;
    if (await attempt(() => api('DELETE', `/readings/${r.id}`), 'Removed.')) render();
  }, { small: true, kind: 'danger' }));
  const view = preview(r);
  return el('article', { class: 'card' },
    el('div', { class: 'chips' }, badge(readerLabel, readerKind), badge(statusLabel, statusKind),
      r.origin === 'article_page' ? badge('article page', 'info') : r.origin === 'folder' ? badge('read in place') : null,
      el('span', { class: 'small muted', style: 'margin-left:.4rem' }, meta)),
    el('p', { class: 'small', style: 'margin:.3rem 0' }, r.item_kind === 'document' ? 'Added file: ' : `For the ${r.item_kind === 'social' ? 'post' : 'article'}: `,
      el('strong', {}, r.item_headline || '')),
    el('div', { class: `reading${view ? '' : ' no-preview'}` }, view, body),
    el('div', { class: 'actions' }, actions));
}

async function correctText(r, render) {
  const full = await attempt(() => api('GET', `/readings/${r.id}`));
  if (!full) return;
  const text = el('textarea', { rows: 14, value: full.text || '', class: 'editor' });
  modal(`Correct what was read from ${r.file_name || 'this file'}`, el('div', { class: 'stack' },
    el('p', { class: 'small muted' }, 'Your corrected text replaces what the reader produced. The change is kept in the record.'), text), [
    { text: 'Cancel', onClick: () => true },
    { text: 'Save', kind: 'primary', onClick: async () => Boolean(await attempt(() => api('PUT', `/readings/${r.id}`, { text: text.value }), 'Saved.')) && (render(), true) },
  ]);
}

function translationEditor(item, render) {
  if (item.translation_status === 'not_needed') return el('p', { class: 'small muted' }, 'Already in the working language.');
  const input = el('input', { value: item.headline_translated || '', placeholder: 'Type the translation', style: 'flex:1 1 20rem' });
  const lang = select([{ value: '', label: 'Language not set' }, ...state.options.languages.map((l) => ({ value: l.code, label: l.name }))], item.language || '');
  lang.setAttribute('aria-label', 'Language of the headline');
  lang.addEventListener('change', async () => {
    if (await attempt(() => api('PATCH', `/items/${item.id}`, { language: lang.value }), 'Language saved.')) render();
  });
  return el('div', { class: 'form-row' },
    field('Translation', input, item.translation_method ? `Last set by: ${item.translation_method}` : null),
    field('Original language', lang),
    button('Save translation', async () => {
      if (await attempt(() => api('PUT', `/items/${item.id}/translation`, { text: input.value }), 'Translation saved.')) render();
    }));
}

function entityEditor(item, render) {
  const chips = el('div', { class: 'chips' }, item.entities.length ? item.entities.map((e) => el('span', { class: 'chip', title: `${e.type}, added by ${e.method}` },
    e.name, el('span', { class: 'small muted' }, ` · ${e.type}`),
    button('×', async () => {
      if (await attempt(() => api('DELETE', `/items/${item.id}/entities/${e.id}`))) render();
    }, { label: `Remove ${e.name}` }))) : el('span', { class: 'small muted' }, 'No entities yet.'));
  const name = el('input', { placeholder: 'Name as written, e.g. Portsmouth', 'aria-label': 'Entity name' });
  const type = select(state.options.entity_types.map((t) => ({ value: t, label: { person: 'Person', place: 'Place', org: 'Organisation', other: 'Other' }[t] || t })), 'place');
  type.setAttribute('aria-label', 'Entity type');
  const form = el('form', { class: 'actions' }, name, type, el('button', { type: 'submit' }, 'Add'));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!name.value.trim()) return;
    if (await attempt(() => api('POST', `/items/${item.id}/entities`, { name: name.value, type: type.value }))) render();
  });
  const done = item.entities_status !== 'done' ? button('No more entities', async () => {
    if (await attempt(() => api('POST', `/items/${item.id}/entities/done`), 'Marked as done.')) render();
  }, { small: true }) : null;
  return el('div', {}, el('strong', { class: 'small' }, 'People, places and organisations'), chips, el('div', { class: 'actions' }, form, done));
}

function socialEditor(item, render) {
  const transcript = el('textarea', { rows: 3, value: item.transcript || '', placeholder: 'Paste what is said in the video, if anything' });
  const flag = select([{ value: '', label: 'Not sure' }, { value: '1', label: 'Public figure' }, { value: '0', label: 'Private person' }],
    item.account_is_public === null || item.account_is_public === undefined ? '' : String(item.account_is_public));
  return el('div', { class: 'stack' },
    item.caption ? el('p', { class: 'small' }, el('strong', {}, `${item.account_handle || 'Unknown account'}: `), item.caption) : null,
    el('div', { class: 'form-row' },
      field('Transcript', transcript, 'Used to match the post to events (M5).'),
      field('Account type', flag, 'Private people are flagged when cited (M6).')),
    button('Save post details', async () => {
      const value = flag.value === '' ? null : flag.value === '1';
      if (await attempt(() => api('PATCH', `/items/${item.id}`, { transcript: transcript.value, account_is_public: value }), 'Saved.')) render();
    }, { small: true }));
}

async function duplicatesPanel(render) {
  const pairs = await api('GET', '/duplicates?status=suggested');
  if (!pairs.length) return notice('ok', 'No possible copies are waiting. When dedup runs by hand, Othello lists likely copies here.');
  return card(`${pairs.length} possible copies`,
    el('p', { class: 'small muted' }, 'A copy (for example the same wire story on another site) stays in Othello and joins its original’s event, ',
      'but counts as the same source.'),
    table([
      { title: 'This item', render: (p) => el('div', {}, safeLink(p.item_url, p.item_headline), el('div', { class: 'small muted' }, p.item_outlet || '')) },
      { title: 'Looks like a copy of', render: (p) => el('div', {}, safeLink(p.original_url, p.original_headline), el('div', { class: 'small muted' }, p.original_outlet || '')) },
      { title: 'Similarity', render: (p) => `${Math.round(p.score * 100)}%` },
      { title: '', render: (p) => el('div', { class: 'actions' },
        button('It is a copy', async () => { if (await attempt(() => api('POST', '/duplicates/decide', { item_id: p.item_id, original_id: p.original_id, confirm: true }))) render(); }, { small: true, kind: 'ok' }),
        button('Not a copy', async () => { if (await attempt(() => api('POST', '/duplicates/decide', { item_id: p.item_id, original_id: p.original_id, confirm: false }))) render(); }, { small: true })) },
    ], pairs));
}
