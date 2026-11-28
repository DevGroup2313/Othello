// The built-in AI engine: the first-start download of its models, and the
// Settings card that shows each model, the download's progress and the engine.
import {
  api, attempt, badge, button, card, confirmAction, el, every, fill, fmtBytes, isAdmin, notice, state, table,
} from './lib.js';

const ROLE_NAMES = { chat: 'Translation, entities, drafts and pictures', embed: 'Grouping into events', speech: 'Speech in videos' };

function usesBuiltin() {
  const models = (state.me && state.me.profile.settings.models) || {};
  return Object.values(models).some((m) => m.provider === 'builtin' || m.provider === 'whisper_local');
}

function progressLine(d) {
  const pct = d.total ? Math.floor((100 * d.done) / d.total) : 0;
  return el('div', { class: 'stack' },
    el('div', { class: 'small' }, `Downloading ${d.current || ''}: ${fmtBytes(d.done)} of ${fmtBytes(d.total)} (${pct}%)`),
    el('div', { class: 'progress' }, el('span', { style: `width:${pct}%` })));
}

function downloadButton(label, models, after) {
  return button(label, async () => {
    if (await attempt(() => api('POST', '/engine/download', models ? { models } : {}), 'The download has started.')) after();
  }, { kind: 'primary', disabled: !isAdmin() || state.me.offline,
    title: state.me.offline ? 'Offline mode is on' : !isAdmin() ? 'Only an admin can download models' : null });
}

// A notice for the Pipeline page: shown until the recommended models are downloaded.
export async function engineNotice() {
  if (!usesBuiltin()) return null;
  const box = el('div');
  async function draw() {
    const st = await api('GET', '/engine').catch(() => null);
    if (!st) return false;
    const d = st.download;
    if (d.running) { fill(box, notice('info', progressLine(d))); return true; }
    if (!st.defaults_missing.length) { fill(box); return false; }
    if (!st.engine.found) {
      fill(box, notice('warn', 'This copy of Othello has no built-in AI engine, so local AI needs Ollama. ',
        'Choose the "Local AI with Ollama" profile in Settings, or use the downloadable app.'));
      return false;
    }
    fill(box, notice('warn', el('strong', {}, 'Download the AI models once. '),
      `Othello's built-in AI needs its models: about ${fmtBytes(st.defaults_missing_bytes)}, downloaded once. `,
      'After that, everything works offline. ',
      d.error ? el('div', { class: 'small' }, `The last download stopped: ${d.error}`) : null,
      el('div', { class: 'actions', style: 'margin-top:.5rem' }, downloadButton(d.error ? 'Carry on downloading' : 'Download now', null, draw),
        el('a', { class: 'button', href: '#/settings' }, 'See the models'))));
    return false;
  }
  let active = true;
  const keepGoing = async () => {
    const running = await draw();
    active = running || Boolean(box.firstChild);  // stop asking once the models are all here
  };
  await keepGoing();
  every(2000, () => { if (active && box.isConnected) keepGoing(); });
  return box;
}

export async function engineCard() {
  const box = el('div');
  const section = card('Built-in AI', box);
  async function draw() {
    const st = await api('GET', '/engine?version=true').catch((err) => ({ error: err.message }));
    if (st.error) { fill(box, notice('danger', st.error)); return; }
    const d = st.download;
    const engineLine = st.engine.found
      ? el('p', { class: 'small' }, badge('engine ready', 'ok'), ` llama.cpp ${st.engine.version || ''}`)
      : notice('warn', 'This copy of Othello has no built-in engine (llama-server). The downloadable app carries it. ',
        'When running from the source code, put llama-server and its library files in the "engine" folder of the data folder, or use Ollama.');
    const rows = st.models.map((m) => ({ ...m }));
    fill(box,
      el('p', { class: 'small muted' }, 'Models run on this computer through llama.cpp. Each is downloaded once from Hugging Face, ',
        'checked against its SHA-256 fingerprint, and kept in ', el('code', {}, st.models_dir), '. ',
        'Sizes are the download sizes; a model also needs memory while it runs.'),
      engineLine,
      state.me.offline ? notice('warn', 'Offline mode is on: models cannot be downloaded now, but downloaded models work.') : null,
      d.running ? el('div', { class: 'stack' }, progressLine(d),
        el('div', { class: 'actions' }, button('Stop the download', async () => {
          if (await attempt(() => api('POST', '/engine/cancel'), 'Stopping. It carries on from there next time.')) draw();
        }, { small: true, disabled: !isAdmin() }))) : null,
      !d.running && d.error ? notice('warn', `The last download stopped: ${d.error}`) : null,
      !d.running && st.defaults_missing.length ? el('div', { class: 'actions' },
        downloadButton(`Download the recommended models (${fmtBytes(st.defaults_missing_bytes)})`, null, draw)) : null,
      table([
        { title: 'Model', render: (m) => el('div', {}, el('strong', {}, m.name), m.default ? [' ', badge('recommended', 'info')] : null,
          el('div', { class: 'small muted' }, m.about), el('div', { class: 'small muted' }, `${m.id} · ${m.licence}`)) },
        { title: 'Used for', render: (m) => el('span', { class: 'small' }, ROLE_NAMES[m.role] || m.role) },
        { title: 'Size', render: (m) => fmtBytes(m.size) },
        { title: 'Status', render: (m) => (m.downloaded ? badge(m.running ? 'running' : 'downloaded', 'ok')
          : m.partial ? badge(`${fmtBytes(m.partial)} so far`, 'warn') : badge('not downloaded')) },
        { title: '', render: (m) => (m.downloaded
          ? button('Delete', async () => {
            if (!(await confirmAction(`Delete ${m.name} from this computer? It can be downloaded again later.`, 'Delete'))) return;
            if (await attempt(() => api('DELETE', `/engine/models/${m.id}`), 'Deleted.')) draw();
          }, { small: true, kind: 'danger', disabled: !isAdmin() || d.running })
          : d.running ? null : downloadButton('Download', [m.id], draw)) },
      ], rows));
    return d.running;
  }
  await draw();
  every(2000, async () => {
    if (!section.isConnected) return;
    const st = await api('GET', '/engine').catch(() => null);
    if (st && (st.download.running || box.querySelector('.progress'))) draw();
  });
  return section;
}
