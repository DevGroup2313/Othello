// Settings: profiles (how each stage runs), and for admins: offline mode, model
// connections, API keys (encrypted, M2), spending cap (M8), backups (M9), users.
import {
  MODE_NAMES, api, attempt, badge, button, card, clear, confirmAction, el, field, fmtMoney, fmtTime, isAdmin, notice,
  modal, pageHead, select, state, table, fill,
} from './lib.js';
import { engineCard } from './views_engine.js';

const MODE_HELP = {
  collection: { auto: 'Fetch the profile’s sources when the pipeline runs.', manual: 'Fetch only when someone presses Run now, or import files.' },
  reading: { auto: 'Read added files with the picture and speech models chosen below.',
    manual: 'A person describes pictures and types what is said in videos. Text documents are still read automatically.' },
  dedup: { auto: 'Confirm copies automatically.', manual: 'List possible copies for a person to confirm.' },
  translation: { auto: 'Translate headlines with the translation model.', manual: 'A person types translations.', off: 'Keep the original headlines.' },
  entities: { manual: 'A person tags people, places and organisations (answer A5).', auto: 'A small model or an API tags them.' },
  clustering: { auto: 'Group articles into events automatically.', manual: 'A person groups articles into events.' },
  social: { auto: 'Rank posts against events automatically.', manual: 'A person attaches posts to events.' },
  drafting: { ai: 'A model writes a first draft from the citations and angle.', manual: 'A person writes every draft.' },
};
const STAGE_NAMES = { collection: 'Collect', reading: 'Read files', dedup: 'Find copies', translation: 'Translate', entities: 'Tag entities',
  clustering: 'Group into events', social: 'Rank social posts', drafting: 'Draft stories' };
const TASK_NAMES = { translate: 'Translation', entities: 'Entity tagging', embed: 'Embeddings (event grouping)', draft: 'Drafting',
  vision: 'Picture model (pictures and video frames)', transcribe: 'Speech model (speech in videos and audio)' };
const SUGGESTION_KEY = { embed: 'embed', vision: 'vision', transcribe: 'transcribe' };
const READER_NAMES = { text: 'Text reader', picture: 'Picture reader', video: 'Video and audio reader' };
const READER_HELP = {
  text: 'Read the documents you add: PDF, Word, plain text and saved web pages. Scanned PDFs without a text layer need a person.',
  picture: 'Describe the pictures you add with the picture model, and copy any text that can be seen in them.',
  video: 'Write down what is said with the speech model, and describe a few still frames with the picture model.',
};
const THRESHOLD_HELP = {
  near_dup_jaccard: ['Copy similarity', 'How alike two headlines must be (0.3 to 1) to count as copies.'],
  near_dup_window_days: ['Copy window (days)', 'How far back to look for copies.'],
  cluster_window_hours: ['Event window (hours)', 'Articles further apart than this are not grouped. The plan suggests 48.'],
  cluster_min_shared_entities: ['Shared entities needed', 'Entities an article must share with an event to be a candidate.'],
  cluster_min_shared_keywords: ['Shared words needed', 'Used when entities are missing.'],
  cluster_embed_threshold: ['Embedding threshold', 'Similarity needed to confirm a match with embeddings. Tune it on the Tuning page.'],
  cluster_tfidf_threshold: ['Word similarity threshold', 'Similarity needed to confirm a match without a model.'],
  cluster_keyword_df_max: ['Common word cut-off', 'Words in more than this share of headlines are ignored for grouping.'],
  social_window_hours: ['Social window (hours)', 'Posts further from the event than this are not matched.'],
  social_top_n: ['Posts kept per event', 'The plan suggests 30.'],
  social_min_score: ['Lowest post score', 'Posts scoring less are not listed.'],
  social_weight_entities: ['Weight: entities', ''], social_weight_words: ['Weight: words', ''], social_weight_time: ['Weight: time', ''],
};

export async function settingsView(main) {
  const container = el('div');
  fill(main, container);
  async function render() {
    const [profiles, settings] = await Promise.all([api('GET', '/profiles'), api('GET', '/settings')]);
    const parts = [pageHead('Settings', 'Profiles decide how each stage runs. Admins also manage the whole app here.'),
      profilesCard(profiles, render), await engineCard()];
    if (isAdmin()) {
      parts.push(offlineCard(settings), connectionsCard(settings), keysCard(settings, render), spendingCard(settings, render),
        await backupsCard(settings, render), feedLimitCard(settings), await usersCard(render));
    }
    parts.push(accountCard());
    fill(container, ...parts);
  }
  await render();
}

