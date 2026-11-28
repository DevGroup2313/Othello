// Processing: the by-hand work queues for Stage 2 (translation, entities, copies)
// and corrections to social posts (transcript, private person flag).
import {
  api, attempt, badge, button, card, clear, el, field, fmtTimeApprox, notice, pageHead, safeLink, select, state, table, fill,
} from './lib.js';

const VIEWS = [
  ['', 'All items'], ['needs_translation', 'Needs translation'], ['needs_entities', 'Needs entities'],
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
      pageHead('Processing', 'Stage 2: copies, translation and entities. Work through any queue by hand, or let the profile do it automatically.',
        toolButtons(view, render)),
      tabs);
    if (view === 'duplicate_suggestions') { container.append(await duplicatesPanel(render)); return; }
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
  if (view === 'duplicate_suggestions') {
    out.push(button('Check for copies now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'dedup' }), 'Started.')));
  }
  return out;
}

function statusBadges(item) {
  const out = [badge(item.kind === 'social' ? (item.platform || 'post') : 'article', item.kind === 'social' ? 'purple' : '')];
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
  return wrap;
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
