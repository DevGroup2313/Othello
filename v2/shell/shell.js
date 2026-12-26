"use strict";
// Each stage is a page from its own helper, on its own port (a separate web origin), in a sandboxed frame.
// The shell cannot read a stage's page, and a stage cannot read the shell's: they share only hand-over files.
const frames = {}, navButtons = {};
let current = null;

function show(id) {
  current = id;
  for (const [k, b] of Object.entries(navButtons)) b.classList.toggle("on", k === id);
  for (const [k, f] of Object.entries(frames)) f.classList.toggle("hidden", k !== id);
  for (const v of document.querySelectorAll(".view")) v.classList.toggle("hidden", v.id !== id);
  ClavisTab.shown(id === "clavis");
  SocialRoom.shown(id === "stage2");
  if (id === "settings") drawSettings();
  if (id === "record") drawRecord();
  try { localStorage.setItem("shell:view", id); } catch (e) { /* ignore */ }
}

let ME = null;   // who is signed in

// Everyone signs in when Othello opens (the first account becomes the admin), so each stage's record shows who did what.
async function boot() {
  const acc = await api("/api/account");
  if (!acc.user) return signIn(acc.first);
  ME = acc.user;
  document.getElementById("signin").classList.add("hidden");
  for (const id of ["nav", "main"]) document.getElementById(id).classList.remove("hidden");
  fill(document.getElementById("who"), h("div", {}, `Signed in as ${ME.name} (${ME.role})`),
    h("button", { onclick: async () => { await ClavisTab.hide(); await SocialRoom.hide(); try { await api("/api/account/signout", {}); } catch (e) { /* ignore */ } location.reload(); } }, "Sign out"));
  const cfg = await api("/api/config");
  const nav = document.getElementById("stages");
  for (const st of cfg.stages) {
    const b = h("button", { onclick: () => show(st.id) }, h("span", { class: "dot" + (st.running ? " on" : "") }), st.name);
    navButtons[st.id] = b; nav.appendChild(b);
    if (st.url) {
      const f = h("iframe", { src: st.url, title: st.name, class: "hidden",
        sandbox: "allow-scripts allow-forms allow-same-origin allow-downloads" });
      frames[st.id] = f; document.getElementById("frames").appendChild(f);
    }
  }
  for (const b of document.querySelectorAll("#nav [data-view]")) { navButtons[b.dataset.view] = b; b.onclick = () => show(b.dataset.view); }
  drawHandovers(cfg.handovers);
  ClavisTab.start();
  Saved.start();
  let start = cfg.stages[0].id;
  try { start = localStorage.getItem("shell:view") || start; } catch (e) { /* ignore */ }
  show(navButtons[start] ? start : cfg.stages[0].id);
  setInterval(async () => { try { drawHandovers((await api("/api/config")).handovers); } catch (e) { /* ignore */ } }, 5000);
}

function signIn(first) {
  const box = document.getElementById("signin");
  const user = h("input", { autocomplete: "username", autofocus: true });
  const name = h("input", { autocomplete: "name" });
  const pass = h("input", { type: "password", autocomplete: first ? "new-password" : "current-password" });
  const again = h("input", { type: "password", autocomplete: "new-password" });
  const msg = h("div", { class: "status hidden" });
  const go = async () => {
    if (first && pass.value !== again.value) return say(msg, "The two passwords are not the same.", true);
    try {
      await api(first ? "/api/account/first" : "/api/account/signin", { username: user.value, name: name.value, password: pass.value });
      location.reload();
    } catch (e) { say(msg, e.message, true); }
  };
  for (const i of [user, name, pass, again]) i.addEventListener("keydown", ev => { if (ev.key === "Enter") go(); });
  fill(box, h("h1", {}, first ? "Welcome to Othello" : "Sign in to Othello"),
    h("p", { class: "small soft" }, first ? "Create the first account. It is an admin account: it can change Settings and add accounts for other people. Your password is kept only as a scrambled fingerprint (a hash) on this computer."
      : "Each stage's record shows who did what, so everyone signs in."),
    h("label", {}, "User name", user), first ? h("label", {}, "Your name, as the record shows it", name) : null,
    h("label", {}, "Password" + (first ? " (at least 8 characters)" : ""), pass), first ? h("label", {}, "The password again", again) : null,
    h("button", { class: "primary", onclick: go }, first ? "Create the account" : "Sign in"), msg);
  box.classList.remove("hidden");
}

function drawHandovers(list) {
  const name = id => { const b = navButtons[id]; return b ? b.textContent.replace(/^\d+\s*·\s*/, "") : id; };
  fill(document.getElementById("handovers"), h("div", {}, "Hand-overs"),
    list.map(x => h("div", {}, `${name(x.from)} → ${name(x.to)}: ${x.exists ? "sent " + when(x.updated_at) : "not sent yet"}`)));
}