function profilesCard(profiles, render) {
  const activeId = state.me.profile.id;
  return card('Profiles', el('p', { class: 'small muted' }, 'Presets are read-only. Copy one to make your own version; each user has their own profiles.'),
    table([
      { title: 'Profile', render: (p) => el('div', {}, el('strong', {}, p.name), ' ', p.is_builtin ? badge('preset') : badge('yours', 'info'),
        p.id === activeId ? [' ', badge('active', 'ok')] : null, el('div', { class: 'small muted' }, p.description || '')) },
      { title: 'Stages', render: (p) => el('div', { class: 'small' }, Object.entries(p.settings.modes).map(([k, v]) => `${STAGE_NAMES[k]}: ${MODE_NAMES[v]}`).join(' · ')) },
      { title: '', render: (p) => el('div', { class: 'actions' },
        p.id !== activeId ? button('Use', async () => {
          if (await attempt(() => api('POST', `/profiles/${p.id}/activate`), `Now using “${p.name}”.`)) window.location.reload();
        }, { small: true, kind: 'primary' }) : null,
        button('Copy', async () => {
          const copy = await attempt(() => api('POST', '/profiles', { name: `${p.name} (my copy)`, base_profile_id: p.id }), 'Copied.');
          if (copy) window.location.hash = `#/profiles/${copy.id}`;
        }, { small: true }),
        !p.is_builtin ? el('a', { class: 'button small', href: `#/profiles/${p.id}` }, 'Edit') : el('a', { class: 'button small', href: `#/profiles/${p.id}` }, 'View'),
        !p.is_builtin ? button('Delete', async () => {
          if (!(await confirmAction(`Delete the profile “${p.name}”?`, 'Delete'))) return;
          if (await attempt(() => api('DELETE', `/profiles/${p.id}`), 'Deleted.')) render();
        }, { small: true, kind: 'danger' }) : null) },
    ], profiles));
}

