// Events: the review screen for Stages 3 and 4, and grouping by hand.
import {
  api, attempt, badge, button, card, cardWithActions, clear, confirmAction, el, field, fmtTime, fmtTimeApprox, labelName,
  notice, pageHead, safeLink, select, table, fill,
} from './lib.js';

export async function eventsView(main) {
  const container = el('div');
  fill(main, container);
  const filters = { q: '', needsReview: false, minArticles: 2, archived: false };

  async function render() {
    const qs = new URLSearchParams({ min_articles: filters.minArticles, status: filters.archived ? 'archived' : 'open', limit: 200 });
    if (filters.q) qs.set('q', filters.q);
    if (filters.needsReview) qs.set('needs_review', 'true');
    const [list, unassigned] = await Promise.all([api('GET', `/events?${qs}`), api('GET', '/unassigned?limit=200')]);
    const search = el('input', { type: 'search', value: filters.q, placeholder: 'Search event titles' });
    search.addEventListener('change', () => { filters.q = search.value; render(); });
    const review = el('input', { type: 'checkbox', checked: filters.needsReview });
    review.addEventListener('change', () => { filters.needsReview = review.checked; render(); });
    const minSel = select([{ value: 1, label: 'All events' }, { value: 2, label: 'Events with 2 or more articles' }], filters.minArticles);
    minSel.addEventListener('change', () => { filters.minArticles = Number(minSel.value); render(); });
    const archived = el('input', { type: 'checkbox', checked: filters.archived });
    archived.addEventListener('change', () => { filters.archived = archived.checked; render(); });
    fill(container, 
      pageHead('Events', 'Stage 3 groups articles about the same event. Review matches, fix groups and start stories here.'),
      el('div', { class: 'form-row', style: 'margin-bottom:.8rem' }, field('Search', search), field('Show', minSel),
        el('label', { class: 'inline' }, review, 'Only events that need review'), el('label', { class: 'inline' }, archived, 'Archived events')),
      card(null, table([
        { title: 'Event', render: (e) => el('div', {}, el('a', { href: `#/events/${e.id}`, class: 'headline' }, e.title),
          e.topic ? el('div', { class: 'small muted' }, `Topic: ${e.topic}`) : null) },
        { title: 'Articles', render: (e) => `${e.accepted_articles} accepted${e.candidate_articles ? `, ${e.candidate_articles} to review` : ''}` },
        { title: 'Independent sources', render: (e) => String(e.independent_sources) },
        { title: 'Posts', render: (e) => `${e.accepted_posts}${e.candidate_posts ? ` (+${e.candidate_posts} to review)` : ''}` },
        { title: 'Updated', render: (e) => fmtTime(e.last_updated) },
        { title: 'Review', render: (e) => (e.review_status === 'needs_review' ? badge('Needs review', 'warn') : badge('Reviewed', 'ok')) },
      ], list, { empty: 'No events match. Run the pipeline, or group articles by hand below.' })),
      groupingCard(unassigned, list, render),
    );
  }
  await render();
}

