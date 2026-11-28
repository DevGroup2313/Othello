// Sources: RSS feeds, GDELT searches, imports, outlets (owner groups) and schedules.
import {
  api, attempt, badge, button, card, cardWithActions, clear, confirmAction, downloadText, el, field, fmtTime,
  notice, pageHead, readFileText, readableTypes, safeLink, select, state, table, toIsoFromLocal, fill, uploadFile,
} from './lib.js';

const TIMESPANS = [['15min', 'Last 15 minutes'], ['1h', 'Last hour'], ['6h', 'Last 6 hours'], ['12h', 'Last 12 hours'],
  ['1d', 'Last day'], ['3d', 'Last 3 days'], ['1w', 'Last week']].map(([value, label]) => ({ value, label }));
const ARTICLE_TEMPLATE = 'url,headline,published_at,outlet,language,author\nhttps://example.org/story,Example headline,2026-11-27T08:00:00Z,Example News,en,\n';
const SOCIAL_TEMPLATE = 'platform,post_url,account_handle,posted_at,caption,transcript,language,public_figure\n' +
  'tiktok,https://www.tiktok.com/@someone/video/123,@someone,2026-11-27T08:40:00Z,Caption text,Optional transcript,en,no\n';

function languageSelect(value) {
  const opts = [{ value: '', label: 'Not set' }, ...state.options.languages.map((l) => ({ value: l.code, label: `${l.name} (${l.code})` }))];
  return select(opts, value || '');
}

export async function sourcesView(main) {
  const container = el('div');
  fill(main, container);

  async function render() {
    const [sources, outlets, schedules, settings] = await Promise.all([
      api('GET', '/sources'), api('GET', '/outlets'), api('GET', '/schedules'), api('GET', '/settings')]);
    const rss = sources.filter((s) => s.kind === 'rss');
    const gdelt = sources.filter((s) => s.kind === 'gdelt');
    fill(container, 
      pageHead('Sources', 'Where Othello collects from. All sources are optional: you can work from imports alone.'),
      state.me.offline ? notice('warn', 'Offline mode is on, so feeds and searches are not fetched. Imports still work.') : null,
      feedsCard(rss, settings.app.rss_feed_limit, render),
      gdeltCard(gdelt, render),
      filesCard(),
      el('div', { class: 'grid grid-2' }, importArticlesCard(render), importSocialCard(render)),
      outletsCard(outlets, render),
      schedulesCard(schedules, render),
    );
  }
  await render();
}

function runButton(source) {
  return button('Run now', () => attempt(() => api('POST', `/sources/${source.id}/run`),
    `Fetching ${source.name}. Progress shows on the Pipeline page.`), { small: true });
}

function toggleButton(source, render) {
  return button(source.enabled ? 'Turn off' : 'Turn on', async () => {
    if (await attempt(() => api('PUT', `/sources/${source.id}`, { enabled: !source.enabled }))) render();
  }, { small: true });
}

function deleteButton(source, render) {
  return button('Delete', async () => {
    if (!(await confirmAction(`Delete "${source.name}"? Items already collected are kept.`, 'Delete'))) return;
    if (await attempt(() => api('DELETE', `/sources/${source.id}`), 'Source deleted.')) render();
  }, { small: true, kind: 'danger' });
}

