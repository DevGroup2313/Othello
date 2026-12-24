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
    h("button", { onclick: async () => { try { await api("/api/account/signout", {}); } catch (e) { /* ignore */ } location.reload(); } }, "Sign out"));
  const cfg = await api("/api/config");
  const nav = document.getElementById("stages");
  for (const st of cfg.stages) {
    const b = h("button", { onclick: () => show(st.id) }, h("span", { class: "dot" + (st.running ? " on" : "") }), st.name);
    navButtons[st.id] = b; nav.appendChild(b);
    if (st.url) {
      const f = h("iframe", { src: st.url, title: st.name, class: "hidden",
        sandbox: "allow-scripts allow-forms allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-downloads" });
      frames[st.id] = f; document.getElementById("frames").appendChild(f);
    }
  }
  for (const b of document.querySelectorAll("#nav [data-view]")) { navButtons[b.dataset.view] = b; b.onclick = () => show(b.dataset.view); }
  drawHandovers(cfg.handovers);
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

async function drawSettings() {
  const el = document.getElementById("settings");
  const s = await api("/api/settings");
  const providers = [["builtin", "Built-in AI (on this computer)"], ["ollama", "Ollama (on this computer)"],
    ["openai_compat", "OpenAI-compatible server"], ["anthropic", "Anthropic (Claude)"], ["none", "No model: done by hand"]];
  const rows = Object.entries(s.tasks).map(([task, label]) => {
    const spec = s.profile.models[task];
    const sel = h("select", { "data-task": task }, providers.map(([v, t]) => h("option", { value: v, selected: v === spec.provider }, t)));
    const model = h("input", { "data-model": task, value: spec.model, placeholder: "model name" });
    return h("tr", {}, h("td", {}, label), h("td", {}, sel), h("td", {}, model));
  });
  const ollama = h("input", { class: "wide", value: s.profile.connections.ollama });
  const compat = h("input", { class: "wide", value: s.profile.connections.openai_compat, placeholder: "https://…/v1" });
  const akey = h("input", { class: "wide", type: "password", placeholder: "Anthropic key: " + s.keys.anthropic });
  const okey = h("input", { class: "wide", type: "password", placeholder: "OpenAI-compatible key: " + s.keys.openai_compat });
  const msg = h("div", { class: "status hidden" });
  const save = h("button", { class: "primary", onclick: async () => {
    const models = {};
    el.querySelectorAll("select[data-task]").forEach(x => { models[x.dataset.task] = { provider: x.value,
      model: el.querySelector(`input[data-model="${x.dataset.task}"]`).value }; });
    const keys = {};
    if (akey.value) keys.anthropic = akey.value;
    if (okey.value) keys.openai_compat = okey.value;
    try { await api("/api/settings", { models, connections: { ollama: ollama.value, openai_compat: compat.value }, keys });
      say(msg, "Saved."); akey.value = okey.value = ""; } catch (e) { say(msg, e.message, true); }
  } }, "Save");
  const engineBox = h("div", { class: "panel" }, h("h3", {}, "Built-in AI (on this computer)"), h("div", { class: "soft small" }, "Loading…"));
  drawEngine(engineBox);
  const newsBox = h("div", { class: "panel" }, h("h3", {}, "News search (Clavis)"), h("div", { class: "soft small" }, "Loading…"));
  drawNews(newsBox);
  const accountsBox = h("div", { class: "panel" }, h("h3", {}, "Accounts"), h("div", { class: "soft small" }, "Loading…"));
  drawAccounts(accountsBox);
  if (ME && ME.role !== "admin") { save.disabled = true; save.title = "Only an admin can change Settings"; }
  fill(el, h("h1", {}, "Settings"),
    ME && ME.role !== "admin" ? h("div", { class: "status" }, "You are signed in as an editor: only an admin can change Settings.") : null,
    h("p", { class: "soft" }, "Each task can use a different model. Stages never see API keys: they ask Othello for a task and Othello uses the model chosen here. The model tests (see the README) say which is the smallest that does each task well."),
    h("div", { class: "panel" }, h("table", {}, h("tr", {}, h("th", {}, "Task"), h("th", {}, "Model from"), h("th", {}, "Model")), rows)),
    h("div", { class: "panel" }, h("h3", {}, "Connections"), h("label", {}, "Ollama address"), ollama,
      h("label", {}, "OpenAI-compatible address"), compat, h("h3", {}, "Keys (kept encrypted on this computer)"), akey, okey),
    save, msg, engineBox, newsBox, accountsBox);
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
    h("h3", {}, "Change your password"), h("div", { class: "row" }, old, fresh,
      h("button", { onclick: async () => { try { await api("/api/account/password", { old: old.value, new: fresh.value }); old.value = fresh.value = ""; say(msg, "Your password is changed."); } catch (e) { say(msg, e.message, true); } } }, "Change")),
    msg);
}

