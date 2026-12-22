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

async function boot() {
  const cfg = await api("/api/config");
  const nav = document.getElementById("stages");
  for (const st of cfg.stages) {
    const b = h("button", { onclick: () => show(st.id) }, h("span", { class: "dot" + (st.running ? " on" : "") }), st.name);
    navButtons[st.id] = b; nav.appendChild(b);
    if (st.url) {
      const f = h("iframe", { src: st.url, title: st.name, class: "hidden",
        sandbox: "allow-scripts allow-forms allow-same-origin allow-popups allow-popups-to-escape-sandbox" });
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

function drawHandovers(list) {
  fill(document.getElementById("handovers"), h("div", {}, "Hand-over files"),
    list.map(x => h("div", {}, `${x.from} → ${x.to}: ${x.exists ? "sent " + x.updated : "not yet"}`)));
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
  fill(el, h("h1", {}, "Settings"),
    h("p", { class: "soft" }, "Each task can use a different model. Stages never see API keys: they ask Othello for a task and Othello uses the model chosen here. The model tests (see the README) say which is the smallest that does each task well."),
    h("div", { class: "panel" }, h("table", {}, h("tr", {}, h("th", {}, "Task"), h("th", {}, "Model from"), h("th", {}, "Model")), rows)),
    h("div", { class: "panel" }, h("h3", {}, "Connections"), h("label", {}, "Ollama address"), ollama,
      h("label", {}, "OpenAI-compatible address"), compat, h("h3", {}, "Keys (kept encrypted on this computer)"), akey, okey),
    save, msg);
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