function feedsCard(rss, limit, render) {
  const name = el('input', { placeholder: 'Harbour Gazette' });
  const url = el('input', { type: 'url', placeholder: 'https://example.org/rss.xml' });
  const lang = languageSelect('');
  const region = el('input', { placeholder: 'for example Hampshire' });
  const owner = el('input', { placeholder: 'for example Coast Media Group' });
  const add = el('form', { class: 'form-row' },
    field('Name', name), field('Feed address', url), field('Language', lang), field('Region', region),
    field('Owner group', owner, 'Outlets with the same owner count as one source.'),
    el('button', { type: 'submit', class: 'primary' }, 'Add feed'));
  add.addEventListener('submit', async (event) => {
    event.preventDefault();
    const ok = await attempt(() => api('POST', '/sources', { kind: 'rss', name: name.value, url: url.value, language: lang.value,
      region: region.value, owner_group: owner.value }), 'Feed added.');
    if (ok) render();
  });
  return cardWithActions(`RSS feeds (${rss.length} of ${limit})`, [],
    table([
      { title: 'Feed', render: (s) => el('div', {}, el('strong', {}, s.name), el('div', { class: 'small' }, safeLink(s.url, s.url))) },
      { title: 'Language', render: (s) => s.language || '—' },
      { title: 'Owner group', render: (s) => s.owner_group || '—' },
      { title: 'Items', render: (s) => String(s.item_count) },
      { title: 'Last result', render: (s) => el('span', { class: 'small' }, s.last_status ? `${fmtTime(s.last_run_at)}: ${s.last_status}` : 'Not fetched yet') },
      { title: '', render: (s) => el('div', { class: 'actions' }, s.enabled ? runButton(s) : badge('Off'), toggleButton(s, render), deleteButton(s, render)) },
    ], rss, { empty: 'No feeds yet.' }),
    el('h3', { style: 'margin-top:1rem' }, 'Add a feed'), add);
}

function gdeltCard(gdelt, render) {
  const name = el('input', { placeholder: 'Floods in Kenya' });
  const keywords = el('input', { placeholder: 'flood OR flooding' });
  const country = el('input', { placeholder: 'kenya' });
  const language = el('input', { placeholder: 'english' });
  const domain = el('input', { placeholder: 'optional, for example bbc.co.uk' });
  const timespan = select(TIMESPANS, '1d');
  const maxRecords = el('input', { type: 'number', min: 1, max: 250, value: 75 });
  const add = el('form', { class: 'form-grid' },
    field('Name', name), field('Keywords', keywords, 'GDELT search words; quotes and OR work.'),
    field('Country', country, 'Name without spaces (unitedkingdom) or a 2-letter FIPS code.'),
    field('Source language', language, 'English name, for example spanish.'), field('Domain', domain),
    field('Time span', timespan), field('Most results', maxRecords, 'Up to 250 per search.'),
    el('div', { class: 'actions' }, el('button', { type: 'submit', class: 'primary' }, 'Add search')));
  add.addEventListener('submit', async (event) => {
    event.preventDefault();
    const ok = await attempt(() => api('POST', '/sources', { kind: 'gdelt', name: name.value, config: {
      keywords: keywords.value, country: country.value, language: language.value, domain: domain.value,
      timespan: timespan.value, max_records: Number(maxRecords.value) } }), 'Search added.');
    if (ok) render();
  });
  return card('GDELT searches',
    el('p', { class: 'small muted' }, 'GDELT covers news worldwide. Filter by place, language or keywords so the volume stays manageable. ',
      'GDELT asks for at most one request every 5 seconds; Othello waits between searches. Its times are the moment GDELT first saw ',
      'an article, so they are marked as approximate.'),
    table([
      { title: 'Search', render: (s) => el('strong', {}, s.name) },
      { title: 'Filters', render: (s) => el('span', { class: 'small' }, ['keywords', 'country', 'language', 'domain']
        .filter((k) => s.config[k]).map((k) => `${k}: ${s.config[k]}`).join(' · ')) },
      { title: 'Window', render: (s) => `${s.config.timespan || '1d'}, up to ${s.config.max_records || 75}` },
      { title: 'Last result', render: (s) => el('span', { class: 'small' }, s.last_status ? `${fmtTime(s.last_run_at)}: ${s.last_status}` : 'Not fetched yet') },
      { title: '', render: (s) => el('div', { class: 'actions' }, s.enabled ? runButton(s) : badge('Off'), toggleButton(s, render), deleteButton(s, render)) },
    ], gdelt, { empty: 'No GDELT searches yet.' }),
    el('h3', { style: 'margin-top:1rem' }, 'Add a search'), add);
}