// ---------------------------------------------------------------- Settings
// A tab for the whole pipeline, one for each stage, one for the models on this computer, and one for accounts.
// Everyone can see Settings; only an admin can change them (the host refuses anyone else, too).
const SET_TABS = [["pipeline", "Whole pipeline"], ["stage1", "1 · News outlets"], ["stage2", "2 · Social media"],
  ["stage3", "3 · Review and writing"], ["computer", "Models on this computer"], ["accounts", "Accounts"]];
const PROVIDERS = [["builtin", "Built-in AI (on this computer)"], ["ollama", "Ollama (on this computer)"],
  ["openai_compat", "OpenAI-compatible server"], ["anthropic", "Anthropic (Claude)"]];
let setTab = null, setFlash = null;

async function drawSettings() {
  const el = document.getElementById("settings");
  if (!setTab) { try { setTab = localStorage.getItem("shell:settings-tab"); } catch (e) { /* ignore */ } }
  if (!SET_TABS.some(([k]) => k === setTab)) setTab = "pipeline";
  let s;
  try { s = await api("/api/settings"); } catch (e) { return fill(el, h("h1", {}, "Settings"), h("div", { class: "status bad" }, e.message)); }
  const admin = !!s.you_can_change, names = Object.fromEntries(s.stages.map(x => [x.id, x.name]));
  const pick = k => { setTab = k; try { localStorage.setItem("shell:settings-tab", k); } catch (e) { /* ignore */ } drawSettings(); };
  const body = h("div");
  fill(el, h("h1", {}, "Settings"),
    admin ? null : h("div", { class: "status" }, "You are signed in as an editor: you can see Settings, but only an admin can change them."),
    h("p", { class: "soft lead" }, "Choose models for the whole pipeline, or give one stage its own. A stage's own choice is marked, and “Apply to every stage” can replace it. Stages never see API keys: they ask Othello for a task, and Othello uses the model chosen here."),
    h("div", { class: "tabs", role: "tablist" }, SET_TABS.map(([k, t]) => h("button", { role: "tab", "aria-selected": String(k === setTab),
      class: k === setTab ? "on" : null, onclick: () => pick(k) }, names[k] || t))),
    setFlash ? h("div", { class: "status" + (setFlash.bad ? " bad" : ""), role: "status" }, setFlash.text) : null,
    body);
  setFlash = null;
  ({ pipeline: pipelineTab, stage1: stageTab, stage2: stageTab, stage3: stageTab, computer: computerTab, accounts: b => {
    const box = h("div", { class: "panel" }, h("h3", {}, "Accounts"), h("div", { class: "soft small" }, "Loading…"));
    fill(b, box); drawAccounts(box);
  } })[setTab](body, s, admin, setTab);
  if (!admin) readOnly(body);
}

// an editor sees every control, switched off (the password change on the Accounts tab stays theirs)
function readOnly(box) {
  box.querySelectorAll("input, select, textarea, button").forEach(x => { if (!x.closest("[data-anyone]")) x.disabled = true; });
}

function savedThen(text, bad) { setFlash = { text, bad }; drawSettings(); }

const field = (label, control, note) => h("div", { class: "field" }, h("div", { class: "label" }, label),
  h("div", {}, control, note ? h("div", { class: "small soft" }, note) : null));
const taskName = (s, t) => { const x = s.tasks[t].replace(/^Stage \d: /, ""); return x[0].toUpperCase() + x.slice(1); };
const specName = sp => sp.provider === "none" ? "done by hand" : `${sp.provider}/${sp.model}`;

