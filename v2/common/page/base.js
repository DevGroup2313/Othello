// Shared by every Othello page: the page's key, API calls, and building elements without inserting raw HTML.
"use strict";
const TOKEN = (document.querySelector('meta[name="token"]') || {}).content || "";

async function api(path, body) {
  const opts = { method: body === undefined ? "GET" : "POST", headers: { "X-Token": TOKEN } };
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) throw new Error(data.error || data.refused || ("HTTP " + r.status));
  return data;
}

// h("div", {class: "x", onclick: fn}, "text", child...) — text is always text, never markup.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.appendChild(typeof kid === "object" ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

// Every outside link in Othello is made here, and it opens in the Clavis tab, inside Othello's window. It has no href,
// so no browser has an address of its own to open: not with a middle press, a key held down or the right-press menu.
function link(url, text) {
  if (!/^https?:\/\//i.test(url || "")) return h("span", {}, text || url || "");
  const go = ev => { ev.preventDefault(); ev.stopPropagation(); openInClavis(url); };
  return h("a", { class: "out", role: "link", tabindex: "0", title: url + "\nOpens in the Clavis tab", "data-url": url, onclick: go,
    onauxclick: ev => { if (ev.button === 1) go(ev); }, onkeydown: ev => { if (ev.key === "Enter") go(ev); } }, text || url);
}
// a stage's page asks the shell around it; the shell has the tab itself
function openInClavis(url) {
  if (typeof ClavisTab !== "undefined") ClavisTab.open(url);
  else if (window.parent !== window) window.parent.postMessage({ othello: "open-link", url }, "*");
}

function fill(el, ...kids) { el.replaceChildren(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false)); }

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(d) ? String(iso) : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function tabs(container, names, onChange) {
  const bar = h("div", { class: "tabs" });
  const buttons = names.map(([id, label]) => h("button", { onclick: () => pick(id) }, label));
  function pick(id) {
    names.forEach(([nid], i) => buttons[i].classList.toggle("on", nid === id));
    try { localStorage.setItem("tab:" + location.port, id); } catch (e) { /* private window */ }
    onChange(id);
  }
  buttons.forEach(b => bar.appendChild(b));
  container.appendChild(bar);
  let start = names[0][0];
  try { start = localStorage.getItem("tab:" + location.port) || start; } catch (e) { /* ignore */ }
  if (!names.some(([id]) => id === start)) start = names[0][0];
  return { pick, start };
}

function say(el, text, bad) { fill(el, text); el.className = "status" + (bad ? " bad" : ""); el.classList.toggle("hidden", !text); }

// a time, short: "9:24 PM" today ("today 9:24 PM" beside other dates), "Dec 22, 9:24 PM" on another day
function short(iso, sayToday) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const today = new Date().toDateString() === d.toDateString();
  return today ? (sayToday ? "today " : "") + d.toLocaleTimeString([], { timeStyle: "short" })
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;

// an outlet's short name: the name you typed for its feed, otherwise its web address
const outletName = o => o.name || o.domain;