const READER_LABELS = { text: 'Documents', picture: 'Pictures', video: 'Videos and audio' };

function readNowButton() {
  return button('Read them now', () => attempt(() => api('POST', '/jobs', { kind: 'stage', stage: 'reading' }),
    'Reading has started. Progress shows on the Pipeline page.'), { small: true, kind: 'primary' });
}

function filesCard() {
  const types = readableTypes();
  const all = Object.values(types).flat();
  const input = el('input', { type: 'file', multiple: true, accept: all.map((t) => `.${t}`).join(','), 'aria-label': 'Files to add' });
  const out = el('div', { class: 'stack' });
  const add = button('Add these files', async () => {
    const files = [...(input.files || [])];
    if (!files.length) { fill(out, notice('warn', 'Choose one or more files first.')); return; }
    let added = 0; let known = 0;
    const problems = [];
    for (const [index, file] of files.entries()) {
      fill(out, notice('info', `Adding ${index + 1} of ${files.length}: ${file.name}`));
      try {
        const result = await uploadFile(file);
        if (result.duplicate) known += 1; else added += 1;
      } catch (err) {
        problems.push(`${file.name}: ${err.message}`);
      }
    }
    input.value = '';
    fill(out, notice(problems.length ? 'warn' : 'ok', `${added} added, ${known} already added, ${problems.length} not added.`,
      problems.length ? el('ul', { class: 'small' }, problems.slice(0, 20).map((p) => el('li', {}, p))) : null),
    added ? el('div', { class: 'actions' }, readNowButton(), el('a', { class: 'button small', href: '#/items?view=files' }, 'See files and readers')) : null);
  }, { kind: 'primary' });

  const folder = el('input', { placeholder: 'for example /Users/me/Documents/flood-evidence', style: 'min-width:20rem;flex:1 1 20rem', 'aria-label': 'Folder on this computer' });
  const deep = el('input', { type: 'checkbox', checked: true });
  const folderOut = el('div', { class: 'stack' });
  const addFolder = button('Add this folder', async () => {
    if (!folder.value.trim()) { fill(folderOut, notice('warn', 'Type the folder’s full path first.')); return; }
    const r = await attempt(() => api('POST', '/files/folder', { path: folder.value.trim(), recursive: deep.checked }));
    if (!r) return;
    fill(folderOut, notice(r.errors.length || r.stopped_early ? 'warn' : 'ok',
      `${r.found} readable files found: ${r.added} added, ${r.already_added} already added, ${r.errors.length} not added.`,
      r.stopped_early ? ' The folder is very large, so Othello stopped early; add smaller folders.' : '',
      r.errors.length ? el('ul', { class: 'small' }, r.errors.slice(0, 20).map((e) => el('li', {}, e))) : null),
    r.added ? el('div', { class: 'actions' }, readNowButton()) : null);
  });

  return card('Add files: documents, pictures and videos',
    el('p', { class: 'small muted' }, 'Add files from this computer for the readers in Stage 2. Othello keeps only what was read and a ',
      'fingerprint of each file. Uploaded files are deleted once they have been read; files in a folder you add are read where they are ',
      'and never changed. Nothing is downloaded from social media platforms.'),
    all.length ? el('p', { class: 'small' }, 'Your profile reads: ', Object.entries(types).map(([key, list]) => `${READER_LABELS[key]} (${list.join(', ')})`).join(' · '), '. ',
      el('a', { href: `#/profiles/${state.me.profile.id}` }, 'Change the file types'))
      : notice('warn', 'Every reader is turned off in your profile, so no files can be added. Turn readers on in Settings.'),
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'stack' }, el('h3', {}, 'Upload files'), input, el('div', { class: 'actions' }, add), out),
      el('div', { class: 'stack' }, el('h3', {}, 'Or read a folder in place'),
        el('div', { class: 'form-row' }, folder, state.me.desktop ? button('Choose a folder…', async () => {
          const r = await attempt(() => api('POST', '/desktop/choose-folder'));
          if (r && r.path) folder.value = r.path;
        }, { small: true }) : null), el('label', { class: 'inline' }, deep, 'Include folders inside it'),
        el('div', { class: 'actions' }, addFolder),
        el('p', { class: 'small muted' }, 'Hidden files are left out. At most 1000 files are added at a time.'), folderOut)));
}