// One model: a built-in one (from Othello's list, or a file an admin added), the one chosen now, by hand, or another.
function modelChooser(s, spec, kind, label) {
  const cur = spec.provider === "none" ? "none" : `${spec.provider}/${spec.model}`;
  const fits = s.known.filter(k => kind !== "picture" || k.vision), all = new Set(s.known.map(k => k.id));
  const opt = (v, t) => h("option", { value: v, selected: v === cur || null }, t);
  const provider = h("select", { "aria-label": label + ": where the model comes from" },
    PROVIDERS.map(([v, t]) => h("option", { value: v, selected: v === (spec.provider === "builtin" ? "ollama" : spec.provider) || null }, t)));
  const name = h("input", { "aria-label": label + ": model name", placeholder: "model name, such as llama3.1:8b" });
  const other = h("span", { class: "row hidden" }, provider, name);
  const sel = h("select", { "aria-label": label, onchange: () => other.classList.toggle("hidden", sel.value !== "other") },
    fits.length ? h("optgroup", { label: "Built-in AI (on this computer)" }, fits.map(k => opt(k.id,
      `${k.label} · ${k.id}${k.ready ? "" : k.own ? " · file not found" : " · not downloaded yet"}`))) : null,
    cur !== "none" && !fits.some(k => k.id === cur) ? h("optgroup", { label: all.has(cur) ? "Chosen now (it cannot see pictures)" : "Chosen now" }, opt(cur, cur)) : null,
    opt("none", "No model: done by hand"),
    h("option", { value: "other" }, "Another model (Ollama, an OpenAI-compatible server or Anthropic)…"));
  return {
    el: h("span", { class: "row chooser" }, sel, other),
    value() {
      if (sel.value === "none") return { provider: "none", model: "" };
      if (sel.value === "other") return { provider: provider.value, model: name.value.trim() };
      const i = sel.value.indexOf("/");
      return { provider: sel.value.slice(0, i), model: sel.value.slice(i + 1) };
    },
  };
}

// a task in a stage: it follows the pipeline's model, or has its own
function taskRow(s, task) {
  const m = s.profile.models[task], kind = s.task_kind[task], pipe = s.profile.pipeline[kind];
  const chooser = modelChooser(s, m.follow ? pipe : m, kind, taskName(s, task));
  const mark = h("div", { class: "small" });
  const follow = h("select", { "aria-label": `How “${taskName(s, task)}” chooses its model`, onchange: () => show() },
    h("option", { value: "follow", selected: m.follow || null }, `Same as the pipeline (${specName(pipe)})`),
    h("option", { value: "own", selected: !m.follow || null }, "Its own model"));
  function show() {
    const own = follow.value === "own";
    chooser.el.classList.toggle("hidden", !own);
    mark.className = "small " + (own ? "own" : "soft");
    mark.textContent = own ? "Own choice for this stage" : "Follows the pipeline";
  }
  show();
  return {
    row: h("tr", {}, h("td", {}, taskName(s, task), h("div", { class: "small soft" }, kind === "picture" ? "can be given pictures" : "text")),
      h("td", {}, h("div", { class: "row" }, follow, chooser.el), mark)),
    value: () => follow.value === "follow" ? { follow: true } : { follow: false, ...chooser.value() },
  };
}

const warningsBox = s => s.warnings && s.warnings.length ? h("div", { class: "status bad" }, s.warnings.map(w => h("div", {}, w))) : null;

function pipelineTab(box, s) {
  const text = modelChooser(s, s.profile.pipeline.text, "text", "Model for text tasks");
  const pic = modelChooser(s, s.profile.pipeline.picture, "picture", "Model for picture tasks");
  const replace = h("input", { type: "checkbox" }), msg = h("div", { class: "status hidden" });
  const apply = async () => {
    if (replace.checked && !confirm("Every task in every stage will follow these models, and the stages' own choices will be replaced. Go on?")) return;
    try {
      const r = await api("/api/settings", { pipeline: { text: text.value(), picture: pic.value() }, replace_own: replace.checked });
      savedThen("Saved. Every task that follows the pipeline uses these from its next piece of work." + (r.warnings.length ? " " + r.warnings.join(" ") : ""), r.warnings.length > 0);
    } catch (e) { say(msg, e.message, true); }
  };
  const rows = s.stages.map(st => {
    const tasks = Object.keys(s.tasks).filter(t => s.task_stage[t] === st.id);
    const own = tasks.filter(t => !s.profile.models[t].follow);
    return h("tr", {}, h("td", {}, st.name), h("td", {}, own.length
      ? [h("span", { class: "own" }, `${plural(own.length, "own choice")}: `), own.map(t => `${taskName(s, t).toLowerCase()} uses ${specName(s.profile.models[t])}`).join("; ")]
      : h("span", { class: "soft" }, tasks.length === 2 ? "Both tasks follow the pipeline" : `All ${tasks.length} tasks follow the pipeline`)));
  });
  fill(box, warningsBox(s),
    h("div", { class: "panel" }, h("h3", {}, "Models for every stage"),
      h("p", { class: "small soft" }, "Every task that says “Same as the pipeline” uses these. A stage can give a task its own model on its tab."),
      field("Text tasks", text.el, "Reading articles, comparing, writing and checking."),
      field("Picture tasks", pic.el, "Stage 2, where a post can be read from a screenshot. Only models that can see pictures are listed."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: apply }, "Apply to every stage"),
        h("label", { class: "row small" }, replace, "Also replace the stages' own choices")), msg,
      h("table", { class: "small" }, h("tr", {}, h("th", {}, "Stage"), h("th", {}, "Now")), rows)),
    connectionsPanel(s));
}

