// The record (audit log, answer A6) and the model call log.
import {
  api, attempt, badge, button, card, clear, el, field, fmtMoney, fmtTime, modal, notice, pageHead, select, table, fill,
} from './lib.js';

const STAGES = ['', 'auth', 'admin', 'settings', 'collection', 'processing', 'translation', 'entities', 'clustering', 'social',
  'review', 'drafting', 'pipeline', 'backup'];

export async function auditView(main) {
  const container = el('div');
  fill(main, container);
  const filters = { stage: '', target_type: '', target_id: '' };
  let rows = [];

  const stage = select(STAGES.map((s) => ({ value: s, label: s || 'All stages' })), '');
  const targetType = el('input', { placeholder: 'story, event, item…' });
  const targetId = el('input', { placeholder: 'number', style: 'width:7rem' });
  const verifyOut = el('div');
  const tableBox = el('div');
  const more = button('Load older entries', () => load(true));

  async function load(older = false) {
    const qs = new URLSearchParams({ limit: 100 });
    if (filters.stage) qs.set('stage', filters.stage);
    if (filters.target_type) qs.set('target_type', filters.target_type);
    if (filters.target_id) qs.set('target_id', filters.target_id);
    if (older && rows.length) qs.set('before_id', rows[rows.length - 1].id);
    const page = await api('GET', `/audit?${qs}`);
    rows = older ? rows.concat(page) : page;
    more.disabled = page.length < 100;
    tableBox.replaceChildren(table([
      { title: 'When', render: (r) => el('span', { class: 'small nowrap' }, fmtTime(r.ts)) },
      { title: 'Who', render: (r) => (r.actor === 'system' ? badge('system') : r.actor) },
      { title: 'Stage', render: (r) => r.stage },
      { title: 'Action', render: (r) => r.action.replaceAll('_', ' ') },
      { title: 'About', render: (r) => (r.target_type ? targetLink(r) : '—') },
      { title: 'Details', render: (r) => details(r.details) },
    ], rows, { empty: 'No entries match.' }));
  }

  const apply = button('Filter', () => {
    filters.stage = stage.value; filters.target_type = targetType.value.trim(); filters.target_id = targetId.value.trim();
    load();
  });
  const verify = button('Verify the record', async () => {
    const result = await attempt(() => api('GET', '/audit/verify'));
    if (!result) return;
    verifyOut.replaceChildren(result.ok
      ? notice('ok', `The record is intact: all ${result.checked} entries match their hash chain.`)
      : notice('danger', `The record does not match from entry ${result.first_bad_id}. Someone may have changed the database file.`));
  });
  fill(container, 
    pageHead('The record', 'Answer A6: every decision at every stage, who made it and when. Entries cannot be edited or deleted, and each one is chained to the one before, so tampering shows.', [verify]),
    verifyOut,
    el('div', { class: 'form-row', style: 'margin-bottom:.8rem' }, field('Stage', stage), field('About (type)', targetType), field('Number', targetId), apply),
    card(null, tableBox, el('div', { class: 'actions', style: 'margin-top:.6rem' }, more)),
    await modelCallsCard());
  await load();
}

function targetLink(r) {
  const text = `${r.target_type} ${r.target_id}`;
  if (r.target_type === 'story') return el('a', { href: `#/stories/${r.target_id}` }, text);
  if (r.target_type === 'event') return el('a', { href: `#/events/${r.target_id}` }, text);
  return text;
}

function details(obj) {
  const keys = Object.keys(obj || {});
  if (!keys.length) return '';
  const short = keys.slice(0, 3).map((k) => `${k}: ${typeof obj[k] === 'object' ? JSON.stringify(obj[k]).slice(0, 60) : String(obj[k]).slice(0, 60)}`).join(' · ');
  return el('details', {}, el('summary', { class: 'small' }, short), el('pre', {}, JSON.stringify(obj, null, 2)));
}

async function modelCallsCard() {
  const calls = await api('GET', '/model-calls?limit=50');
  return card('Model calls',
    el('p', { class: 'small muted' }, 'Every call to a model, with its model name, version, tokens and estimated cost. Open one to read the exact prompt and reply.'),
    table([
      { title: 'When', render: (c) => el('span', { class: 'small nowrap' }, fmtTime(c.created_at)) },
      { title: 'Task', render: (c) => c.task },
      { title: 'Model', render: (c) => el('div', {}, `${c.provider}/${c.model}`, c.model_version ? el('div', { class: 'small muted' }, c.model_version) : null,
        c.is_local ? badge('local', 'ok') : badge('API', 'info')) },
      { title: 'Tokens in/out', render: (c) => `${c.input_tokens ?? '—'} / ${c.output_tokens ?? '—'}` },
      { title: 'Cost', render: (c) => (c.is_local ? 'free' : fmtMoney(c.cost_usd)) },
      { title: 'Time', render: (c) => (c.duration_ms ? `${(c.duration_ms / 1000).toFixed(1)} s` : '') },
      { title: 'Result', render: (c) => (c.status === 'ok' ? badge('ok', 'ok') : el('span', {}, badge(c.status, 'danger'), el('div', { class: 'small' }, c.error || ''))) },
      { title: '', render: (c) => button('Open', async () => {
        const full = await attempt(() => api('GET', `/model-calls/${c.id}`));
        if (full) modal(`Model call ${c.id}`, el('div', {}, el('h3', {}, 'Prompt'), el('pre', {}, full.prompt_text || ''),
          el('h3', {}, 'Reply'), el('pre', {}, full.response_text || full.error || '')));
      }, { small: true }) },
    ], calls, { empty: 'No model calls yet.' }));
}