function importResult(result) {
  const lines = [`${result.new} new, ${result.duplicates} already known, ${result.rejected} not imported.`];
  const box = el('div', { class: `notice ${result.rejected ? 'warn' : 'ok'}` }, lines);
  if (result.errors && result.errors.length) {
    box.append(el('ul', { class: 'small' }, result.errors.slice(0, 20).map((e) => el('li', {}, e.row ? `Row ${e.row}: ${e.error}` : e.error))));
  }
  return box;
}

function csvImporter(kind, render, template) {
  const file = el('input', { type: 'file', accept: '.csv,text/csv' });
  const text = el('textarea', { placeholder: 'Or paste CSV text here', rows: 4 });
  const out = el('div');
  const go = button('Import', async () => {
    let csv = text.value;
    if (file.files && file.files[0]) csv = await readFileText(file.files[0]);
    if (!csv.trim()) { out.replaceChildren(notice('warn', 'Choose a file or paste CSV text first.')); return; }
    const result = await attempt(() => api('POST', `/import/${kind}`, { csv }));
    if (result) out.replaceChildren(importResult(result));
  }, { kind: 'primary' });
  return el('div', { class: 'stack' }, field('CSV file', file), text,
    el('div', { class: 'actions' }, go, button('Download a template', () => downloadText(`othello-${kind}-template.csv`, template, 'text/csv'), { small: true })),
    out);
}

function importArticlesCard(render) {
  const url = el('input', { type: 'url', placeholder: 'https://…' });
  const headline = el('input', {});
  const when = el('input', { type: 'datetime-local' });
  const outlet = el('input', {});
  const lang = languageSelect('');
  const form = el('form', { class: 'stack' }, field('Link', url), field('Headline', headline),
    el('div', { class: 'form-row' }, field('Published', when), field('Outlet', outlet), field('Language', lang)),
    el('div', { class: 'actions' }, el('button', { type: 'submit' }, 'Add article')));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const result = await attempt(() => api('POST', '/import/article', { rows: [{ url: url.value, headline: headline.value,
      published_at: toIsoFromLocal(when.value), outlet: outlet.value, language: lang.value }] }));
    if (result) { form.reset(); form.after(importResult(result)); }
  });
  return card('Import articles', el('p', { class: 'small muted' }, 'Works offline. Columns: url, headline, published_at, outlet, language, author.'),
    csvImporter('article', render, ARTICLE_TEMPLATE), el('h3', { style: 'margin-top:1rem' }, 'Or add one article'), form);
}

function importSocialCard(render) {
  const platform = select(['tiktok', 'x', 'instagram', 'facebook', 'youtube', 'threads', 'bluesky', 'telegram', 'other'], 'tiktok');
  const url = el('input', { type: 'url', placeholder: 'Link to the post' });
  const handle = el('input', { placeholder: '@account' });
  const when = el('input', { type: 'datetime-local' });
  const caption = el('textarea', { rows: 2 });
  const transcript = el('textarea', { rows: 3, placeholder: 'Optional. Paste what is said in the video so it can be matched.' });
  const publicFigure = select([{ value: '', label: 'Not sure' }, { value: 'yes', label: 'Public figure' }, { value: 'no', label: 'Private person' }], '');
  const lang = languageSelect('');
  const form = el('form', { class: 'stack' },
    el('div', { class: 'form-row' }, field('Platform', platform), field('Account', handle), field('Posted', when)),
    field('Link', url), field('Caption', caption), field('Transcript', transcript, 'Used for matching only (plan item M5).'),
    el('div', { class: 'form-row' }, field('Account type', publicFigure, 'Private people are flagged when cited (M6).'), field('Language', lang)),
    el('div', { class: 'actions' }, el('button', { type: 'submit' }, 'Add post')));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const result = await attempt(() => api('POST', '/import/social', { rows: [{ platform: platform.value, post_url: url.value,
      account_handle: handle.value, posted_at: toIsoFromLocal(when.value), caption: caption.value, transcript: transcript.value,
      public_figure: publicFigure.value, language: lang.value }] }));
    if (result) { form.reset(); form.after(importResult(result)); }
  });
  return card('Import social media posts',
    el('p', { class: 'small muted' }, 'Posts are added by hand. Othello keeps the link and the text you enter; it never downloads videos or images.'),
    csvImporter('social', render, SOCIAL_TEMPLATE), el('h3', { style: 'margin-top:1rem' }, 'Or add one post'), form);
}