function connectionsPanel(s) {
  const ollama = h("input", { class: "wide", value: s.profile.connections.ollama, "aria-label": "Ollama address" });
  const compat = h("input", { class: "wide", value: s.profile.connections.openai_compat, placeholder: "https://…/v1", "aria-label": "OpenAI-compatible address" });
  const akey = h("input", { class: "wide", type: "password", placeholder: s.keys.anthropic, "aria-label": "Anthropic key", autocomplete: "off" });
  const okey = h("input", { class: "wide", type: "password", placeholder: s.keys.openai_compat, "aria-label": "OpenAI-compatible key", autocomplete: "off" });
  const msg = h("div", { class: "status hidden" });
  const save = async () => {
    const keys = {};
    if (akey.value) keys.anthropic = akey.value;
    if (okey.value) keys.openai_compat = okey.value;
    try { await api("/api/settings", { connections: { ollama: ollama.value, openai_compat: compat.value }, keys }); savedThen("Connections and keys saved."); }
    catch (e) { say(msg, e.message, true); }
  };
  return h("div", { class: "panel" }, h("h3", {}, "Connections and keys"),
    field("Ollama address", ollama), field("OpenAI-compatible address", compat),
    field("Anthropic key", akey, "Kept encrypted on this computer. Stages never see keys. Leave it empty to keep the key saved now."),
    field("OpenAI-compatible key", okey),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: save }, "Save connections and keys")), msg);
}

// a stage's tab: its tasks' models and its own settings, saved together
function stageTab(box, s, admin, sid) {
  const tasks = Object.keys(s.tasks).filter(t => s.task_stage[t] === sid), rows = tasks.map(t => taskRow(s, t));
  const spec = s.stage_settings[sid], cur = s.profile.stages[sid], inputs = {}, msg = h("div", { class: "status hidden" });
  const stageName = s.stages.find(x => x.id === sid).name;
  const num = key => {
    const sp = spec[key], i = h("input", { type: "number", class: "num", min: sp.min, max: sp.max, step: 1, value: cur[key], "aria-label": sp.label });
    inputs[key] = { get: () => Number(i.value), set: v => { i.value = v; } };
    return field(sp.label, h("span", { class: "row" }, i, sp.unit ? h("span", {}, sp.unit) : null,
      h("span", { class: "small soft" }, `tested: ${sp.default}, allowed: ${sp.min} to ${sp.max}`)), sp.note);
  };
  const tick = key => {
    const sp = spec[key], i = h("input", { type: "checkbox", checked: cur[key] || null });
    inputs[key] = { get: () => i.checked };
    return field(sp.label, h("label", { class: "row" }, i, "Yes, from the models already set up"), sp.note);
  };
  const save = async () => {
    const models = {}, values = {};
    rows.forEach((r, i) => { models[tasks[i]] = r.value(); });
    for (const [k, x] of Object.entries(inputs)) values[k] = x.get();
    try {
      const r = await api("/api/settings", { models, stages: { [sid]: values } });
      savedThen(`Saved. ${stageName} uses these from its next piece of work.` + (r.warnings.length ? " " + r.warnings.join(" ") : ""), r.warnings.length > 0);
    } catch (e) { say(msg, e.message, true); }
  };
  const parts = [warningsBox(s), h("div", { class: "panel" }, h("h3", {}, "Models"),
    h("table", {}, h("tr", {}, h("th", {}, "Task"), h("th", {}, "Model")), rows.map(r => r.row)),
    sid === "stage1" ? h("div", { class: "small soft" }, "The model tests found Qwen3 4B Instruct 2507 the smallest model that kept quality on real news (v2/eval/RESULTS.md).") : null,
    sid === "stage3" ? tick("writers_pick") : null)];
  if (sid === "stage1") {
    const news = h("div", { class: "panel" }, h("h3", {}, "News search (Clavis)"), h("div", { class: "soft small" }, "Loading…"));
    drawNews(news, admin);
    const keys = ["extra_sources", "found_per_query", "overlap_hours", "overlap_percent"];
    const research = h("details", { class: "panel" }, h("summary", {}, h("strong", {}, "More: research limits")),
      h("p", { class: "small soft" }, "Each value starts at the one chosen in testing. Changing it may lower quality, or cost more model calls."),
      keys.map(num),
      h("button", { onclick: () => { keys.forEach(k => inputs[k].set(spec[k].default)); say(msg, "The tested values are filled in. Press Save to keep them."); } }, "Put back the tested values"));
    parts.push(news, research, h("p", { class: "small soft" }, "News feeds are added in Stage 1 itself, under Sources."));
  }
  if (sid === "stage2") {
    const sp = spec.platforms, boxes = Object.entries(sp.choices).map(([k, t]) => [k, h("input", { type: "checkbox", checked: cur.platforms.includes(k) || null, "aria-label": t })]);
    inputs.platforms = { get: () => boxes.filter(([, b]) => b.checked).map(([k]) => k) };
    parts.push(h("div", { class: "panel" }, h("h3", {}, sp.label),
      h("div", { class: "row" }, boxes.map(([k, b]) => h("label", { class: "row" }, b, sp.choices[k]))),
      h("div", { class: "small soft" }, sp.note)),
      h("p", { class: "small soft" }, "Posts are saved only by a person. Nothing is collected from social media automatically."));
  }
  if (sid === "stage3") {
    const fmt = h("select", { "aria-label": spec.export_format.label }, Object.entries(spec.export_format.choices).map(([k, t]) => h("option", { value: k, selected: k === cur.export_format || null }, t)));
    inputs.export_format = { get: () => fmt.value };
    parts.push(h("div", { class: "panel" }, h("h3", {}, "Writing check"), num("long_sentence"), num("long_quote")),
      h("div", { class: "panel" }, h("h3", {}, "Citations and export"),
        field("Citation style", h("strong", {}, "Author and date (APA 7)"), "The only style built so far."),
        field(spec.export_format.label, fmt, spec.export_format.note)));
  }
  parts.push(h("div", { class: "row" }, h("button", { class: "primary", onclick: save }, `Save the settings for ${stageName}`)), msg);
  fill(box, parts);
}

