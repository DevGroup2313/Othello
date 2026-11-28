// Othello interface: start-up, sign-in, header and page routing.
import {
  api, attempt, badge, button, clear, el, field, fill, isAdmin, leavePage, notice, select, state, toast,
} from './lib.js';
import { pipelineView } from './views_pipeline.js';
import { sourcesView } from './views_sources.js';
import { itemsView } from './views_items.js';
import { eventsView, eventView } from './views_events.js';
import { storiesView, storyView } from './views_stories.js';
import { tuningListView, tuningSetView } from './views_tuning.js';
import { auditView } from './views_audit.js';
import { settingsView, profileEditView } from './views_settings.js';

const main = document.getElementById('main');
const header = document.getElementById('header');

const NAV = [
  ['#/pipeline', 'Pipeline'], ['#/sources', 'Sources'], ['#/items', 'Processing'], ['#/events', 'Events'],
  ['#/stories', 'Stories'], ['#/tuning', 'Tuning'], ['#/audit', 'Record'], ['#/settings', 'Settings'],
];

const ROUTES = [
  [/^#\/(pipeline)?$/, (host) => pipelineView(host)],
  [/^#\/sources$/, (host) => sourcesView(host)],
  [/^#\/items(?:\?(.*))?$/, (host, m) => itemsView(host, new URLSearchParams(m[1] || ''))],
  [/^#\/events$/, (host) => eventsView(host)],
  [/^#\/events\/(\d+)$/, (host, m) => eventView(host, Number(m[1]))],
  [/^#\/stories$/, (host) => storiesView(host)],
  [/^#\/stories\/(\d+)$/, (host, m) => storyView(host, Number(m[1]))],
  [/^#\/tuning$/, (host) => tuningListView(host)],
  [/^#\/tuning\/(\d+)$/, (host, m) => tuningSetView(host, Number(m[1]))],
  [/^#\/audit$/, (host) => auditView(host)],
  [/^#\/settings$/, (host) => settingsView(host)],
  [/^#\/profiles\/(\d+)$/, (host, m) => profileEditView(host, Number(m[1]))],
];

async function loadMe() {
  state.me = await api('GET', '/me');
  state.csrf = state.me.csrf;
}

export async function refreshMe() {
  await loadMe();
  renderHeader();
}

async function route() {
  leavePage();
  const hash = window.location.hash || '#/pipeline';
  for (const a of header.querySelectorAll('.nav a')) {
    a.classList.toggle('active', hash.startsWith(a.getAttribute('href').split('?')[0]));
  }
  for (const [pattern, view] of ROUTES) {
    const match = hash.match(pattern);
    if (match) {
      // Each visit renders into its own box, so a slow page that finishes after
      // the user has moved on can only write into its own detached box.
      const host = el('div', {}, el('p', { class: 'muted loading' }, 'Loading…'));
      fill(main, host);
      try {
        await view(host, match);
      } catch (err) {
        if (err.status === 401) return;
        fill(host, notice('danger', el('strong', {}, 'This page could not be loaded. '), err.message || String(err)));
      }
      main.focus({ preventScroll: true });
      return;
    }
  }
  fill(main, notice('warn', 'Page not found. ', el('a', { href: '#/pipeline' }, 'Go to the pipeline')));
}

function renderHeader() {
  const me = state.me;
  const profiles = el('select', { 'aria-label': 'Active profile', title: 'The active profile decides how each stage runs' });
  attempt(async () => {
    const list = await api('GET', '/profiles');
    for (const p of list) {
      profiles.append(el('option', { value: p.id, selected: p.id === me.profile.id }, p.is_builtin ? `${p.name} (preset)` : p.name));
    }
  });
  profiles.addEventListener('change', async () => {
    const ok = await attempt(() => api('POST', `/profiles/${profiles.value}/activate`), 'Profile changed.');
    if (ok) { await refreshMe(); route(); }
  });
  const offline = me.offline
    ? badge('Offline mode', 'warn') : badge('Internet allowed', 'info');
  offline.title = me.offline
    ? 'Othello will not contact the internet. Local models and imports still work.'
    : 'Othello uses the internet only when you fetch sources or choose an API model.';
  fill(header, 
    el('a', { class: 'brand', href: '#/pipeline' }, el('span', { class: 'brand-mark', 'aria-hidden': 'true' }), 'Othello'),
    el('nav', { class: 'nav', 'aria-label': 'Main' }, NAV.map(([href, text]) => el('a', { href }, text))),
    el('div', { class: 'header-tools' },
      el('a', { id: 'job-chip', class: 'job-chip hidden', href: '#/pipeline' }),
      offline, profiles,
      el('span', { class: 'small muted' }, me.user.display_name, isAdmin() ? ' (admin)' : ''),
      button('Sign out', async () => {
        await attempt(() => api('POST', '/logout'));
        state.me = null;
        renderSignIn();
      }, { small: true })),
  );
  header.hidden = false;
}

async function updateJobChip() {
  const chip = document.getElementById('job-chip');
  if (!chip || !state.me) return;
  try {
    const jobs = await api('GET', '/jobs?active=true');
    if (!jobs.length) { chip.classList.add('hidden'); return; }
    const job = jobs[0];
    const stage = job.progress && job.progress.current;
    chip.classList.remove('hidden');
    chip.classList.toggle('waiting', job.status === 'waiting_review');
    chip.textContent = job.status === 'waiting_review' ? 'Paused for your review' : `Working${stage ? `: ${stage}` : '…'}`;
  } catch (_) { /* the header chip is best effort */ }
}

function renderSignIn() {
  header.hidden = true;
  const username = el('input', { autocomplete: 'username', required: true });
  const password = el('input', { type: 'password', autocomplete: 'current-password', required: true });
  const form = el('form', { class: 'card stack' },
    el('h2', {}, 'Sign in'),
    field('User name', username), field('Password', password),
    el('div', { class: 'actions' }, el('button', { type: 'submit', class: 'primary' }, 'Sign in')));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const ok = await attempt(() => api('POST', '/login', { username: username.value, password: password.value }));
    if (ok) start();
  });
  fill(main, el('div', { class: 'auth' }, el('div', { class: 'brand' }, el('span', { class: 'brand-mark' }), 'Othello'), form));
  username.focus();
}

function renderSetup() {
  header.hidden = true;
  const username = el('input', { autocomplete: 'username', required: true, value: 'admin' });
  const display = el('input', { required: true, placeholder: 'Your name' });
  const password = el('input', { type: 'password', autocomplete: 'new-password', minlength: 8, required: true });
  const again = el('input', { type: 'password', autocomplete: 'new-password', minlength: 8, required: true });
  const form = el('form', { class: 'card stack' },
    el('h2', {}, 'Welcome to Othello'),
    el('p', { class: 'muted' }, 'Create the first account. It is an admin account: it can add other users, API keys and backups. ',
      'Othello runs on this computer only.'),
    field('User name', username), field('Your name', display),
    field('Password', password, 'At least 8 characters.'), field('Repeat the password', again),
    el('div', { class: 'actions' }, el('button', { type: 'submit', class: 'primary' }, 'Create account')));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (password.value !== again.value) { toast('The passwords do not match.', 'error'); return; }
    const ok = await attempt(() => api('POST', '/setup', { username: username.value, display_name: display.value, password: password.value }));
    if (ok) start();
  });
  fill(main, el('div', { class: 'auth' }, el('div', { class: 'brand' }, el('span', { class: 'brand-mark' }), 'Othello'), form));
  display.focus();
}

let jobTimer = null;
async function start() {
  try {
    const status = await api('GET', '/status');
    if (status.setup_needed) { renderSetup(); return; }
    try {
      await loadMe();
    } catch (err) {
      if (err.status === 401) { renderSignIn(); return; }
      throw err;
    }
    state.options = await api('GET', '/options');
    renderHeader();
    if (!jobTimer) jobTimer = setInterval(updateJobChip, 4000);
    updateJobChip();
    if (!window.location.hash) window.location.hash = '#/pipeline';
    else route();
  } catch (err) {
    fill(main, notice('danger', el('strong', {}, 'Othello could not start. '), err.message || String(err)));
  }
}

window.addEventListener('hashchange', () => { if (state.me) route(); });
window.addEventListener('othello:signed-out', () => { if (state.me) { state.me = null; toast('Please sign in again.'); } renderSignIn(); });
start();
