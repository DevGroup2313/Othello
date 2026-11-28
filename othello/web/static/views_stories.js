// Stories: the Stage 5 workbench. Citations and labels, the angle (typed or
// dictated with Handy), AI or hand-written drafts, the citation check, versions
// and export. Every result is a draft until, and even after, a person checks it.
import {
  STORY_STATUS, api, attempt, badge, button, card, cardWithActions, clear, confirmAction, el, field, fmtTime, isAdmin,
  labelName, modal, notice, downloadText, pageHead, pollJob, safeLink, select, state, table, toast, fill,
} from './lib.js';

export async function storiesView(main) {
  const container = el('div');
  fill(main, container);
  let everyone = false;
  async function render() {
    const list = await api('GET', `/stories${everyone ? '?everyone=true' : ''}`);
    const toggle = el('input', { type: 'checkbox', checked: everyone });
    toggle.addEventListener('change', () => { everyone = toggle.checked; render(); });
    fill(container, 
      pageHead('Stories', 'Stage 5. Start a story from an event; each story is yours and stays a draft for a person to check.'),
      isAdmin() ? el('label', { class: 'inline', style: 'margin-bottom:.8rem' }, toggle, 'Show everyone’s stories') : null,
      card(null, table([
        { title: 'Story', render: (s) => el('div', {}, el('a', { href: `#/stories/${s.id}`, class: 'headline' }, s.title),
          el('div', { class: 'small muted' }, 'Event: ', el('a', { href: `#/events/${s.event_id}` }, s.event_title))) },
        { title: 'Status', render: (s) => { const [text, kind] = STORY_STATUS[s.status] || [s.status, '']; return badge(text, kind); } },
        { title: 'Citations', render: (s) => String(s.citations) },
        { title: 'Versions', render: (s) => String(s.versions) },
        { title: 'Started', render: (s) => (s.created_method === 'auto' ? 'Automatically' : 'By hand') },
        { title: 'Writer', render: (s) => s.owner },
        { title: 'Updated', render: (s) => fmtTime(s.updated_at) },
      ], list, { empty: 'No stories yet. Open an event and choose “Start a story”.' })));
  }
  await render();
}

const METHOD_NAMES = { manual: 'Written by hand', ai: 'AI draft', ai_edited: 'AI draft, edited' };
const INPUT_NAMES = { typed: 'Typed', dictated: 'Spoken with Handy', mixed: 'Both' };

function checkPanel(check) {
  if (!check) return el('div');
  const items = [
    ...check.errors.map((e) => el('li', { class: 'error' }, '✕ ', e.text)),
    ...check.warnings.map((w) => el('li', { class: 'warning' }, '! ', w.text)),
    ...check.info.map((i) => el('li', { class: 'info' }, i.text)),
  ];
  const summary = check.ok
    ? `No errors. ${check.cited_sentences} of ${check.sentences} sentences carry citations.`
    : `${check.errors.length} error(s) must be fixed before the draft can be marked as checked.`;
  return el('div', { class: 'stack' }, el('p', { class: check.ok ? '' : 'small' }, el('strong', {}, summary),
    check.warnings.length ? ` ${check.warnings.length} warning(s) need your judgement.` : ''),
  items.length ? el('ul', { class: 'check-list' }, items) : null);
}