function computerTab(box, s, admin) {
  const engine = h("div", { class: "panel" }, h("h3", {}, "Built-in AI (on this computer)"), h("div", { class: "soft small" }, "Loading…"));
  const own = h("div", { class: "panel own-files" }, h("h3", {}, "Your own model files"), h("div", { class: "soft small" }, "Loading…"));
  const words = h("div", { class: "panel" }, h("h3", {}, "Headlines in other languages"), h("div", { class: "soft small" }, "Loading…"));
  fill(box, engine, words, own);
  drawTranslator(words, admin);
  drawEngine(engine, admin);
  drawOwn(own, admin);
}

// Your own model files: kept where they are; Othello checks each one, notes its fingerprint, and can try it.
const ownForm = { name: "", path: "", vision: false, projector: "", context: 8192 };
async function drawOwn(box, admin) {
  let r;
  try { r = await api("/api/own-models"); } catch (e) { return fill(box, h("h3", {}, "Your own model files"), h("div", { class: "status bad" }, e.message)); }
  const F = ownForm, j = r.job || {}, msg = h("div", { class: "status hidden" });
  const gb = n => (n / 1024 ** 3).toFixed(1) + " GB";
  if (!j.running && j.result && j.what === "add" && F.name === j.name) Object.assign(F, { name: "", path: "", vision: false, projector: "", context: 8192 });
  const shownAs = h("span", {}, F.name ? `Appears in model lists as builtin/${F.name.trim().toLowerCase()}.` : "Small letters, digits, dots and dashes.");
  const name = h("input", { class: "wide", value: F.name, placeholder: "for example llama-3.2-3b", "aria-label": "Name shown in Othello",
    oninput: e => { F.name = e.target.value; shownAs.textContent = F.name ? `Appears in model lists as builtin/${F.name.trim().toLowerCase()}.` : ""; } });
  const pathInput = (key, label) => h("input", { class: "wide mono", value: F[key], placeholder: "the full path of a .gguf file", "aria-label": label, oninput: e => { F[key] = e.target.value; } });
  const chooseBtn = (input, key) => r.window ? h("button", { onclick: async () => {
    try { const got = await api("/api/files/choose", { near: input.value }); if (got.path) { input.value = F[key] = got.path; } } catch (e) { say(msg, e.message, true); }
  } }, "Choose a file…") : null;
  const path = pathInput("path", "Model file"), proj = pathInput("projector", "Projector file");
  const projRow = h("div", { class: F.vision ? null : "hidden" }, field("Projector file", h("div", { class: "row nowrap" }, proj, chooseBtn(proj, "projector")),
    "A model that sees pictures needs its projector file, often named mmproj….gguf."));
  const vision = h("input", { type: "checkbox", checked: F.vision || null, onchange: e => { F.vision = e.target.checked; projRow.classList.toggle("hidden", !F.vision); } });
  const context = h("input", { type: "number", class: "num", min: 2048, max: 131072, step: 1024, value: F.context, "aria-label": "Context length", oninput: e => { F.context = e.target.value; } });
  const add = async () => {
    try { await api("/api/own-models", { name: F.name, path: F.path, vision: F.vision, projector: F.projector, context: Number(F.context) }); drawOwn(box, admin); }
    catch (e) { say(msg, e.message, true); }
  };
  let job = null;
  if (j.running) {
    job = h("div", { class: "status" }, j.what === "add" ? `Checking ${j.name}: reading the whole file once to note its fingerprint…` : `Trying ${j.name}: the built-in engine is loading it to ask one short question. This can take a minute or two.`);
    if (j.what === "add" && j.total) { const bar = h("div", { class: "bar" }, h("div")); bar.firstChild.style.width = Math.round(100 * j.done / j.total) + "%"; job.append(bar); }
  } else if (j.error) {
    job = h("div", { class: "status bad" }, `${short(j.finished)}: ` + (j.what === "add" ? `${j.name} was not added. ` : "") + j.error);
  } else if (j.result) {
    job = h("div", { class: "status" }, j.what === "add" ? `${short(j.finished)}: ${j.name} is added. It is in every model list as builtin/${j.name}.`
      : `${short(j.finished)}: ${j.name} answered in ${j.result.seconds} s: “${j.result.answer}”`);
  }
  const rows = r.models.map(m => h("tr", {},
    h("td", {}, h("strong", {}, m.id), h("div", { class: "small soft" }, `${m.projector ? "sees pictures" : "text"} · ${m.context.toLocaleString()} tokens · added by ${m.added_by}, ${short(m.added_at)}`),
      m.file_says && (m.file_says.name || m.file_says.licence) ? h("div", { class: "small soft" }, "The file says: " +
        [m.file_says.name, m.file_says.licence ? "licence " + m.file_says.licence : null].filter(Boolean).join(", ")) : null),
    h("td", { class: "small" }, h("code", {}, m.path), h("div", { class: "soft" }, `${gb(m.size)} · fingerprint ${m.sha256.slice(0, 12)}… `,
      m.problem ? h("span", { class: "chip bad" }, m.problem) : h("span", { class: "chip ok" }, "file found")),
      m.projector ? h("div", { class: "soft" }, "Projector: ", h("code", {}, m.projector)) : null,
      m.used_by.length ? h("div", { class: "soft" }, "Settings uses it for: " + m.used_by.join("; ")) : null),
    h("td", { class: "fit" }, h("div", { class: "row" },
      h("button", { class: "small", disabled: j.running || m.problem ? true : null, onclick: async () => {
        try { await api("/api/own-models/try", { name: m.id }); drawOwn(box, admin); } catch (e) { say(msg, e.message, true); } } }, "Try it"),
      h("button", { class: "small", disabled: j.running ? true : null, onclick: async () => {
        if (!confirm(`Remove ${m.id} from Othello? The file stays where it is.`)) return;
        try { await api("/api/own-models/remove", { name: m.id }); drawOwn(box, admin); } catch (e) { say(msg, e.message, true); } } }, "Remove from Othello")))));
  fill(box, h("h3", {}, "Your own model files"),
    h("p", { class: "small" }, "Add a model file you already have on this computer, in GGUF format (the format the built-in engine, llama.cpp, reads). It then appears in every model list, and in Stage 3's list of models to pick. ",
      h("strong", {}, "Only add files from sources you trust, and whose licence lets you use them:"), " the engine runs whatever model it is given."),
    field("Name shown in Othello", name, shownAs),
    field("Model file", h("div", { class: "row nowrap" }, path, chooseBtn(path, "path")),
      (r.window ? "" : "Type or paste the file's full path. ") + "Othello checks that it is a GGUF model file, and notes its size and fingerprint (SHA-256) in the record. The file stays where it is."),
    field("Reads pictures too", h("label", { class: "row" }, vision, "This model can be given pictures")),
    projRow,
    h("details", {}, h("summary", { class: "small" }, "More"),
      field("Context length", h("span", { class: "row" }, context, "tokens"), "How much text the model reads at once. 8192 is what the built-in models use; more needs more memory.")),
    h("div", { class: "row" }, h("button", { class: "primary", disabled: j.running ? true : null, onclick: add }, "Check and add")),
    job, msg,
    h("h3", {}, "Added so far"),
    r.models.length ? h("table", {}, h("tr", {}, h("th", {}, "Name"), h("th", {}, "File"), h("th")), rows)
      : h("p", { class: "small soft" }, "None yet."),
    r.models.length ? h("div", { class: "small soft" }, "“Try it” asks the model one short question, so you can see it answers before a stage uses it. Removing a model from Othello leaves its file where it is.") : null);
  if (!admin) readOnly(box);
  if (j.running) setTimeout(() => { if (box.isConnected) drawOwn(box, admin); }, 1500);
}

