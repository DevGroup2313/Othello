// The pipeline page: every stage, its mode, what is waiting for a person,
// and the progress of the current run, including pauses for review.
import {
  MODE_NAMES, STATUS_NAMES, api, attempt, badge, button, card, clear, el, every, fmtMoney, fmtTime, notice,
  pageHead, state, table, fill,
} from './lib.js';
import { engineNotice } from './views_engine.js';

const QUEUE_LINKS = {
  collection: ['#/sources', 'Sources and imports'],
  reading: ['#/items?view=files', 'Files and readers'],
  dedup: ['#/items?view=duplicate_suggestions', 'Confirm copies'],
  translation: ['#/items?view=needs_translation', 'Translate by hand'],
  entities: ['#/items?view=needs_entities', 'Tag entities'],
  clustering: ['#/events', 'Review events'],
  social: ['#/events', 'Review social posts'],
  drafting: ['#/stories', 'Open stories'],
};

function countLines(stage) {
  const c = stage.counts;
  switch (stage.key) {
    case 'collection': {
      const last = c.last_run;
      return [`${c.sources} enabled feeds and searches`, `${c.items} items collected`,
        last ? `Last run: ${fmtTime(last.started_at)} (${last.status})` : 'Not run yet'];
    }
    case 'reading': return [`${c.pending} files not read yet`, `${c.waiting} waiting for a person, ${c.failed} could not be read`,
      `${c.done} read`];
    case 'dedup': return [`${c.unchecked} not checked yet`, `${c.suggestions} copies waiting for a person`, `${c.copies} copies found`];
    case 'translation': return [`${c.waiting} waiting`, `${c.failed} failed`, `${c.done} translated`];
    case 'entities': return [`${c.waiting} waiting`, `${c.failed} failed`, `${c.done} tagged`];
    case 'clustering': return [`${c.unassigned} articles not in an event`, `${c.events} open events, ${c.needs_review} need review`,
      `${c.candidates} matches waiting for review`];
    case 'social': return [`${c.posts} posts imported`, `${c.candidates} candidates to review, ${c.accepted} accepted`,
      `${c.private_accounts} by private people (flagged)`];
    case 'drafting': return [`${c.stories} stories`, `${c.needs_check} drafts waiting for a person to check`, `${c.checked} checked`];
    default: return [];
  }
}

function modeBadge(mode) {
  const kind = mode === 'manual' ? 'purple' : mode === 'off' ? '' : 'info';
  return badge(MODE_NAMES[mode] || mode, kind);
}

const ICONS = { done: '✓', running: '→', waiting_review: '‖', failed: '✕', pending: '·', skipped: '–' };

function jobTitle(job, stages) {
  const names = Object.fromEntries(stages.map((s) => [s.key, s.name]));
  if (job.kind === 'pipeline') return job.params.trigger === 'schedule' ? 'Scheduled pipeline run' : 'Full pipeline run';
  if (job.kind === 'stage') return `Stage: ${names[job.params.stage] || job.params.stage}`;
  if (job.kind === 'collect') return job.params.source_ids ? 'Fetching one source' : 'Collection';
  if (job.kind === 'draft') return `AI draft for story ${job.params.story_id}`;
  if (job.kind === 'tuning') return 'Threshold test';
  return job.kind;
}

export function jobCard(job, stages, onChange) {
  const names = Object.fromEntries(stages.map((s) => [s.key, s.name]));
  const progress = job.progress || {};
  const order = job.kind === 'pipeline' ? stages.map((s) => s.key) : Object.keys(progress.stages || {});
  const rows = order.map((key) => {
    const st = (progress.stages || {})[key] || { status: 'pending' };
    const pct = st.total ? Math.round((100 * (st.done || 0)) / st.total) : null;
    return el('li', {},
      el('span', { class: `icon ${st.status}`, 'aria-label': STATUS_NAMES[st.status] || st.status }, ICONS[st.status] || '·'),
      el('strong', {}, names[key] || key),
      el('span', { class: 'msg' }, st.message || STATUS_NAMES[st.status] || '',
        st.status === 'running' && pct !== null ? el('div', { class: 'progress' }, el('span', { style: `width:${pct}%` })) : null));
  });
  const actions = [];
  if (job.status === 'waiting_review') {
    const paused = progress.paused_after;
    if (paused && QUEUE_LINKS[paused]) actions.push(el('a', { class: 'button', href: QUEUE_LINKS[paused][0] }, QUEUE_LINKS[paused][1]));
    actions.push(button('Continue the run', async () => {
      if (await attempt(() => api('POST', `/jobs/${job.id}/continue`), 'Continuing.')) onChange();
    }, { kind: 'primary' }));
  }
  if (['queued', 'running', 'waiting_review'].includes(job.status)) {
    actions.push(button('Cancel', async () => {
      if (await attempt(() => api('POST', `/jobs/${job.id}/cancel`), 'Cancelling.')) onChange();
    }, { kind: 'danger' }));
  }
  const kind = job.status === 'failed' ? 'danger' : job.status === 'waiting_review' ? 'warn' : job.status === 'done' ? 'ok' : 'info';
  return el('section', { class: `card job ${job.status}` },
    el('div', { class: 'card-head' },
      el('h2', {}, jobTitle(job, stages), ' ', badge(STATUS_NAMES[job.status] || job.status, kind)),
      el('div', { class: 'actions' }, actions)),
    job.message ? el('p', {}, job.message) : null,
    job.error ? notice('danger', job.error) : null,
    rows.length ? el('ul', { class: 'job-stages' }, rows) : null,
    el('p', { class: 'small muted' }, `Started by ${job.username || 'the scheduler'} · ${fmtTime(job.created_at)}`));
}