export async function profileEditView(main, profileId) {
  const [profile, sources, status] = await Promise.all([api('GET', `/profiles/${profileId}`), api('GET', '/sources'),
    api('GET', '/models/status').catch(() => ({}))]);
  const s = JSON.parse(JSON.stringify(profile.settings));
  const readOnly = profile.is_builtin;
  const disabled = readOnly ? true : null;
  const name = el('input', { value: profile.name, disabled });
  const description = el('input', { value: profile.description || '', disabled, style: 'width:100%' });
  const language = select(state.options.languages.map((l) => ({ value: l.code, label: `${l.name} (${l.code})` })), s.working_language, { disabled });

  const modeFields = Object.entries(state.options.modes).map(([stage, choices]) => {
    const sel = select(choices.map((c) => ({ value: c, label: MODE_NAMES[c] })), s.modes[stage], { disabled });
    const help = el('span', { class: 'hint' }, MODE_HELP[stage][s.modes[stage]]);
    sel.addEventListener('change', () => { s.modes[stage] = sel.value; help.textContent = MODE_HELP[stage][sel.value]; });
    const label = el('label', { class: 'field' }, STAGE_NAMES[stage], sel, help);
    return label;
  });
  const checkpointFields = state.options.checkpoints.map((stage) => {
    const box = el('input', { type: 'checkbox', checked: s.checkpoints[stage], disabled });
    box.addEventListener('change', () => { s.checkpoints[stage] = box.checked; });
    return el('label', { class: 'inline' }, box, `After “${STAGE_NAMES[stage]}”`);
  });
  const autoAccept = ['clustering', 'social'].map((k) => {
    const box = el('input', { type: 'checkbox', checked: s.auto_accept[k], disabled });
    box.addEventListener('change', () => { s.auto_accept[k] = box.checked; });
    return el('label', { class: 'inline' }, box, k === 'clustering' ? 'Accept automatic article matches without review' : 'Accept automatic post matches without review');
  });

  const sourceAll = el('input', { type: 'radio', name: 'src', checked: s.sources.use_all, disabled });
  const sourceSome = el('input', { type: 'radio', name: 'src', checked: !s.sources.use_all, disabled });
  sourceAll.addEventListener('change', () => { s.sources.use_all = true; });
  sourceSome.addEventListener('change', () => { s.sources.use_all = false; });
  const sourceBoxes = sources.filter((x) => ['rss', 'gdelt'].includes(x.kind)).map((x) => {
    const box = el('input', { type: 'checkbox', checked: s.sources.source_ids.includes(x.id), disabled });
    box.addEventListener('change', () => {
      const ids = new Set(s.sources.source_ids);
      if (box.checked) ids.add(x.id); else ids.delete(x.id);
      s.sources.source_ids = [...ids];
    });
    return el('label', { class: 'inline' }, box, `${x.name} (${x.kind.toUpperCase()})`);
  });

  const modelFields = Object.keys(TASK_NAMES).map((task) => {
    const providers = state.options.task_providers[task].map((value) => ({ value, label: state.options.providers[value] || value }));
    const provider = select(providers, s.models[task].provider, { disabled });
    const listId = `models-${task}`;
    const model = el('input', { value: s.models[task].model, list: listId, disabled, placeholder: 'model name' });
    const datalist = el('datalist', { id: listId });
    const hint = el('span', { class: 'hint' });
    const refresh = () => {
      const p = provider.value;
      const sugg = state.options.suggestions[p] || {};
      const local = (status[p] && status[p].models) || [];
      const names = [...new Set([...(sugg[SUGGESTION_KEY[task] || 'chat'] || []), ...local])];
      datalist.replaceChildren(...names.map((n) => el('option', { value: n })));
      const st = status[p];
      hint.textContent = p === 'none' ? 'This step is done by hand.'
        : p === 'builtin' ? (st && st.available ? `Built-in engine, on this computer. Downloaded: ${(st.models || []).join(', ')}.`
          : `Built-in engine: ${(st && st.error) || 'not available'} Download its models in Settings, Built-in AI.`)
        : p === 'whisper_local' ? whisperHint(st, model.value.trim())
          : ['ollama', 'openai_compat'].includes(p) ? (st && st.available ? `Local. Installed: ${(st.models || []).slice(0, 6).join(', ') || 'none found'}` : `Local, but not reachable now${st && st.error ? `: ${st.error}` : ''}.`)
            : (st && st.available ? 'API: needs the internet; costs money.' : `API: ${(st && st.error) || 'not available'}`);
      model.disabled = readOnly || p === 'none';
    };
    provider.addEventListener('change', () => { s.models[task].provider = provider.value; if (provider.value === 'none') { model.value = ''; s.models[task].model = ''; } refresh(); });
    model.addEventListener('change', () => { s.models[task].model = model.value.trim(); refresh(); });
    refresh();
    return el('fieldset', {}, el('legend', {}, TASK_NAMES[task]), el('div', { class: 'form-row' }, field('Provider', provider), field('Model', model)), hint, datalist);
  });

  const readerFields = Object.entries(state.options.reader_types).map(([reader, types]) => {
    const conf = s.readers[reader];
    const on = el('input', { type: 'checkbox', checked: conf.enabled, disabled });
    on.addEventListener('change', () => { conf.enabled = on.checked; });
    const boxes = types.map((ext) => {
      const box = el('input', { type: 'checkbox', checked: conf.types.includes(ext), disabled, 'aria-label': `Read .${ext} files` });
      box.addEventListener('change', () => {
        const chosen = new Set(conf.types);
        if (box.checked) chosen.add(ext); else chosen.delete(ext);
        conf.types = types.filter((t) => chosen.has(t));
      });
      return el('label', { class: 'inline chip' }, box, `.${ext}`);
    });
    const extra = [];
    if (reader === 'text') {
      const pages = select([{ value: 'off', label: 'Off: use headlines, metadata and links only' },
        { value: 'on_request', label: 'When I ask: one article page at a time' }], conf.article_pages, { disabled });
      pages.addEventListener('change', () => { conf.article_pages = pages.value; });
      extra.push(field('Fetch article pages', pages, 'Off by default. When it is on, each article shows “Read the full article”, which fetches that page once (needs the internet).'));
    }
    if (reader === 'video') {
      const frames = el('input', { type: 'number', min: 0, max: 8, value: conf.frames, disabled });
      frames.addEventListener('change', () => { conf.frames = Number(frames.value); });
      const minutes = el('input', { type: 'number', min: 1, max: 600, value: conf.max_minutes, disabled });
      minutes.addEventListener('change', () => { conf.max_minutes = Number(minutes.value); });
      extra.push(field('Still frames to describe', frames, 'From 0 to 8. Each frame is one call to the picture model; 0 means speech only.'),
        field('Longest file (minutes)', minutes, 'Longer videos and recordings are not read.'));
    }
    return el('fieldset', {}, el('legend', {}, READER_NAMES[reader]),
      el('label', { class: 'inline' }, on, 'Use this reader'),
      el('p', { class: 'small muted' }, READER_HELP[reader]),
      el('div', { class: 'chips' }, boxes),
      extra.length ? el('div', { class: 'form-row' }, extra) : null);
  });

  const thresholdFields = Object.entries(THRESHOLD_HELP).map(([key, [label, help]]) => {
    const input = el('input', { type: 'number', step: 'any', value: s.thresholds[key], disabled });
    input.addEventListener('change', () => { s.thresholds[key] = Number(input.value); });
    return field(label, input, help);
  });
  const d = s.drafting;
  const words = el('input', { type: 'number', value: d.target_words, disabled });
  words.addEventListener('change', () => { d.target_words = Number(words.value); });
  const temp = el('input', { type: 'number', step: '0.1', value: d.temperature, disabled });
  temp.addEventListener('change', () => { d.temperature = Number(temp.value); });
  const style = el('textarea', { rows: 3, value: d.style_notes, disabled, placeholder: 'For example: short sentences, British spelling, no adjectives in headlines.' });
  style.addEventListener('change', () => { d.style_notes = style.value; });
  const autoEvents = el('input', { type: 'number', min: 0, max: 50, value: d.auto_draft_events, disabled });
  autoEvents.addEventListener('change', () => { d.auto_draft_events = Number(autoEvents.value); });
  const minItems = el('input', { type: 'number', min: 1, value: d.auto_draft_min_items, disabled });
  minItems.addEventListener('change', () => { d.auto_draft_min_items = Number(minItems.value); });

  const save = readOnly ? button('Copy this preset to edit it', async () => {
    const copy = await attempt(() => api('POST', '/profiles', { name: `${profile.name} (my copy)`, base_profile_id: profile.id }), 'Copied.');
    if (copy) window.location.hash = `#/profiles/${copy.id}`;
  }, { kind: 'primary' }) : button('Save profile', async () => {
    language.disabled = false;
    s.working_language = language.value;
    const saved = await attempt(() => api('PUT', `/profiles/${profileId}`, { name: name.value, description: description.value, settings: s }), 'Profile saved.');
    if (saved && saved.id === state.me.profile.id) state.me.profile = saved;
  }, { kind: 'primary' });
  language.addEventListener('change', () => { s.working_language = language.value; });

  fill(main, 
    el('p', {}, el('a', { href: '#/settings' }, '← Settings')),
    pageHead(readOnly ? `${profile.name} (preset)` : `Edit “${profile.name}”`, readOnly ? 'Presets cannot be changed. Copy it to make your own.' : 'Changes apply to the next run.', [save]),
    card('About', el('div', { class: 'form-grid' }, field('Name', name), field('Working language', language, 'Headlines are translated into this language, and drafts are written in it.')), field('Description', description)),
    card('How each stage runs', el('p', { class: 'small muted' }, 'Choose “By hand” for any stage to do it yourself in the interface, or automatic to let Othello do it.'),
      el('div', { class: 'form-grid' }, modeFields)),
    card('Pauses for review', el('p', { class: 'small muted' }, 'When the pipeline runs, it stops after these stages if something needs a person, and shows what to review.'),
      el('div', { class: 'stack' }, checkpointFields), el('h3', { style: 'margin-top:1rem' }, 'Automatic acceptance'), el('div', { class: 'stack' }, autoAccept)),
    card('Sources this profile collects from', el('div', { class: 'stack' }, el('label', { class: 'inline' }, sourceAll, 'All enabled feeds and searches'),
      el('label', { class: 'inline' }, sourceSome, 'Only these:'), el('div', { class: 'stack', style: 'padding-left:1.5rem' }, sourceBoxes.length ? sourceBoxes : el('span', { class: 'muted small' }, 'No feeds or searches yet.')))),
    card('Readers', el('p', { class: 'small muted' }, 'Choose which kinds of files this profile reads. Files are read from your computer only; ',
      'Othello keeps what was read and a fingerprint of the file, never a copy of the file itself.'), readerFields),
    card('Models', el('p', { class: 'small muted' }, 'Local models (Ollama or an OpenAI-compatible server on this computer) are the default. API models need the internet and an API key. Check model names against the provider’s current documentation.'),
      modelFields),
    card('Thresholds', el('div', { class: 'form-grid' }, thresholdFields)),
    card('Drafting', el('div', { class: 'form-grid' }, field('Target length (words)', words), field('Temperature (local models only)', temp, 'Lower is more literal. Claude API models ignore this.'),
      field('Automatic drafts per run', autoEvents, 'For entirely AI runs: how many of the largest events get a draft. 0 means none.'),
      field('Articles needed for an automatic draft', minItems)), field('House style notes', style)),
  );
}