function outletsCard(outlets, render) {
  return card('Outlets and owner groups',
    el('p', { class: 'small muted' }, 'When Othello suggests "≥2 independent sources", outlets in the same owner group count as one, ',
      'and copies of the same story count once (plan item M3). Set owner groups here.'),
    table([
      { title: 'Outlet', render: (o) => el('div', {}, el('strong', {}, o.name || o.domain), el('div', { class: 'small muted' }, o.domain)) },
      { title: 'Items', render: (o) => String(o.items) },
      { title: 'Owner group', render: (o) => {
        const input = el('input', { value: o.owner_group || '', placeholder: 'Independent', 'aria-label': `Owner group for ${o.domain}` });
        input.addEventListener('change', () => attempt(() => api('PUT', `/outlets/${o.id}`, { owner_group: input.value }), 'Owner group saved.'));
        return input;
      } },
      { title: 'Wire service', render: (o) => {
        const box = el('input', { type: 'checkbox', checked: Boolean(o.is_wire), 'aria-label': `${o.domain} is a wire service` });
        box.addEventListener('change', () => attempt(() => api('PUT', `/outlets/${o.id}`, { is_wire: box.checked }), 'Saved.'));
        return box;
      } },
    ], outlets, { empty: 'Outlets appear here once items are collected.' }));
}

function schedulesCard(schedules, render) {
  const name = el('input', { placeholder: 'Morning collection' });
  const kind = select([{ value: 'collect', label: 'Collect only' }, { value: 'pipeline', label: 'Whole pipeline' }], 'collect');
  const every = el('input', { type: 'number', min: 15, value: 60 });
  const form = el('form', { class: 'form-row' }, field('Name', name), field('What to run', kind), field('Every (minutes)', every, 'At least 15.'),
    el('button', { type: 'submit' }, 'Add schedule'));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (await attempt(() => api('POST', '/schedules', { name: name.value, kind: kind.value, interval_minutes: Number(every.value) }), 'Schedule added.')) render();
  });
  return card('Schedules',
    el('p', { class: 'small muted' }, 'Schedules run while Othello is open on this computer, with the profile that is active when you add them.'),
    table([
      { title: 'Name', render: (s) => s.name },
      { title: 'Runs', render: (s) => `${s.kind === 'pipeline' ? 'Whole pipeline' : 'Collection'} every ${s.interval_minutes} min` },
      { title: 'Profile', render: (s) => s.profile_name || '—' },
      { title: 'Next run', render: (s) => (s.enabled ? fmtTime(s.next_run_at) : 'Paused') },
      { title: '', render: (s) => el('div', { class: 'actions' },
        button(s.enabled ? 'Pause' : 'Resume', async () => { if (await attempt(() => api('PUT', `/schedules/${s.id}`, { enabled: !s.enabled }))) render(); }, { small: true }),
        button('Delete', async () => { if (await attempt(() => api('DELETE', `/schedules/${s.id}`), 'Schedule deleted.')) render(); }, { small: true, kind: 'danger' })) },
    ], schedules, { empty: 'No schedules. Use “Run now” or the Pipeline page instead.' }),
    el('h3', { style: 'margin-top:1rem' }, 'Add a schedule'), form);
}