export async function storyView(main, storyId) {
  const container = el('div');
  fill(main, container);
  let dirty = false;
  let lastCheck = null;

  async function render() {
    const story = await api('GET', `/stories/${storyId}`);
    const profile = state.me.profile;
    const settings = profile.settings;
    const aiMode = settings.modes.drafting === 'ai';
    const draftModel = settings.models.draft;
    const active = story.citations.filter((c) => c.status === 'approved');
    const removed = story.citations.filter((c) => c.status !== 'approved');
    if (story.current && !lastCheck && story.current.citation_check_json) {
      try { lastCheck = JSON.parse(story.current.citation_check_json); } catch (_) { lastCheck = null; }
    }

    // ----- left column: citations
    const citationCards = active.map((c) => {
      const label = select(Object.entries(state.options.labels).map(([value, text]) => ({ value, label: text })), c.label);
      label.setAttribute('aria-label', `Label for citation ${c.number}`);
      label.addEventListener('change', async () => {
        if (await attempt(() => api('PATCH', `/stories/${storyId}/citations/${c.id}`, { label: label.value }), 'Label saved.')) render();
      });
      const note = el('input', { value: c.note || '', placeholder: 'Optional note for the writer and the model' });
      note.addEventListener('change', () => attempt(() => api('PATCH', `/stories/${storyId}/citations/${c.id}`, { note: note.value }), 'Note saved.'));
      return el('div', { class: 'citation' },
        el('div', { class: 'citation-head' }, el('span', { class: 'citation-num' }, `[${c.number}]`),
          el('div', {}, safeLink(c.url, c.headline_translated || c.headline),
            el('div', { class: 'small muted' }, sourceLine(c), ' · ', fmtTime(c.published_at), c.published_at_approx ? ' (approx.)' : ''),
            readNote(c))),
        c.private_person ? notice('warn', 'Posted by a private person. Think about their privacy before naming them (M6).') : null,
        el('div', { class: 'form-row' }, field('Verification label', label, c.label !== c.label_suggested
          ? `Othello suggested “${labelName(c.label_suggested)}”: ${c.label_reason || ''}` : c.label_reason), field('Note', note)),
        el('div', { class: 'actions' }, button('Remove citation', async () => {
          if (await attempt(() => api('DELETE', `/stories/${storyId}/citations/${c.id}`))) render();
        }, { small: true, kind: 'danger' })));
    });
    const removedList = removed.length ? el('details', {}, el('summary', { class: 'small' }, `${removed.length} removed citation(s)`),
      removed.map((c) => el('div', { class: 'citation removed' }, `[${c.number}] ${c.headline}`, ' ',
        button('Use again', async () => {
          if (await attempt(() => api('POST', `/stories/${storyId}/citations`, { item_id: c.item_id, label: c.label }))) render();
        }, { small: true })))) : null;
    const available = story.available.map((s) => el('div', { class: 'citation' },
      el('div', {}, safeLink(s.url, s.headline_translated || s.headline)),
      el('div', { class: 'small muted' }, sourceLine(s), ' · suggested label: ', labelName(s.suggested_label)),
      readNote(s),
      s.private_person ? badge('Private person', 'danger') : null,
      el('div', { class: 'actions' }, button('Cite this', async () => {
        if (await attempt(() => api('POST', `/stories/${storyId}/citations`, { item_id: s.id }))) render();
      }, { small: true, kind: 'primary' }))));

    // ----- right column: angle and draft
    const title = el('input', { value: story.title, style: 'width:100%' });
    const angle = el('textarea', { rows: 6, value: story.angle_notes, placeholder: 'What should this story focus on? Whose perspective? What do you want the reader to understand?' });
    const methods = Object.entries(INPUT_NAMES).map(([value, text]) => el('label', { class: 'inline' },
      el('input', { type: 'radio', name: 'angle-input', value, checked: story.angle_input === value }), text));
    angle.addEventListener('paste', () => toast('Text was pasted. If it came from Handy, choose “Spoken with Handy” below.'));
    const saveAngle = button('Save title and angle', async () => {
      const method = container.querySelector('input[name=angle-input]:checked');
      if (await attempt(() => api('PATCH', `/stories/${storyId}`, { title: title.value, angle_notes: angle.value,
        angle_input: method ? method.value : 'typed' }), 'Saved.')) render();
    }, { kind: 'primary' });

    const editor = el('textarea', { class: 'editor', value: story.current ? story.current.body : '',
      placeholder: 'Headline on the first line.\n\nThen the story. End each factual sentence with its citation numbers, like [1] or [2][3].' });
    editor.addEventListener('input', () => { dirty = true; });
    const note = el('input', { placeholder: 'Optional note about this version' });
    const checkBox = el('div', {}, checkPanel(lastCheck));
    const aiButton = aiMode ? button(`Write a draft with AI (${draftModel.provider}/${draftModel.model})`, async () => {
      if (!active.length) { toast('Cite at least one source first.', 'error'); return; }
      if (dirty && !(await confirmAction('Your unsaved edits are not in a version yet. Write a new AI draft anyway? (Your text stays in the box until the page reloads.)', 'Write a draft'))) return;
      const job = await attempt(() => api('POST', '/jobs', { kind: 'draft', story_id: storyId }));
      if (!job) return;
      const status = el('p', { class: 'small' }, 'The model is writing. Local models on a 16 GB computer can take a few minutes.');
      aiButton.after(status);
      const done = await pollJob(job.id).catch((err) => ({ status: 'failed', error: err.message }));
      status.remove();
      if (done.status === 'done') { toast('A new AI draft is ready. Check it before using it.', 'ok'); dirty = false; lastCheck = null; render(); }
      else toast(done.error || 'The draft could not be written.', 'error');
    }, { kind: 'primary', disabled: !active.length }) : null;

    const saveVersion = button('Save as a new version', async () => {
      if (await attempt(() => api('POST', `/stories/${storyId}/versions`, { body: editor.value, note: note.value }), 'Version saved.')) {
        dirty = false; lastCheck = null; render();
      }
    }, { kind: 'primary' });
    const runCheck = button('Check citations', async () => {
      const result = await attempt(() => api('POST', `/stories/${storyId}/check`, { body: editor.value }));
      if (result) { lastCheck = result; checkBox.replaceChildren(checkPanel(result)); }
    });
    const markChecked = button('Mark draft as checked', async () => {
      if (dirty) { toast('Save your edits as a version first, then mark it as checked.', 'error'); return; }
      if (!(await confirmAction('Confirm that you have read this draft against its sources and reviewed every warning. It will still be labelled as a draft.', 'I have checked it'))) return;
      if (await attempt(() => api('POST', `/stories/${storyId}/mark-checked`), 'Marked as checked.')) render();
    }, { kind: 'ok', disabled: !story.current });

    const BANNERS = {
      citations: 'Not drafted yet. Choose citations, then write the draft or have a model write it.',
      drafting: 'Not drafted yet. Write the draft by hand, or with AI if your profile allows it.',
      needs_check: 'Draft. A person must check it against its sources before any use.',
      checked: `Draft, checked by ${story.checked_by_name} on ${fmtTime(story.checked_at)}. It is still a draft: check again before any use.`,
    };
    const banner = el('div', { class: `draft-banner ${story.status === 'checked' ? 'checked' : ''}` }, BANNERS[story.status] || story.status);

    const versions = story.versions;
    const versionTable = table([
      { title: 'Version', render: (v) => `v${v.version_no}${story.current && story.current.id === v.id ? ' (current)' : ''}` },
      { title: 'How', render: (v) => el('div', {}, METHOD_NAMES[v.method] || v.method,
        v.model ? el('div', { class: 'small muted' }, `${v.provider}/${v.model}${v.model_version && v.model_version !== v.model ? ` (${v.model_version})` : ''}`) : null) },
      { title: 'By', render: (v) => v.created_by_name || '' },
      { title: 'When', render: (v) => fmtTime(v.created_at) },
      { title: 'Note', render: (v) => v.note || '' },
      { title: '', render: (v) => el('div', { class: 'actions' },
        button('View', () => showVersion(storyId, v.version_no), { small: true }),
        story.current && story.current.version_no !== v.version_no ? button('Compare', () => showCompare(storyId, v.version_no, story.current.version_no), { small: true }) : null,
        story.current && story.current.id !== v.id ? button('Restore', async () => {
          if (await attempt(() => api('POST', `/stories/${storyId}/versions/${v.id}/restore`), `Restored version ${v.version_no} as a new version.`)) { dirty = false; lastCheck = null; render(); }
        }, { small: true }) : null) },
    ], versions, { empty: 'No versions yet.' });

    const fmtName = { md: 'Markdown', txt: 'Plain text', html: 'Web page (HTML)' };
    const fileBase = (story.title || 'story').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'story';
    const exportLinks = story.current ? el('div', { class: 'actions' }, ['md', 'txt', 'html'].map((fmt) => (state.me.desktop
      ? button(fmtName[fmt], async () => {
        const text = await attempt(() => api('GET', `/stories/${storyId}/export?format=${fmt}`));
        if (typeof text === 'string') await downloadText(`${fileBase}-draft.${fmt}`, text);
      })
      : el('a', { class: 'button', href: `/api/stories/${storyId}/export?format=${fmt}`, download: '' }, fmtName[fmt]))))
      : el('p', { class: 'muted' }, 'Save a version first.');

    fill(container, 
      el('p', {}, el('a', { href: '#/stories' }, '← All stories'), ' · ', el('a', { href: `#/events/${story.event_id}` }, `Event: ${story.event.title}`)),
      pageHead(story.title, `By ${story.owner}. ${story.sources_summary.count} independent source(s) report this event.`),
      banner,
      el('div', { class: 'two-col' },
        el('div', {},
          cardWithActions(`Citations (${active.length})`, [], active.length ? citationCards : el('p', { class: 'muted' }, 'No citations yet. Choose from the sources below.'), removedList),
          card(`Sources you can cite (${story.available.length})`,
            el('p', { class: 'small muted' }, 'Only articles and posts accepted for this event can be cited. The model sees nothing else.'),
            available.length ? available : el('p', { class: 'muted' }, 'Everything accepted is already cited. Accept more matches on the event page.'))),
        el('div', {},
          card('Title and angle', field('Title', title),
            field('Your angle and notes', angle),
            el('p', { class: 'handy-hint' }, 'To dictate with Handy: click in the box above, press your Handy shortcut and speak. ',
              'Handy types your words here. It runs on your computer and works offline.'),
            el('div', { class: 'actions' }, el('span', { class: 'small' }, 'How was this written?'), methods),
            el('div', { class: 'actions', style: 'margin-top:.5rem' }, saveAngle)),
          card('Draft',
            aiMode ? el('p', { class: 'small muted' }, 'The model sees only the approved citations (headline, outlet, link, label, note, and a short excerpt of any file that was read) and your angle.')
              : notice('info', 'This profile writes drafts by hand. Choose an AI profile in the header to draft with a model.'),
            aiButton, editor, field('Version note', note),
            el('div', { class: 'actions', style: 'margin-top:.5rem' }, saveVersion, runCheck, markChecked),
            checkBox),
          card('Versions', versionTable),
          card('Export the draft', el('p', { class: 'small muted' }, 'Every export is labelled as a draft and lists its sources.'), exportLinks))),
    );
  }
  await render();
}