export async function pipelineView(main) {
  const container = el('div');
  fill(main, container);
  let modelsNotice = null;

  async function render() {
    const [data, runs] = await Promise.all([api('GET', '/pipeline'), api('GET', '/runs?limit=8')]);
    if (!modelsNotice) modelsNotice = await engineNotice();
    const stages = data.stages;
    const active = data.jobs;
    const runAll = button('Run the whole pipeline', async () => {
      if (await attempt(() => api('POST', '/jobs', { kind: 'pipeline' }), 'The pipeline has started.')) render();
    }, { kind: 'primary', disabled: active.some((j) => ['pipeline', 'stage'].includes(j.kind)) });
    const stageCards = stages.map((stage, index) => {
      const [href, text] = QUEUE_LINKS[stage.key] || ['#/pipeline', 'Pipeline'];
      const runOne = button('Run this stage', async () => {
        if (await attempt(() => api('POST', '/jobs', { kind: 'stage', stage: stage.key }), `${stage.name}: started.`)) render();
      }, { small: true, disabled: active.some((j) => ['pipeline', 'stage'].includes(j.kind)) });
      return el('article', { class: 'stage' },
        el('div', { class: 'stage-top' }, el('span', { class: 'stage-num' }, `${index + 1} · ${stage.plan}`), modeBadge(stage.mode)),
        el('h3', {}, stage.name),
        el('ul', {}, countLines(stage).map((line) => el('li', {}, line))),
        stage.checkpoint ? el('div', {}, badge('Pauses for review', 'warn')) : null,
        el('div', { class: 'actions' }, runOne, el('a', { class: 'button small', href }, text)));
    });
    fill(container, 
      pageHead('Pipeline', `Profile: ${data.profile.name}${data.profile.is_builtin ? ' (preset)' : ''}. Every stage runs by hand or automatically, as the profile says.`,
        [runAll, el('a', { class: 'button', href: '#/settings' }, 'Change profile')]),
      data.offline ? notice('warn', 'Offline mode is on. Sources are not fetched and API models are not used. ',
        'Imports and local models still work.') : null,
      modelsNotice,
      ...active.map((job) => jobCard(job, stages, render)),
      !active.length && lastPipelineJob(data.recent_jobs) ? lastRun(lastPipelineJob(data.recent_jobs), stages, render) : null,
      el('div', { class: 'stages' }, stageCards),
      el('div', { style: 'height:1rem' }),
      card('Recent runs', table([
        { title: 'Run', render: (r) => `${r.kind} #${r.id}` },
        { title: 'Started', render: (r) => fmtTime(r.started_at) },
        { title: 'By', render: (r) => r.username || r.trigger },
        { title: 'Result', render: (r) => badge(r.status, r.status === 'ok' ? 'ok' : r.status === 'failed' ? 'danger' : 'warn') },
        { title: 'Details', render: (r) => runSummary(r) },
      ], runs, { empty: 'No runs yet. Add a source or import a file, then run the pipeline.' })),
      spendingNote(),
    );
  }

  function spendingNote() {
    const s = state.me && state.me.spending;
    if (!s) return null;
    const cap = s.monthly_cap_usd ? ` of a ${fmtMoney(s.monthly_cap_usd)} monthly cap` : ' (no cap set)';
    return el('p', { class: 'small muted' }, `API spending this month: ${fmtMoney(s.month_spend_usd)}${cap}. Local models cost nothing.`);
  }

  await render();
  every(2500, async () => {
    const jobs = await api('GET', '/jobs?active=true').catch(() => []);
    if (jobs.length || container.querySelector('.job')) render().catch(() => {});
  });
}

function lastPipelineJob(jobs) {
  return jobs.find((j) => ['pipeline', 'stage', 'collect'].includes(j.kind)) || null;
}

function lastRun(job, stages, render) {
  const box = el('details', { class: 'card' }, el('summary', {},
    el('strong', {}, 'Last run: '), `${job.message || STATUS_NAMES[job.status] || job.status} `,
    el('span', { class: 'small muted' }, `(${fmtTime(job.finished_at || job.created_at)})`)), jobCard(job, stages, render));
  return box;
}

function runSummary(run) {
  const s = run.stats || {};
  const parts = [];
  if (s.fetched !== undefined) parts.push(`${s.new || 0} new of ${s.fetched} fetched`);
  if (s.rows !== undefined) parts.push(`${s.new || 0} new of ${s.rows} rows`);
  if (s.duplicates) parts.push(`${s.duplicates} already known`);
  if ((run.errors || []).length) parts.push(`${run.errors.length} problem(s): ${run.errors[0].error}`);
  return parts.join(' · ') || '—';
}
