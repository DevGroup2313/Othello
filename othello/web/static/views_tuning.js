// Threshold tuning (plan item M7): group a sample by hand, then test Othello's grouping against it.
import {
  api, attempt, badge, button, card, clear, confirmAction, el, field, fmtTime, notice, pageHead, pollJob, state, table, toast, fill,
} from './lib.js';

export async function tuningListView(main) {
  const sets = await api('GET', '/tuning');
  const name = el('input', { placeholder: 'November sample' });
  const size = el('input', { type: 'number', min: 20, max: 150, value: 60 });
  const form = el('form', { class: 'form-row' }, field('Name', name), field('Number of headlines', size, '20 to 150. About 50 to 100 works well.'),
    el('button', { type: 'submit', class: 'primary' }, 'Build a test set'));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const created = await attempt(() => api('POST', '/tuning', { name: name.value, size: Number(size.value) }), 'Test set built.');
    if (created) window.location.hash = `#/tuning/${created.id}`;
  });
  fill(main, 
    pageHead('Tuning', 'Plan item M7: check how well automatic grouping matches your own judgement, then choose the best threshold.'),
    card('How it works', el('ol', {},
      el('li', {}, 'Build a test set: Othello picks a sample of headlines, some from multi-article events and some at random.'),
      el('li', {}, 'Give each headline a short group name. Headlines about the same event get the same name.'),
      el('li', {}, 'Test thresholds: Othello groups the same sample at many thresholds and shows how often it agrees with you.'),
      el('li', {}, 'Apply the best threshold to your profile.'))),
    card('Test sets', table([
      { title: 'Name', render: (s) => el('a', { href: `#/tuning/${s.id}` }, s.name) },
      { title: 'Labelled', render: (s) => `${s.labelled} of ${s.items}` },
      { title: 'Created', render: (s) => `${fmtTime(s.created_at)} by ${s.created_by_name || '—'}` },
    ], sets, { empty: 'No test sets yet.' }), el('h3', { style: 'margin-top:1rem' }, 'Build a new test set'), form));
}

export async function tuningSetView(main, setId) {
  const container = el('div');
  fill(main, container);
  const reportBox = el('div');

  async function render() {
    const tset = await api('GET', `/tuning/${setId}`);
    const listId = `labels-${setId}`;
    const datalist = el('datalist', { id: listId }, tset.labels.map((l) => el('option', { value: l })));
    const counter = el('span', { class: 'small muted' });
    const updateCounter = () => {
      const labelled = container.querySelectorAll('input.group-label').length
        ? [...container.querySelectorAll('input.group-label')].filter((i) => i.value.trim()).length : 0;
      counter.textContent = `${labelled} of ${tset.items.length} labelled`;
    };
    const rows = table([
      { title: 'Headline', render: (i) => el('div', {}, el('div', { class: 'headline' }, i.headline_translated || i.headline),
        i.headline_translated ? el('div', { class: 'translation' }, i.headline) : null) },
      { title: 'Outlet', render: (i) => el('span', { class: 'small' }, i.outlet || '') },
      { title: 'Published', render: (i) => el('span', { class: 'small' }, fmtTime(i.published_at)) },
      { title: 'Group name', render: (i) => {
        const input = el('input', { class: 'group-label', value: i.group_label, list: listId, placeholder: 'e.g. harbour flood',
          'aria-label': `Group name for ${i.headline}` });
        input.addEventListener('change', async () => {
          await attempt(() => api('PUT', `/tuning/${setId}/labels/${i.item_id}`, { label: input.value }));
          if (input.value.trim() && ![...datalist.options].some((o) => o.value === input.value.trim())) datalist.append(el('option', { value: input.value.trim() }));
          updateCounter();
        });
        return input;
      } },
    ], tset.items);
    const test = button('Test thresholds', async () => {
      const job = await attempt(() => api('POST', '/jobs', { kind: 'tuning', set_id: setId }));
      if (!job) return;
      reportBox.replaceChildren(notice('info', 'Testing thresholds. With embeddings this can take a minute on a local model.'));
      const done = await pollJob(job.id).catch((err) => ({ status: 'failed', error: err.message }));
      if (done.status !== 'done') { reportBox.replaceChildren(notice('danger', done.error || 'The test failed.')); return; }
      reportBox.replaceChildren(reportView(done.progress.report));
    }, { kind: 'primary' });
    const remove = button('Delete this test set', async () => {
      if (!(await confirmAction('Delete this test set and its labels?', 'Delete'))) return;
      if (await attempt(() => api('DELETE', `/tuning/${setId}`), 'Deleted.')) window.location.hash = '#/tuning';
    }, { kind: 'danger', small: true });
    fill(container, 
      el('p', {}, el('a', { href: '#/tuning' }, '← All test sets')),
      pageHead(tset.name, 'Give headlines about the same event the same group name. Leave a headline blank to skip it.', [test, remove]),
      el('p', {}, counter), datalist, card(null, rows), reportBox);
    updateCounter();
  }
  await render();
}

function reportView(report) {
  const best = report.best || {};
  const isBest = (r) => best[r.method] && best[r.method].threshold === r.threshold;
  const profile = state.me.profile;
  const applyButtons = Object.entries(best).map(([method, row]) => button(
    `Use ${row.threshold} for ${method === 'embedding' ? 'embeddings' : 'word similarity'}`, async () => {
      if (profile.is_builtin) { toast('The active profile is a preset. Copy it on the Settings page, make the copy active, then apply.', 'error'); return; }
      await attempt(() => api('POST', '/tuning/apply', { profile_id: profile.id, method, value: row.threshold }),
        `Saved to “${profile.name}”.`);
    }, { kind: 'primary' }));
  return card('Results',
    el('p', {}, `${report.labelled} headlines in ${report.groups} groups; ${report.positive_pairs} pairs belong together.`),
    report.notes.map((n) => notice('warn', n)),
    el('p', { class: 'small muted' }, 'Precision: of the pairs Othello grouped, how many you also grouped. Recall: of the pairs you grouped, how many Othello found. ',
      'F1 balances the two. Current settings: embeddings ', String(report.current.embedding), ', word similarity ', String(report.current.tfidf), '.'),
    table([
      { title: 'Method', render: (r) => (r.method === 'embedding' ? `Embeddings (${report.embedding_model})` : 'Word similarity (TF-IDF)') },
      { title: 'Threshold', render: (r) => String(r.threshold) },
      { title: 'Groups found', render: (r) => String(r.groups_found) },
      { title: 'Precision', render: (r) => `${Math.round(r.precision * 100)}%` },
      { title: 'Recall', render: (r) => `${Math.round(r.recall * 100)}%` },
      { title: 'F1', render: (r) => el('span', {}, `${Math.round(r.f1 * 100)}%`, isBest(r) ? [' ', badge('best', 'ok')] : null) },
    ], report.results, { rowClass: (r) => (isBest(r) ? 'selected' : null) }),
    el('div', { class: 'actions', style: 'margin-top:.8rem' }, applyButtons));
}