function groupingCard(unassigned, events, render) {
  const chosen = new Set();
  const title = el('input', { placeholder: 'Optional event title' });
  const target = select([{ value: '', label: 'Choose an event' }, ...events.map((e) => ({ value: e.id, label: e.title.slice(0, 80) }))], '');
  const rows = unassigned.map((item) => {
    const box = el('input', { type: 'checkbox', 'aria-label': `Select ${item.headline}` });
    box.addEventListener('change', () => { if (box.checked) chosen.add(item.id); else chosen.delete(item.id); });
    return el('tr', {}, el('td', {}, box),
      el('td', {}, el('div', { class: 'headline' }, item.headline), item.headline_translated ? el('div', { class: 'translation' }, item.headline_translated) : null),
      el('td', { class: 'small' }, fmtTime(item.published_at)),
      el('td', { class: 'small' }, item.entities.map((e) => e.name).join(', ')));
  });
  return cardWithActions(`Articles not in an event (${unassigned.length})`, [],
    el('p', { class: 'small muted' }, 'This is Stage 3 by hand: tick articles about the same event and group them.'),
    unassigned.length ? el('div', { class: 'table-wrap', style: 'max-height:28rem;overflow-y:auto' }, el('table', {},
      el('thead', {}, el('tr', {}, el('th', {}, ''), el('th', {}, 'Headline'), el('th', {}, 'Published'), el('th', {}, 'Entities'))),
      el('tbody', {}, rows))) : notice('ok', 'Every article is in an event.'),
    el('div', { class: 'form-row', style: 'margin-top:.8rem' },
      field('New event title', title),
      button('Create event from ticked', async () => {
        if (!chosen.size) return;
        const ev = await attempt(() => api('POST', '/events', { item_ids: [...chosen], title: title.value || null }), 'Event created.');
        if (ev) window.location.hash = `#/events/${ev.id}`;
      }, { kind: 'primary' }),
      field('Or add them to', target),
      button('Add to event', async () => {
        if (!chosen.size || !target.value) return;
        if (await attempt(() => api('POST', `/events/${target.value}/items`, { item_ids: [...chosen] }), 'Added.')) render();
      })));
}

function matchBadge(status) {
  return status === 'accepted' ? badge('Accepted', 'ok') : status === 'rejected' ? badge('Rejected', 'danger') : badge('To review', 'warn');
}