// Turns an outlet's web address into the name to show: the name you typed for its feed, otherwise the address.
// Each list is either [{domain, name}] or {domain: name}. A model may write "www.bbc.co.uk": that still matches.
function namer(...lists) {
  const key = d => String(d || "").trim().toLowerCase().replace(/^www\./, "");
  const m = new Map();
  for (const l of lists) {
    const pairs = Array.isArray(l) ? l.map(o => [o && o.domain, o && (o.name || o.outlet_name)]) : Object.entries(l || {});
    for (const [d, n] of pairs) if (d && n) m.set(key(d), n);
  }
  return d => m.get(key(d)) || d;
}
// an outlet chip: its name, with the web address shown on hover
// What stands beside every source: the headline in English, then the original with its language, and the outlet's country.
// Nothing is guessed: a language or a country that is not known says so.
function headline(a, title, onCorrect) {
  const text = title !== undefined ? title : a.headline, en = a.headline_en, other = a.headline_code && a.headline_code !== "en";
  const by = a.translated_by === "MADLAD-400 3B" ? "machine translation" : en ? "translated by " + a.translated_by : null;
  return h("div", { class: "headline" }, link(a.url, en || text || a.url),
    en ? h("div", { class: "small original" }, "Original: ", h("span", { lang: a.headline_code || null, dir: "auto" }, text)) : null,
    h("div", { class: "small soft whence" }, h("span", { title: a.language_from ? "Language: " + a.language_from : null }, a.headline_language || "language not checked yet"),
      " · ", h("span", { title: a.country_from ? "Country: " + (a.country_from === "Wikidata" ? "as Wikidata records it" : /^Othello's/.test(a.country_from) ? "from " + a.country_from : "entered by " + a.country_from) : "No country is known for this outlet. It can be added under Outlets." },
        a.country || "country unknown"),
      by ? [" · ", h("span", { title: a.translated_by === "MADLAD-400 3B" ? "Translated on this computer by MADLAD-400 3B. It can be wrong: check the original." : null }, by)]
        : other ? [" · ", a.translation_note ? "no translation" : "not translated yet"] : null,
      onCorrect && other ? [" · ", correctTranslation(a, text, onCorrect)] : null),
    a.translation_note && en ? h("div", { class: "small" }, h("span", { class: "chip warn" }, a.translation_note)) : null);
}
// the short form, where only a link to the report is shown
const whence = a => h("span", { class: "soft" }, " · ", a.headline_language || "language not checked yet", " · ", a.country || "country unknown");
function correctTranslation(a, text, save) {
  const open = h("button", { class: "link small", onclick: () => {
    const box = h("input", { class: "grow", value: a.headline_en || "", "aria-label": "The headline in English" });
    open.replaceWith(h("span", { class: "row" }, box, aiDraft(box, "english", text, () => ({ text })),
      h("button", { class: "small", onclick: () => { save(text, box.value, aiModel("english", text)); aiSaved("english", text); } }, "Save")));
    box.focus(); } }, a.headline_en ? "correct it" : "write it in English");
  return open;
}
// an event is named after one of its headlines
const titleNote = e => e.title_original ? h("div", { class: "small soft" }, "Original: ", h("span", { dir: "auto" }, e.title_original), " · " + (e.title_language || "")) : null;
const outletAt = o => outletName(o) + " · " + (o.country || "country unknown");
const outletChip = (nm, d) => h("span", { class: "chip", title: d }, nm(d));

// ---------------------------------------------------------------- "Draft with AI"
// A model writes a first draft into one box, and the words appear as it writes. Nothing is saved: the person reads and
// changes the text, then saves as always. What is known of a draft is kept here, so it survives a redraw of the page.
const aiDrafts = new Map();           // "field:key" -> {id, busy, note, text, before, model, error}
const aiKey = (field, key) => field + ":" + (key ?? "");
function aiDraft(box, field, key, data) {
  const k = aiKey(field, key), d = aiDrafts.get(k) || {};
  aiDrafts.set(k, d);
  const button = h("button", { type: "button", class: "small ai", title: "A model writes a first draft here. You read it and change it before you save.", onclick: () => start() }, "Draft with AI");
  const line = h("span", { class: "small ai-line", role: "status" });
  d.put = text => { box.value = text; box.dispatchEvent(new Event("input")); box.scrollTop = box.scrollHeight; };
  d.show = () => {
    box.readOnly = !!d.busy; button.disabled = !!d.busy; box.classList.toggle("writing", !!d.busy);
    line.classList.toggle("bad", !!d.error);
    fill(line, d.busy ? (d.text ? "Writing…" : (d.note || "Asking the model") + "…")
      : d.error ? [d.error, d.text ? " What it had written is in the box." : null, d.text ? back() : null]
      : d.model ? [`Drafted by ${d.model}. Read it and change it before you save. `, back()] : null);
  };
  const back = () => h("button", { type: "button", class: "link small", onclick: () => { d.put(d.before || ""); d.model = d.error = d.text = null; d.show(); } }, d.before ? "Put back what was there" : "Clear it");
  async function start() {
    Object.assign(d, { busy: true, before: box.value, text: "", note: null, model: null, error: null });
    d.show();
    try { d.id = (await api("/api/ai-draft", { field, key: String(key ?? ""), now: d.before, ...(data ? data() : {}) })).id; }
    catch (e) { Object.assign(d, { busy: false, error: e.message }); return d.show(); }
    aiFollow(d, 0);
  }
  box.addEventListener("input", () => { if (!d.busy && (d.model || d.error)) d.text = box.value; });
  if (d.text) box.value = d.text;       // the page was drawn again meanwhile
  d.show();
  return h("span", { class: "row ai-draft" }, button, line);
}
async function aiFollow(d, missed) {
  let r = null;
  try { r = await api("/api/ai-draft"); missed = 0; } catch (e) { if (++missed > 10) Object.assign(d, { busy: false, error: e.message }); }
  if (r) {
    const mine = r.last && r.last.id === d.id ? r.last : r.current && r.current.id === d.id ? r.current : null;
    if (!mine) Object.assign(d, { busy: false, error: "The draft was lost, because this stage was started again. Press “Draft with AI” once more." });
    else {
      d.note = mine.message;
      if (mine.text && mine.text !== d.text) { d.text = mine.text; d.put(d.text); }
      if (mine.status === "done") { Object.assign(d, { busy: false, text: mine.result.text, model: mine.result.model }); d.put(d.text);
        if (mine.result.cut_off) d.model += " (it reached its length limit, so the end is missing)"; }
      if (mine.status === "failed") Object.assign(d, { busy: false, error: mine.error });
    }
  }
  d.show();
  if (d.busy) setTimeout(() => aiFollow(d, missed), 200);
}
// for saving: which model drafted what stands in the box (null if none), and forgetting the draft once it is saved
const aiModel = (field, key) => (aiDrafts.get(aiKey(field, key)) || {}).model || null;
const aiSaved = (field, key) => { aiDrafts.delete(aiKey(field, key)); };

// one line of a stage's record. An AI draft shows its model and version, with the exact prompt folded under it.
function recordDetails(e) {
  const d = e.details || {};
  if (e.action !== "ai_draft") return JSON.stringify(d);
  return [`${d.box}: drafted by ${d.model}. Version: ${d.version}.` + (d.event ? ` Event ${d.event}.` : ""),
    h("details", {}, h("summary", {}, "The prompt, and what the model wrote"), h("pre", { class: "prompt" }, d.prompt.system + "\n\n" + d.prompt.user), h("pre", { class: "prompt" }, d.text))];
}