async function drawAccounts(box) {
  let r;
  try { r = await api("/api/accounts"); } catch (e) { return fill(box, h("h3", {}, "Accounts"), h("div", { class: "status bad" }, e.message)); }
  const admin = ME && ME.role === "admin";
  const msg = h("div", { class: "status hidden" });
  const u = h("input", { placeholder: "user name" }), n = h("input", { placeholder: "name, as the record shows it" });
  const p = h("input", { type: "password", placeholder: "password (8 characters or more)" });
  const role = h("select", {}, h("option", { value: "editor" }, "editor"), h("option", { value: "admin" }, "admin"));
  const old = h("input", { type: "password", placeholder: "current password" }), fresh = h("input", { type: "password", placeholder: "new password" });
  fill(box, h("h3", {}, "Accounts"),
    h("table", { class: "accounts" }, h("tr", {}, h("th", {}, "User name"), h("th", {}, "Name"), h("th", {}, "Role"), h("th")),
      r.users.map(x => h("tr", {}, h("td", {}, x.username), h("td", {}, x.name), h("td", {}, x.role),
        h("td", {}, admin && x.username !== ME.username ? h("button", { class: "small", onclick: async () => {
          if (!confirm(`Remove ${x.username}'s account? Their entries in the record stay.`)) return;
          try { await api("/api/accounts/remove", { username: x.username }); drawAccounts(box); } catch (e) { say(msg, e.message, true); } } }, "Remove") : null)))),
    admin ? [h("h3", {}, "Add an account"), h("div", { class: "row" }, u, n, p, role,
      h("button", { onclick: async () => { try { await api("/api/accounts", { username: u.value, name: n.value, password: p.value, role: role.value }); drawAccounts(box); } catch (e) { say(msg, e.message, true); } } }, "Add"))]
      : h("p", { class: "small soft" }, "An admin can add accounts."),
    h("h3", {}, "Change your password"), h("div", { class: "row", "data-anyone": "" }, old, fresh,
      h("button", { onclick: async () => { try { await api("/api/account/password", { old: old.value, new: fresh.value }); old.value = fresh.value = ""; say(msg, "Your password is changed."); } catch (e) { say(msg, e.message, true); } } }, "Change")),
    msg);
}