// Clavis, built in: GDELT's 15-minute files (what they cover, the choice, and the credit GDELT's terms ask for)
async function drawNews(box) {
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
    h("div", { class: "small soft" }, st.built_in ? "Clavis is built in and running." : "Clavis is not running: its files may be missing (git submodule update --init)."),
    h("p", { class: "small" }, "To find other outlets' reports of an event, Clavis keeps GDELT's 15-minute files of the articles it saw: only each article's address, outlet, headline, time, language and the names found in it, for 4 days. On first start it fills the last 12 hours."),
    g ? h("div", { class: "small" }, g.articles ? `Kept now: ${g.articles.toLocaleString()} articles from ${g.outlets.toLocaleString()} outlets in ${g.languages} language${g.languages === 1 ? "" : "s"}, ${when(g.from)} to ${when(g.to)} UTC.` : "Downloading the first files…",
      g.last_problem ? h("div", { class: "status bad" }, "Last problem: " + g.last_problem) : null) : h("div", { class: "small soft" }, "GDELT's files are off."),
    radios, msg,
    h("div", { class: "small soft" }, "Data: ", link("https://www.gdeltproject.org/", "The GDELT Project"), "."));
}

async function drawEngine(box) {
  let st;
  try { st = await api("/api/engine"); } catch (e) { return fill(box, h("h3", {}, "Built-in AI"), h("div", { class: "status bad" }, e.message)); }
  const d = st.download || {};
  const gb = n => (n / 1024 ** 3).toFixed(1) + " GB";
  fill(box, h("h3", {}, "Built-in AI (on this computer)"),
    h("div", { class: "small soft" }, st.engine.found ? "The engine (llama.cpp) is ready." : "The engine (llama.cpp's llama-server) was not found. The downloadable Othello app includes it; when running from source, install llama.cpp (for example with Homebrew) or choose Ollama or an API above."),
    d.running ? h("div", { class: "status" }, `Downloading ${d.current || ""}: ${gb(d.done || 0)} of ${gb(d.total || 0)}`,
      h("button", { onclick: async () => { await api("/api/engine/cancel", {}); drawEngine(box); } }, "Stop")) : null,
    d.error ? h("div", { class: "status bad" }, d.error) : null,
    h("table", {}, st.models.filter(m => m.role === "chat").map(m => h("tr", {},
      h("td", {}, h("strong", {}, m.name), h("div", { class: "small soft" }, m.about), h("div", { class: "small soft" }, `Model name for Settings: ${m.id} · ${gb(m.size)} · ${m.licence}`)),
      h("td", { class: "fit" }, m.downloaded ? h("span", { class: "chip ok" }, "downloaded") :
        h("button", { disabled: d.running || null, onclick: async () => { try { await api("/api/engine/download", { models: [m.id] }); } catch (e) { alert(e.message); } drawEngine(box); } }, "Download"))))));
  if (d.running) setTimeout(() => drawEngine(box), 2000);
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