export async function eventView(main, eventId) {
  const container = el('div');
  fill(main, container);

  async function render() {
    const event = await api('GET', `/events/${eventId}`);
    const chosen = new Set();
    const titleInput = el('input', { value: event.title, style: 'width:100%' });
    const topicInput = el('input', { value: event.topic || '', placeholder: 'Reserved for future topic sections' });
    const saveDetails = button('Save', async () => {
      if (await attempt(() => api('PATCH', `/events/${eventId}`, { title: titleInput.value, topic: topicInput.value }), 'Saved.')) render();
    }, { small: true });
    const reviewed = button(event.review_status === 'reviewed' ? 'Mark as needing review' : 'Mark as reviewed', async () => {
      const next = event.review_status === 'reviewed' ? 'needs_review' : 'reviewed';
      if (await attempt(() => api('PATCH', `/events/${eventId}`, { review_status: next }))) render();
    });
    const archive = button(event.status === 'archived' ? 'Reopen' : 'Archive', async () => {
      if (await attempt(() => api('PATCH', `/events/${eventId}`, { archived: event.status !== 'archived' }))) render();
    });
    const startStory = button('Start a story from this event', async () => {
      const story = await attempt(() => api('POST', '/stories', { event_id: eventId }), 'Story started.');
      if (story) window.location.hash = `#/stories/${story.id}`;
    }, { kind: 'primary', disabled: event.status !== 'open' });

    const articles = event.articles;
    const articleTable = table([
      { title: '', render: (a) => { const b = el('input', { type: 'checkbox', 'aria-label': 'Select for split' });
        b.addEventListener('change', () => { if (b.checked) chosen.add(a.id); else chosen.delete(a.id); }); return b; } },
      { title: 'Article', render: (a) => el('div', {}, el('div', { class: 'headline' }, safeLink(a.url, a.headline)),
        a.headline_translated ? el('div', { class: 'translation' }, a.headline_translated) : null,
        el('div', { class: 'chips' }, a.entities.map((e) => el('span', { class: 'chip' }, e.name)),
          a.duplicate_of ? badge(`copy of #${a.duplicate_of}`, 'info') : null)) },
      { title: 'Outlet', render: (a) => el('div', { class: 'small' }, a.outlet_name || a.outlet || '—',
        a.owner_group ? el('div', { class: 'muted' }, `Owner: ${a.owner_group}`) : null) },
      { title: 'Published', render: (a) => el('span', { class: 'small' }, fmtTimeApprox(a.published_at, a.published_at_approx)) },
      { title: 'Match', render: (a) => el('div', { class: 'small' }, matchBadge(a.match_status),
        el('div', { class: 'muted' }, a.method, a.score !== null && a.score !== undefined ? ` · ${Math.round(a.score * 100)}%` : ''),
        a.decided_by ? el('div', { class: 'muted' }, `by ${a.decided_by}`) : null) },
      { title: '', render: (a) => el('div', { class: 'actions' },
        a.match_status !== 'accepted' ? button('Accept', async () => {
          if (await attempt(() => api('POST', `/events/${eventId}/items/${a.id}/decision`, { accept: true }))) render(); }, { small: true, kind: 'ok' }) : null,
        a.match_status !== 'rejected' ? button('Reject', async () => {
          if (await attempt(() => api('POST', `/events/${eventId}/items/${a.id}/decision`, { accept: false }))) render(); }, { small: true }) : null) },
    ], articles, { empty: 'No articles.', rowClass: (a) => (a.match_status === 'rejected' ? 'muted' : null) });

    const others = await api('GET', '/events?min_articles=1&limit=200');
    const mergeSel = select([{ value: '', label: 'Choose another event' }, ...others.filter((e) => e.id !== eventId)
      .map((e) => ({ value: e.id, label: `#${e.id} ${e.title.slice(0, 70)}` }))], '');
    const splitTitle = el('input', { placeholder: 'Title for the new event' });

    fill(container, 
      el('p', {}, el('a', { href: '#/events' }, '← All events')),
      pageHead(`Event #${event.id}`, `${fmtTime(event.first_seen)} to ${fmtTime(event.last_updated)} · created ${event.created_method}`,
        [startStory, reviewed, archive]),
      event.status === 'merged' ? notice('info', 'This event was merged into ', el('a', { href: `#/events/${event.merged_into}` }, event.merged_into_title || `#${event.merged_into}`), '.') : null,
      card(null, el('div', { class: 'form-row' }, field('Title', titleInput), field('Topic', topicInput), saveDetails)),
      card('Sources', el('p', {}, `${event.sources.count} independent source(s)`,
        event.sources.reviewed_only ? '' : ' (including matches nobody has reviewed yet)', ': ',
        event.sources.groups.map((g) => `${g.label} (${g.item_ids.length})`).join(', ') || 'none'),
        el('p', { class: 'small muted' }, 'Outlets in the same owner group, and copies of the same story, count once. ',
          `Suggested label for articles: ${labelName(event.suggested_label)}. ${event.suggested_label_reason}`)),
      cardWithActions(`Articles (${articles.length})`, [
        button('Accept all waiting matches', async () => { if (await attempt(() => api('POST', `/events/${eventId}/accept-all`), 'Accepted.')) render(); }, { small: true }),
      ], articleTable,
      el('div', { class: 'form-row', style: 'margin-top:.8rem' }, field('Split ticked articles into a new event', splitTitle),
        button('Split', async () => {
          if (!chosen.size) return;
          const ev = await attempt(() => api('POST', `/events/${eventId}/split`, { item_ids: [...chosen], title: splitTitle.value || null }), 'New event created.');
          if (ev) window.location.hash = `#/events/${ev.id}`;
        }),
        field('Merge another event into this one', mergeSel),
        button('Merge', async () => {
          if (!mergeSel.value) return;
          if (!(await confirmAction('Merge the chosen event into this one? Its articles, posts and stories move here.', 'Merge'))) return;
          if (await attempt(() => api('POST', `/events/${eventId}/merge`, { other_id: Number(mergeSel.value) }), 'Events merged.')) render();
        }))),
      socialCard(event, render),
      card('Stories', event.stories.length ? el('ul', {}, event.stories.map((s) => el('li', {},
        el('a', { href: `#/stories/${s.id}` }, s.title), ` · ${s.owner} · ${s.status}`))) : el('p', { class: 'muted' }, 'No stories yet.')),
    );
  }
  await render();
}