async function showVersion(storyId, versionNo) {
  const v = await attempt(() => api('GET', `/stories/${storyId}/versions/${versionNo}`));
  if (v) modal(`Version ${versionNo}`, el('div', { class: 'diff' }, v.body));
}

async function showCompare(storyId, a, b) {
  const diff = await attempt(() => api('GET', `/stories/${storyId}/compare?a=${a}&b=${b}`));
  if (!diff) return;
  modal(`Changes from version ${a} to version ${b}`, el('div', {},
    el('p', { class: 'small muted' }, 'Removed words are struck through; added words are highlighted.'),
    el('div', { class: 'diff' }, diff.parts.map((p) => (p.op === 'same' ? p.text : el(p.op === 'added' ? 'ins' : 'del', { class: p.op }, p.text))))));
}

function sourceLine(c) {
  if (c.kind === 'social') return `${c.platform} post by ${c.account_handle || 'unknown'}`;
  if (c.kind === 'document') return `Added file: ${c.file_name || c.headline || ''}`;
  return c.outlet_name || c.outlet || '';
}

// Shows when the readers produced text for a source: the drafting model sees a short excerpt of it,
// and the citation check compares numbers and quotes with all of it.
function readNote(c) {
  if (!c.read_chars) return null;
  return el('div', { class: 'small' }, badge(c.kind === 'document' ? 'file read' : 'extra text read', 'ok'), ' ',
    el('span', { class: 'muted' }, `${c.read_chars} characters read. The model sees a short excerpt; the check uses all of it. `),
    el('a', { href: `#/items?view=files&item=${c.item_id || c.id}` }, 'See what was read'));
}
