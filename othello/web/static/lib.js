// Shared helpers. All page content is built with textContent, never innerHTML,
// so text from feeds and posts cannot inject markup into the page.

export const state = { me: null, csrf: null, options: null };

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'style') applyStyle(node, value);
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'value') node.value = value;
    else if (key === 'checked') node.checked = Boolean(value);
    else if (key === 'selected') node.selected = Boolean(value);
    else node.setAttribute(key, value === true ? '' : String(value));
  }
  append(node, children);
  return node;
}

// The page's security policy forbids inline style attributes, so styles are set
// through the browser's style object, which the policy allows.
function applyStyle(node, text) {
  for (const declaration of String(text).split(';')) {
    const index = declaration.indexOf(':');
    if (index > 0) node.style.setProperty(declaration.slice(0, index).trim(), declaration.slice(index + 1).trim());
  }
}

export function append(node, children) {
  for (const child of [children].flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); return node; }

// Replace a node's content. Unlike the DOM's own append(), empty values are skipped instead of becoming "null".
export function fill(node, ...children) { return append(clear(node), children); }

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(method, path, body) {
  const options = { method, headers: {}, credentials: 'same-origin' };
  if (method !== 'GET') options.headers['X-CSRF-Token'] = state.csrf || '';
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch('/api' + path, options);
  } catch (err) {
    throw new ApiError(0, 'Othello is not answering. Is it still running?');
  }
  if (response.status === 401 && !path.startsWith('/login') && !path.startsWith('/setup')) {
    window.dispatchEvent(new CustomEvent('othello:signed-out'));
  }
  const type = response.headers.get('content-type') || '';
  const data = type.includes('application/json') ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = data && data.detail;
    const message = typeof detail === 'string' ? detail : detail ? JSON.stringify(detail) : `Request failed (${response.status})`;
    throw new ApiError(response.status, message);
  }
  return data;
}

// Send one file as the request body. The server streams it to its inbox, reads it later and then deletes it.
export async function uploadFile(file, itemId) {
  const qs = new URLSearchParams({ name: file.name });
  if (itemId) qs.set('item_id', itemId);
  let response;
  try {
    response = await fetch(`/api/files?${qs}`, { method: 'POST', credentials: 'same-origin', body: file,
      headers: { 'X-CSRF-Token': state.csrf || '', 'Content-Type': 'application/octet-stream' } });
  } catch (err) {
    throw new ApiError(0, 'Othello is not answering. Is it still running?');
  }
  if (response.status === 401) window.dispatchEvent(new CustomEvent('othello:signed-out'));
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, (data && typeof data.detail === 'string' && data.detail) || `Upload failed (${response.status})`);
  return data;
}

// File types the active profile reads, as {reader: [extensions]}.
export function readableTypes() {
  const readers = (state.me && state.me.profile.settings.readers) || {};
  return Object.fromEntries(Object.entries(readers).filter(([, r]) => r.enabled).map(([key, r]) => [key, r.types]));
}

export function fmtBytes(n) {
  if (!n && n !== 0) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function toast(message, kind = 'info', ms = 5000) {
  const box = document.getElementById('toasts');
  const item = el('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status' }, message);
  box.append(item);
  setTimeout(() => item.remove(), kind === 'error' ? Math.max(ms, 9000) : ms);
}

// Run an action, show its error as a toast, and return undefined on failure.
export async function attempt(fn, okMessage) {
  try {
    const result = await fn();
    if (okMessage) toast(okMessage, 'ok');
    return result;
  } catch (err) {
    toast(err.message || String(err), 'error');
    return undefined;
  }
}

export function button(text, onClick, opts = {}) {
  const btn = el('button', { type: opts.type || 'button', class: [opts.kind || '', opts.small ? 'small' : ''].join(' ').trim(),
    title: opts.title, disabled: opts.disabled, 'aria-label': opts.label });
  btn.textContent = text;
  if (onClick) {
    btn.addEventListener('click', async (event) => {
      if (btn.disabled) return;
      btn.disabled = true;
      try { await onClick(event); } finally { if (btn.isConnected) btn.disabled = Boolean(opts.disabled); }
    });
  }
  return btn;
}

export function badge(text, kind = '') { return el('span', { class: `badge ${kind}` }, text); }

export function safeLink(url, text, opts = {}) {
  let ok = false;
  try { ok = ['http:', 'https:'].includes(new URL(url).protocol); } catch (_) { ok = false; }
  if (!ok) return el('span', { class: 'muted' }, text || url || '');
  return el('a', { href: url, target: '_blank', rel: 'noopener noreferrer', class: opts.class, title: opts.title }, text || url);
}

export function field(label, input, hint) {
  return el('label', { class: 'field' }, label, input, hint ? el('span', { class: 'hint' }, hint) : null);
}

export function select(options, value, attrs = {}) {
  const sel = el('select', attrs);
  for (const opt of options) {
    const item = typeof opt === 'string' ? { value: opt, label: opt } : opt;
    sel.append(el('option', { value: item.value, selected: String(item.value) === String(value) }, item.label));
  }
  return sel;
}