function socialCard(event, render) {
  const posts = event.social;
  const search = el('input', { type: 'search', placeholder: 'Find a post by words or account' });
  const results = el('div');
  search.addEventListener('change', async () => {
    const q = encodeURIComponent(search.value);
    const [posts, files] = await Promise.all([attempt(() => api('GET', `/items?kind=social&limit=20&q=${q}`)),
      attempt(() => api('GET', `/items?kind=document&limit=20&q=${q}`))]);
    if (!posts || !files) return;
    results.replaceChildren(table([
      { title: 'Post or file', render: (p) => el('div', {}, p.kind === 'document' ? [badge('added file', 'info'), ' ', el('strong', {}, p.headline || '')]
        : el('strong', {}, `${p.platform} ${p.account_handle || ''}`), el('div', { class: 'small' }, p.kind === 'document' ? '' : (p.caption || p.headline || '').slice(0, 160))) },
      { title: '', render: (p) => button('Attach', async () => {
        if (await attempt(() => api('POST', `/events/${event.id}/social`, { item_id: p.id }), 'Post attached.')) render(); }, { small: true }) },
    ], [...posts.items, ...files.items], { empty: 'No posts or files found.' }));
  });
  return card(`Social media posts and added files (${posts.length})`,
    el('p', { class: 'small muted' }, 'Stage 4 ranks imported posts and added files by shared entities, shared words (caption, transcript and ',
      'what the readers found) and closeness in time. Open a post to see it on its platform; Othello keeps only the link and text.'),
    table([
      { title: 'Post', render: (p) => el('div', {},
        p.kind === 'document'
          ? el('div', {}, badge('added file', 'info'), ' ', el('strong', {}, p.file_name || p.headline || 'file'))
          : el('div', {}, badge(p.platform || 'post', 'purple'), ' ', el('strong', {}, p.account_handle || 'unknown account'), ' ',
            p.account_is_public === 0 ? badge('Private person: take care', 'danger') : p.account_is_public === 1 ? badge('Public figure', 'info') : null,
            p.file_name ? [' ', badge('file read', 'ok')] : null),
        el('div', { class: 'small' }, (p.kind === 'document' ? p.headline : (p.caption || p.headline || '')).slice(0, 240)),
        p.transcript ? el('div', { class: 'small muted' }, `Transcript: ${p.transcript.slice(0, 200)}${p.transcript.length > 200 ? '…' : ''}`) : null,
        p.read_excerpt && !p.transcript ? el('div', { class: 'small muted' }, `What was read: ${p.read_excerpt.slice(0, 200)}${p.read_excerpt.length > 200 ? '…' : ''}`) : null,
        el('div', { class: 'small' }, p.kind === 'document' ? el('a', { href: `#/items?view=files&item=${p.id}` }, 'See what was read')
          : safeLink(p.url, 'Open the post ↗'), ` · ${fmtTime(p.published_at)}`)) },
      { title: 'Score', render: (p) => el('div', { class: 'small' }, p.method === 'manual' ? 'Added by hand' : `${Math.round(p.score * 100)}%`,
        p.method === 'manual' ? null : el('div', { class: 'muted' }, `entities ${Math.round(p.score_entities * 100)}%, words ${Math.round(p.score_words * 100)}%, time ${Math.round(p.score_time * 100)}%`)) },
      { title: 'Status', render: (p) => matchBadge(p.match_status) },
      { title: '', render: (p) => el('div', { class: 'actions' },
        p.match_status !== 'accepted' ? button('Accept', async () => {
          if (await attempt(() => api('POST', `/events/${event.id}/social/${p.id}/decision`, { accept: true }))) render(); }, { small: true, kind: 'ok' }) : null,
        p.match_status !== 'rejected' ? button('Reject', async () => {
          if (await attempt(() => api('POST', `/events/${event.id}/social/${p.id}/decision`, { accept: false }))) render(); }, { small: true }) : null) },
    ], posts, { empty: 'No posts matched yet. Import posts on the Sources page, then run the social stage.' }),
    el('div', { class: 'form-row', style: 'margin-top:.8rem' }, field('Attach a post by hand', search)), results);
}