// Clavis, built in: GDELT's 15-minute files (what they cover, the choice, and the credit GDELT's terms ask for)
async function drawNews(box, admin = true) {
  let st;
  try { st = await api("/api/clavis"); } catch (e) { return fill(box, h("h3", {}, "News search (Clavis)"), h("div", { class: "status bad" }, e.message)); }
  const g = st.gdelt_files;
  const when = t => (t || "").slice(0, 16).replace("T", " ");
  const msg = h("div", { class: "status hidden" });
  const choices = [["all", "English and other languages (about 9 MB every 15 minutes while Othello is open)"],
    ["english", "English only (about 4 MB every 15 minutes)"], ["off", "Off (GDELT's search service and the other sources only)"]];
  const radios = choices.map(([v, t]) => h("label", { class: "row" },
    h("input", { type: "radio", name: "gdelt", value: v, checked: st.gdelt_choice === v || null,
      onchange: async () => { try { const r = await api("/api/clavis", { gdelt: v }); say(msg, "Saved. " + r.note); } catch (e) { say(msg, e.message, true); } } }), t));
  fill(box, h("h3", {}, "News search (Clavis)"),
    h("div", { class: "small soft" }, st.built_in ? "Clavis Othello is running, as a program of its own." : "Clavis Othello is not running. The Clavis tab says why."),
    h("p", { class: "small" }, "To find other outlets' reports of an event, Clavis keeps GDELT's 15-minute files of the articles it saw: only each article's address, outlet, headline, time, language and the names found in it, for 4 days. On first start it fills the last 12 hours."),
    g ? h("div", { class: "small" }, g.articles ? `Kept now: ${g.articles.toLocaleString()} articles from ${g.outlets.toLocaleString()} outlets in ${g.languages} language${g.languages === 1 ? "" : "s"}, ${when(g.from)} to ${when(g.to)} UTC.` : "Downloading the first files…",
      g.last_problem ? h("div", { class: "status bad" }, "Last problem: " + g.last_problem) : null)
      : h("div", { class: "small soft" }, st.gdelt_choice === "off" ? "GDELT's files are off." : "GDELT's files are not running now. The choice below takes effect when Othello next starts."),
    radios, h("div", { class: "small soft" }, "Saved as soon as you choose. It takes effect when Othello next starts."), msg,
    h("div", { class: "small soft" }, "Data: ", link("https://www.gdeltproject.org/", "The GDELT Project"), "."));
  if (!admin) readOnly(box);
}