function whisperHint(st, size) {
  if (!st) return 'Local speech model (faster-whisper).';
  if (!st.available) return `Local, but not ready: ${st.error}`;
  const have = st.models || [];
  if (size && have.includes(size)) return `Local. Downloaded: ${have.join(', ')}. Works offline.`;
  return `Local. The “${size || 'chosen'}” model is downloaded once, the first time a video is read; this needs the internet. `
    + `Downloaded so far: ${have.join(', ') || 'none'}.`;
}

function offlineCard(settings) {
  const on = settings.app.offline_mode;
  return card('Offline mode', el('p', {}, on ? 'Offline mode is on. Othello does not contact the internet. Local models and imports still work.'
    : 'Offline mode is off. Othello uses the internet only when sources are fetched or an API model is chosen.'),
  button(on ? 'Turn offline mode off' : 'Turn offline mode on', async () => {
    if (await attempt(() => api('PUT', '/settings/offline_mode', { value: !on }), on ? 'Internet allowed.' : 'Offline mode is on.')) window.location.reload();
  }, { kind: 'primary' }));
}

function connectionsCard(settings) {
  const c = settings.app.connections;
  const ollama = el('input', { value: c.ollama_url, style: 'min-width:18rem' });
  const compat = el('input', { value: c.openai_compat_url, style: 'min-width:18rem' });
  const out = el('div');
  return card('Local model connections', el('div', { class: 'form-row' },
    field('Ollama address', ollama, 'Default http://127.0.0.1:11434'),
    field('OpenAI-compatible server', compat, 'llama.cpp server, LM Studio or vLLM, for example http://127.0.0.1:8080/v1'),
    button('Save', () => attempt(() => api('PUT', '/settings/connections', { value: { ollama_url: ollama.value, openai_compat_url: compat.value } }), 'Saved.'))),
  button('Check connections', async () => {
    const st = await attempt(() => api('GET', '/models/status'));
    if (!st) return;
    out.replaceChildren(table([
      { title: 'Provider', render: (r) => state.options.providers[r.key] || r.key },
      { title: 'Status', render: (r) => (r.available ? badge('available', 'ok') : badge('not available', 'warn')) },
      { title: 'Details', render: (r) => el('span', { class: 'small' }, r.error || (r.models || []).join(', ') || '—') },
    ], Object.entries(st).map(([key, v]) => ({ key, ...v }))));
  }, { small: true }), out);
}