export function table(columns, rows, opts = {}) {
  if (!rows.length) return el('p', { class: 'muted' }, opts.empty || 'Nothing here yet.');
  const head = el('tr', {}, columns.map((c) => el('th', { class: c.class }, c.title)));
  const body = rows.map((row) => {
    const tr = el('tr', { class: opts.rowClass ? opts.rowClass(row) : null }, columns.map((c) => el('td', { class: c.class }, c.render(row))));
    return tr;
  });
  return el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, head), el('tbody', {}, body)));
}

export function card(title, ...children) {
  return el('section', { class: 'card' }, title ? el('h2', {}, title) : null, children);
}

export function cardWithActions(title, actions, ...children) {
  return el('section', { class: 'card' }, el('div', { class: 'card-head' }, el('h2', {}, title), el('div', { class: 'actions' }, actions)), children);
}

export function pageHead(title, subtitle, actions = []) {
  return el('div', { class: 'page-head' },
    el('div', {}, el('h1', {}, title), subtitle ? el('p', { class: 'sub' }, subtitle) : null),
    el('div', { class: 'actions' }, actions));
}

export function notice(kind, ...children) { return el('div', { class: `notice ${kind}` }, children); }

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
export function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : dateFormat.format(d);
}

export function fmtTimeApprox(iso, approx) {
  const text = fmtTime(iso);
  return approx ? `${text} (approx.)` : text;
}

export function fmtMoney(value) {
  if (value === null || value === undefined) return 'unknown';
  return `$${Number(value).toFixed(value < 1 ? 4 : 2)}`;
}

export function modal(title, content, actions = []) {
  const root = document.getElementById('modal-root');
  const previous = document.activeElement;
  const close = () => { backdrop.remove(); document.removeEventListener('keydown', onKey); if (previous && previous.focus) previous.focus(); };
  const onKey = (event) => { if (event.key === 'Escape') close(); };
  const dialog = el('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    el('div', { class: 'modal-head' }, el('h2', {}, title), button('Close', close, { small: true })),
    content,
    actions.length ? el('div', { class: 'modal-foot' }, actions.map((a) => button(a.text, async () => { if ((await a.onClick()) !== false) close(); }, { kind: a.kind }))) : null);
  const backdrop = el('div', { class: 'modal-backdrop', onClick: (event) => { if (event.target === backdrop) close(); } }, dialog);
  root.append(backdrop);
  document.addEventListener('keydown', onKey);
  const focusable = dialog.querySelector('input, textarea, select, button.primary') || dialog.querySelector('button');
  if (focusable) focusable.focus();
  return { close, dialog };
}

export function confirmAction(message, confirmText = 'Yes, continue') {
  return new Promise((resolve) => {
    modal('Please confirm', el('p', {}, message), [
      { text: 'Cancel', onClick: () => resolve(false) },
      { text: confirmText, kind: 'primary', onClick: () => resolve(true) },
    ]);
  });
}

export function downloadText(filename, text, type = 'text/plain') {
  if (state.me && state.me.desktop) {  // the app's window has no download bar: Othello saves the file itself
    return api('POST', '/desktop/save', { name: filename, text })
      .then((r) => toast(`Saved in your Downloads folder: ${r.path}`, 'ok', 9000))
      .catch((err) => toast(err.message, 'error'));
  }
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = el('a', { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function readFileText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('The file could not be read.'));
    reader.readAsText(file);
  });
}

export function debounce(fn, ms = 300) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}

// Page lifetime: timers registered here stop when the user goes to another page.
let cleanups = [];
export function onLeave(fn) { cleanups.push(fn); }
export function leavePage() { cleanups.forEach((fn) => { try { fn(); } catch (_) { /* ignore */ } }); cleanups = []; }
export function every(ms, fn) { const id = setInterval(fn, ms); onLeave(() => clearInterval(id)); return id; }

export const MODE_NAMES = { auto: 'Automatic', manual: 'By hand', off: 'Off', ai: 'AI drafts' };
export const STATUS_NAMES = {
  queued: 'Queued', running: 'Running', waiting_review: 'Paused for review', done: 'Done', failed: 'Failed', cancelled: 'Cancelled',
  pending: 'Not started', skipped: 'Skipped',
};
export const STORY_STATUS = {
  citations: ['Choosing citations', ''], drafting: ['Ready to draft', 'info'], needs_check: ['Draft: needs a person to check', 'warn'],
  checked: ['Draft: checked by a person', 'ok'],
};

export function labelName(key) { return (state.options && state.options.labels[key]) || key; }
export function isAdmin() { return state.me && state.me.user.role === 'admin'; }

export function toIsoFromLocal(value) {
  if (!value) return '';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '' : d.toISOString();
}

export async function pollJob(jobId, onUpdate, intervalMs = 1200) {
  for (;;) {
    const job = await api('GET', `/jobs/${jobId}`);
    if (onUpdate) onUpdate(job);
    if (!['queued', 'running'].includes(job.status)) return job;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}