// the headline translator: one model, used for headlines only, downloaded when an admin asks for it
async function drawTranslator(box, admin) {
  let t; try { t = await api("/api/headlines"); } catch (e) { return fill(box, h("h3", {}, "Headlines in other languages"), h("div", { class: "status bad" }, e.message)); }
  const d = t.download, gb = n => (n / 1e9).toFixed(1) + " GB";
  const act = what => async () => { try { await api("/api/headlines", { what }); } catch (e) { alert(e.message); } drawTranslator(box, admin); };
  fill(box, h("h3", {}, "Headlines in other languages"),
    h("p", { class: "small" }, "Othello can translate headlines into English on this computer. Only headlines are translated, nothing else, and the original always stays beside the translation. The translator runs only while there are new headlines, and never at the same time as the writing model. It is a machine: check the original before you rely on it."),
    h("div", { class: "small soft" }, `Model: ${t.model}, by Google, licence ${t.licence}, `, link(t.source, "from Hugging Face"), `. Download: ${gb(t.size)}. While it works it needs about 4 to 6 GB of memory.`),
    d.running ? h("div", { class: "status" }, `Downloading: ${gb(d.bytes)} of ${gb(t.size)}. `, admin ? h("button", { onclick: act("cancel") }, "Stop") : null) : null,
    d.error ? h("div", { class: "status bad" }, d.error) : null,
    d.running ? null : h("div", { class: "row" }, h("span", { class: "chip" + (t.ready ? " ok" : "") }, t.ready ? "ready" : "not downloaded"),
      !admin ? null : t.ready ? h("button", { onclick: () => { if (confirm("Remove the translator from this computer? Translations already made are kept.")) act("remove")(); } }, "Remove") : h("button", { class: "primary", onclick: act("download") }, d.bytes ? "Go on with the download" : "Download")));
  if (d.running) setTimeout(() => { if (box.isConnected) drawTranslator(box, admin); }, 1500);
}

async function drawEngine(box, admin = true) {
  let st;
  try { st = await api("/api/engine"); } catch (e) { return fill(box, h("h3", {}, "Built-in AI"), h("div", { class: "status bad" }, e.message)); }
  const d = st.download || {};
  const gb = n => (n / 1024 ** 3).toFixed(1) + " GB";
  fill(box, h("h3", {}, "Built-in AI (on this computer)"),
    h("div", { class: "small soft" }, st.engine.found ? "The engine (llama.cpp) is ready." : "The engine (llama.cpp's llama-server) was not found. The downloadable Othello app includes it; when running from source, install llama.cpp (for example with Homebrew), or choose Ollama or an API on the Whole pipeline tab."),
    d.running ? h("div", { class: "status" }, `Downloading ${d.current || ""}: ${gb(d.done || 0)} of ${gb(d.total || 0)}`,
      h("button", { onclick: async () => { await api("/api/engine/cancel", {}); drawEngine(box); } }, "Stop")) : null,
    d.error ? h("div", { class: "status bad" }, d.error) : null,
    h("table", {}, st.models.filter(m => m.role === "chat").map(m => h("tr", {},
      h("td", {}, h("strong", {}, m.name), h("div", { class: "small soft" }, m.about), h("div", { class: "small soft" }, `In model lists as builtin/${m.id} · ${gb(m.size)} · ${m.licence}`)),
      h("td", { class: "fit" }, m.downloaded ? h("span", { class: "chip ok" }, "downloaded") :
        h("button", { disabled: d.running || null, onclick: async () => { try { await api("/api/engine/download", { models: [m.id] }); } catch (e) { alert(e.message); } drawEngine(box); } }, "Download"))))));
  if (!admin) readOnly(box);
  if (d.running) setTimeout(() => { if (box.isConnected) drawEngine(box, admin); }, 2000);
}

async function drawRecord() {
  const el = document.getElementById("record");
  const r = await api("/api/record");
  fill(el, h("h1", {}, "Record"),
    h("p", { class: r.check.ok ? "soft" : "status bad" }, r.check.ok ? `The record is unbroken (${r.check.entries} entries). Each stage keeps its own record too.` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "Who"), h("th", {}, "What"), h("th", {}, "Details")),
      r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action),
        h("td", { class: "small soft" }, JSON.stringify(e.details))))));
}

boot().catch(e => document.body.appendChild(h("div", { class: "status bad" }, "Othello could not start: " + e.message)));