function keysCard(settings, render) {
  const rows = Object.entries(settings.keys).map(([provider, info]) => {
    const input = el('input', { type: 'password', autocomplete: 'off', placeholder: 'Paste a new key', 'aria-label': `API key for ${provider}` });
    return el('tr', {},
      el('td', {}, state.options.providers[provider] || provider),
      el('td', {}, info.source === 'settings' ? badge(`saved ${info.hint}`, 'ok') : info.source === 'environment' ? badge('from environment', 'info')
        : info.source === 'unreadable' ? badge('saved but unreadable', 'danger') : badge('not set')),
      el('td', {}, el('div', { class: 'actions' }, input,
        button('Save', async () => { if (await attempt(() => api('PUT', `/keys/${provider}`, { key: input.value }), 'Key saved and encrypted.')) render(); }, { small: true }),
        info.source === 'settings' || info.source === 'unreadable' ? button('Remove', async () => {
          if (await attempt(() => api('DELETE', `/keys/${provider}`), 'Key removed.')) render(); }, { small: true, kind: 'danger' }) : null)));
  });
  return card('API keys', el('p', { class: 'small muted' }, `Keys are encrypted before they are stored. The encryption key is the file secret.key in ${settings.data_dir}. `,
    'Keep a copy of that file with your backups; without it, saved keys must be typed again. Othello never shows a saved key, only its last four characters.'),
  el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', {}, 'Provider'), el('th', {}, 'Status'), el('th', {}, 'Change'))), el('tbody', {}, rows))));
}

function spendingCard(settings, render) {
  const sp = settings.app.spending;
  const summary = settings.spending;
  const cap = el('input', { type: 'number', min: 0, step: '1', value: sp.monthly_cap_usd });
  const block = el('input', { type: 'checkbox', checked: sp.block_at_cap });
  const prices = { ...sp.prices };
  const priceRows = el('tbody');
  const drawPrices = () => priceRows.replaceChildren(...Object.entries(prices).map(([key, [inp, out]]) => el('tr', {},
    el('td', {}, key), el('td', {}, `$${inp}`), el('td', {}, `$${out}`),
    el('td', {}, button('Remove', () => { delete prices[key]; drawPrices(); }, { small: true })))));
  drawPrices();
  const pKey = el('input', { placeholder: 'gemini/gemini-3.8-flash' });
  const pIn = el('input', { type: 'number', step: 'any', placeholder: 'input $ per 1M tokens' });
  const pOut = el('input', { type: 'number', step: 'any', placeholder: 'output $ per 1M tokens' });
  const pct = summary.monthly_cap_usd ? Math.min(100, Math.round((100 * summary.month_spend_usd) / summary.monthly_cap_usd)) : 0;
  return card('API spending',
    el('p', {}, `This month: ${fmtMoney(summary.month_spend_usd)}`, summary.monthly_cap_usd ? ` of ${fmtMoney(summary.monthly_cap_usd)} (${pct}%)` : ' (no cap)',
      summary.calls_with_unknown_price ? ` · ${summary.calls_with_unknown_price} call(s) had no known price` : ''),
    pct >= 80 ? notice('warn', 'Spending is close to the monthly cap.') : null,
    el('div', { class: 'form-row' }, field('Monthly cap in US dollars', cap, '0 means no cap. Local models are never limited.'),
      el('label', { class: 'inline' }, block, 'Stop API calls when the cap is reached')),
    el('h3', { style: 'margin-top:1rem' }, 'Extra prices'),
    el('p', { class: 'small muted' }, 'Claude prices are built in (Anthropic’s table as of 2026-11-03). Add Gemini, OpenAI or other prices from the provider’s pricing page.'),
    el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', {}, 'Provider/model'), el('th', {}, 'Input'), el('th', {}, 'Output'), el('th', {}, ''))), priceRows)),
    el('div', { class: 'form-row' }, field('Provider/model', pKey), field('Input', pIn), field('Output', pOut),
      button('Add price', () => { if (pKey.value.includes('/') && pIn.value && pOut.value) { prices[pKey.value.trim()] = [Number(pIn.value), Number(pOut.value)]; drawPrices(); } })),
    el('div', { class: 'actions', style: 'margin-top:.6rem' }, button('Save spending settings', async () => {
      if (await attempt(() => api('PUT', '/settings/spending', { value: { monthly_cap_usd: Number(cap.value), block_at_cap: block.checked, prices } }), 'Saved.')) render();
    }, { kind: 'primary' })));
}

async function backupsCard(settings, render) {
  const b = settings.app.backup;
  const list = await api('GET', '/backups');
  const enabled = el('input', { type: 'checkbox', checked: b.enabled });
  const hours = el('input', { type: 'number', min: 1, value: b.interval_hours });
  const keep = el('input', { type: 'number', min: 1, value: b.keep });
  return card('Backups', el('p', { class: 'small muted' }, `Backups are saved in ${settings.data_dir}/backups. Scheduled backups run while Othello is open. `,
    'To restore one, stop Othello and run: othello restore <file>.'),
  el('div', { class: 'form-row' }, el('label', { class: 'inline' }, enabled, 'Automatic backups'), field('Every (hours)', hours), field('Keep the newest', keep),
    button('Save', () => attempt(() => api('PUT', '/settings/backup', { value: { enabled: enabled.checked, interval_hours: Number(hours.value), keep: Number(keep.value) } }), 'Saved.')),
    button('Back up now', async () => { if (await attempt(() => api('POST', '/backups'), 'Backup written.')) render(); }, { kind: 'primary' })),
  table([
    { title: 'File', render: (r) => el('code', {}, r.file_name) },
    { title: 'Size', render: (r) => `${(r.size_bytes / 1024 / 1024).toFixed(2)} MB` },
    { title: 'Kind', render: (r) => (r.trigger === 'manual' ? `By hand (${r.username || ''})` : 'Scheduled') },
    { title: 'When', render: (r) => fmtTime(r.created_at) },
    { title: '', render: (r) => (r.exists ? '' : badge('file missing', 'danger')) },
  ], list.slice(0, 20), { empty: 'No backups yet.' }));
}

function feedLimitCard(settings) {
  const limit = el('input', { type: 'number', min: 1, value: settings.app.rss_feed_limit });
  return card('RSS feed limit', el('div', { class: 'form-row' }, field('Most RSS feeds', limit, 'The plan starts with 10 feeds.'),
    button('Save', () => attempt(() => api('PUT', '/settings/rss_feed_limit', { value: Number(limit.value) }), 'Saved.'))));
}

async function usersCard(render) {
  const users = await api('GET', '/users');
  const username = el('input', { autocomplete: 'off' });
  const display = el('input', {});
  const password = el('input', { type: 'password', autocomplete: 'new-password' });
  const role = select([{ value: 'editor', label: 'Editor' }, { value: 'admin', label: 'Admin' }], 'editor');
  const form = el('form', { class: 'form-row' }, field('User name', username), field('Name', display), field('Password', password, 'At least 8 characters.'),
    field('Role', role), el('button', { type: 'submit' }, 'Add user'));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (await attempt(() => api('POST', '/users', { username: username.value, display_name: display.value, password: password.value, role: role.value }), 'User added.')) render();
  });
  return card('Users', table([
    { title: 'User', render: (u) => el('div', {}, el('strong', {}, u.display_name), el('div', { class: 'small muted' }, u.username)) },
    { title: 'Role', render: (u) => u.role },
    { title: 'Status', render: (u) => (u.disabled ? badge('disabled', 'danger') : badge('active', 'ok')) },
    { title: '', render: (u) => el('div', { class: 'actions' },
      button(u.role === 'admin' ? 'Make editor' : 'Make admin', async () => {
        if (await attempt(() => api('PATCH', `/users/${u.id}`, { role: u.role === 'admin' ? 'editor' : 'admin' }), 'Saved.')) render(); }, { small: true }),
      button(u.disabled ? 'Enable' : 'Disable', async () => {
        if (await attempt(() => api('PATCH', `/users/${u.id}`, { disabled: !u.disabled }), 'Saved.')) render(); }, { small: true }),
      button('Set password', () => {
        const pw = el('input', { type: 'password', autocomplete: 'new-password', minlength: 8 });
        modal(`New password for ${u.username}`, field('Password', pw, 'At least 8 characters. They will need to sign in again.'), [
          { text: 'Cancel', onClick: () => true },
          { text: 'Set password', kind: 'primary', onClick: async () => Boolean(await attempt(() => api('PATCH', `/users/${u.id}`, { password: pw.value }), 'Password set.')) },
        ]);
      }, { small: true })) },
  ], users), el('h3', { style: 'margin-top:1rem' }, 'Add a user'), form);
}

function accountCard() {
  const old = el('input', { type: 'password', autocomplete: 'current-password' });
  const fresh = el('input', { type: 'password', autocomplete: 'new-password' });
  const form = el('form', { class: 'form-row' }, field('Current password', old), field('New password', fresh, 'At least 8 characters.'),
    el('button', { type: 'submit' }, 'Change password'));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (await attempt(() => api('POST', '/me/password', { old_password: old.value, new_password: fresh.value }), 'Password changed.')) form.reset();
  });
  return card('Your account', el('p', { class: 'small muted' }, `Signed in as ${state.me.user.username}.`), form);
}
