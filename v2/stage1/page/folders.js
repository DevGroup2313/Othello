"use strict";
// The Headlines tab: folders at the left, one page of headlines at the right. The folders and what they mean are in
// v2/stage1/folders.py. Only one page of headlines is ever here, however many are kept.
const H = { place: "all", tree: null, find: {}, only: false, stack: [], picked: new Set(), open: new Set(), allEvents: false, mode: null, note: null };
const FIND = ["words", "outlet", "country", "language", "from", "to", "event"];
const finding = () => FIND.some(k => H.find[k]);
const count = n => Number(n || 0).toLocaleString();
const localDay = s => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d || 1); };
const monthName = m => localDay(m).toLocaleDateString([], { month: "long", year: "numeric" });
function dayName(d) {
  const day = localDay(d), ago = Math.round((new Date().setHours(0, 0, 0, 0) - day) / 864e5);
  const name = day.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  return ago === 0 ? "Today, " + name : ago === 1 ? "Yesterday, " + name : name;
}

// a folder's name, also in a list that searches every folder; a folder that is gone gives null
function placeName(place) {
  const [kind, key] = [place.split(":")[0], place.slice(place.indexOf(":") + 1)], t = H.tree;
  if (kind === "all") return "All headlines";
  if (kind === "day") return dayName(key);
  if (kind === "month") return monthName(key);
  const f = (kind === "own" ? t.own : t.events).find(x => String(x.id) === key);
  return f ? f.name || f.title : null;
}

async function headlines() {
  const typing = document.activeElement && document.activeElement.id === "find-words" ? document.activeElement.selectionStart : null;
  H.tree = await api("/api/folders");
  if (placeName(H.place) === null) { H.place = "all"; H.stack = []; }
  if (!H.open.size && H.tree.months.length) H.open.add(H.tree.months[0].month);
  const list = h("div", { id: "folder-list" });
  fill(view, languagesLine(), h("div", { class: "folders" }, h("nav", { class: "panel tree", "aria-label": "Folders" }), h("div", { class: "folder-main" }, findBar(), h("div", { id: "folder-tools" }), list)), byHand());
  drawTree();
  await drawList();
  if (typing !== null) { const box = document.getElementById("find-words"); box.focus(); box.setSelectionRange(typing, typing); }
}

function go(place) { Object.assign(H, { place, stack: [], mode: null, note: null }); H.picked.clear(); if (!finding()) H.only = false; else H.only = place !== "all"; drawFindScope(); drawTree(); return drawList(); }

function drawTree() {
  const t = H.tree, nav = view.querySelector(".tree"); if (!nav) return;
  const item = (place, name, n, cls) => h("button", { class: "place" + (cls ? " " + cls : "") + (H.place === place ? " on" : ""), "aria-current": H.place === place ? "true" : null, title: name, onclick: () => go(place) },
    h("span", { class: "grow" }, name), h("span", { class: "n" }, count(n)));
  const events = H.allEvents ? t.events : t.events.slice(0, 15);
  fill(nav, item("all", "All headlines", t.all),
    h("div", { class: "tree-head" }, "Your folders", h("button", { class: "small", onclick: () => mode("new") }, "New folder")),
    t.own.length ? t.own.map(f => item("own:" + f.id, f.name, f.n)) : h("div", { class: "small soft" }, "None yet. Headlines you move into one stay there."),
    h("div", { class: "tree-head" }, "By date"),
    t.months.length ? t.months.map(m => { const open = H.open.has(m.month); return [h("div", { class: "month" },
      h("button", { class: "fold", "aria-expanded": String(open), "aria-label": (open ? "Close " : "Open ") + monthName(m.month), onclick: () => { open ? H.open.delete(m.month) : H.open.add(m.month); if (!H.open.size) H.open.add(""); drawTree(); } }, open ? "▾" : "▸"),
      item("month:" + m.month, monthName(m.month), m.n)), open ? m.days.map(d => item("day:" + d.day, dayName(d.day), d.n, "day")) : null]; }) : h("div", { class: "small soft" }, "Filled when headlines are collected."),
    h("div", { class: "tree-head", title: "These headlines also stay in their own folders" }, "By event"),
    t.events.length ? events.map(e => item("event:" + e.id, e.title, e.n)) : h("div", { class: "small soft" }, "Filled by step 2, Find events."),
    t.events.length > 15 ? h("button", { class: "link small", onclick: () => { H.allEvents = !H.allEvents; drawTree(); } }, H.allEvents ? "Show fewer" : `Show all ${count(t.events.length)}`) : null);
}

// ---------------------------------------------------------------- search and filters
let findTimer = null;
function findBar() {
  const t = H.tree, set = (k, v) => { const was = finding(); if (v) H.find[k] = v; else delete H.find[k]; H.stack = []; H.picked.clear(); H.mode = H.note = null; if (!was) H.only = false; drawFindScope(); drawList(); };
  const words = h("input", { id: "find-words", type: "search", class: "grow", placeholder: "Search headlines, in the original or in English", "aria-label": "Search headlines", value: H.find.words || "", oninput: () => { clearTimeout(findTimer); findTimer = setTimeout(() => set("words", words.value.trim()), 300); } });
  const pick = (k, label, options) => { const s = h("select", { "aria-label": label, onchange: () => set(k, s.value) }, h("option", { value: "" }, label), options.map(([v, n]) => h("option", { value: v }, n))); s.value = H.find[k] || ""; return s; };
  const date = (k, label) => { const d = h("input", { type: "date", value: H.find[k] || "", onchange: () => set(k, d.value) }); return h("label", { class: "small soft" }, label + " ", d); };
  const bar = h("div", { class: "panel find" }, h("div", { class: "row" }, words, h("button", { onclick: () => { H.find = {}; H.stack = []; H.only = false; headlines(); } }, "Clear")),
    h("div", { class: "row" }, pick("outlet", "Any source", t.outlets.map(o => [o.id, outletName(o)])), pick("country", "Any country", [...t.countries.map(c => [c, c]), ["unknown", "Country unknown"]]),
      pick("language", "Any language", [...t.languages.map(l => [l, l]), ["unchecked", "Not checked yet"]]), pick("event", "In an event or not", [["any", "In an event"], ["none", "In no event"]]), h("span", { class: "row dates" }, date("from", "From"), date("to", "to"))),
    h("div", { id: "find-scope", class: "small" }));
  bar.addEventListener("input", ev => ev.stopPropagation());      // a search is not something to lose: the page may be drawn again
  setTimeout(drawFindScope);
  return bar;
}
function drawFindScope() {
  const el = document.getElementById("find-scope"); if (!el) return;
  if (!finding()) return fill(el);
  if (H.place === "all") return fill(el, h("span", { class: "soft" }, "Searching all folders."));
  const box = h("input", { type: "checkbox", onchange: () => { H.only = box.checked; H.stack = []; H.picked.clear(); drawList(); } }); box.checked = H.only;
  fill(el, h("label", {}, box, ` Only in “${placeName(H.place)}”`), h("span", { class: "soft" }, H.only ? "" : " · Searching all folders."));
}

// ---------------------------------------------------------------- one page of headlines
let listAsked = 0;
async function drawList() {
  const mine = ++listAsked, q = new URLSearchParams(H.find), after = H.stack[H.stack.length - 1];
  const place = finding() && !H.only ? "all" : H.place;
  q.set("folder", place); if (after) q.set("after", after.after);
  let got; const list = () => document.getElementById("folder-list");
  try { got = await api("/api/articles?" + q); } catch (e) { if (mine === listAsked && list()) fill(list(), h("div", { class: "status bad" }, e.message)); return; }
  if (mine !== listAsked || !list()) return;             // a newer search has overtaken this one, or another tab is open
  if (!after) H.total = got.total;
  const first = H.stack.length * got.size, rows = got.articles;
  H.shown = rows.map(a => a.id); for (const id of [...H.picked]) if (!H.shown.includes(id)) H.picked.delete(id);
  const pager = () => H.total > got.size ? h("div", { class: "row pager" }, h("button", { disabled: !H.stack.length, onclick: () => turn(() => H.stack.pop()) }, "Newer"),
    h("span", { class: "small soft" }, `${count(first + 1)} to ${count(first + rows.length)} of ${count(H.total)}`), h("button", { disabled: !got.next, onclick: () => turn(() => H.stack.push({ after: got.next })) }, "Older")) : null;
  const all = h("input", { type: "checkbox", "aria-label": "Select every headline on this page", onchange: () => { for (const b of list().querySelectorAll("td input[type=checkbox]")) b.checked = all.checked; H.picked = new Set(all.checked ? H.shown : []); drawTools(); } });
  all.checked = rows.length > 0 && rows.every(a => H.picked.has(a.id));
  const elsewhere = place === "all" || place.startsWith("event:");
  fill(list(), h("div", { class: "row list-head" }, h("h2", { class: "grow" }, finding() ? `Found ${plural(H.total, "headline").replace(/^\d+/, count(H.total))}` : placeName(H.place)), pager()),
    rows.length ? h("table", { class: "heads" }, h("tr", {}, h("th", { class: "fit" }, all), h("th", { class: "name" }, "Outlet"), h("th", {}, "Headline"), h("th", { class: "nowrap" }, "Time"), elsewhere ? h("th", {}, "Folder") : null, h("th", {}, "Event")),
      rows.map(a => { const box = h("input", { type: "checkbox", "aria-label": "Select: " + (a.headline_en || a.headline), onchange: () => { box.checked ? H.picked.add(a.id) : H.picked.delete(a.id); all.checked = H.picked.size === rows.length; drawTools(); } }); box.checked = H.picked.has(a.id);
        const home = a.folder_id ? "own:" + a.folder_id : "day:" + a.day;
        return h("tr", {}, h("td", { class: "fit" }, box), h("td", { class: "name", title: a.outlet }, a.outlet_name || a.outlet), h("td", {}, headline(a, undefined, correct)),
          h("td", { class: "small nowrap" }, a.day_is === "published" ? short(a.sort_at) : h("span", { title: "Its source gave no usable date, so it is filed by the day it was collected." }, "collected", h("br"), short(a.sort_at))),
          elsewhere ? h("td", { class: "small" }, h("button", { class: "link small", onclick: () => { H.find = {}; H.place = home; H.stack = []; H.open.add(a.day.slice(0, 7)); headlines(); } }, a.folder || localDay(a.day).toLocaleDateString([], { month: "short", day: "numeric" }))) : null,
          h("td", { class: "small" }, a.event_id ? h("a", { href: "#", title: a.event_title, onclick: ev => { ev.preventDefault(); focusEvent = a.event_id; T.pick("events"); } }, a.event_title.length > 48 ? a.event_title.slice(0, 47).trimEnd() + "…" : a.event_title) : "")); }))
      : h("p", { class: "soft" }, finding() ? "No headline matches. Try fewer words or filters." : H.tree.all ? "This folder is empty." : "No headlines yet. Use step 1 above."),
    rows.length > 10 ? pager() : null);
  drawTools();
}
async function turn(change) { change(); H.picked.clear(); await drawList(); const el = document.querySelector(".list-head"); if (el && el.getBoundingClientRect().top < 0) el.scrollIntoView(); }

// ---------------------------------------------------------------- what can be done with a folder, or with the headlines selected
function mode(m) { H.mode = m; H.note = null; drawTools(); const f = document.querySelector("#folder-tools input, #folder-tools select"); if (f && m) f.focus(); }
async function act(path, body, told, then) {
  try { const r = await api(path, body); H.mode = null; H.note = { text: told(r) }; if (then) then(r); H.stack = []; H.picked.clear(); await headlines(); }
  catch (e) { H.note = { text: e.message, bad: true }; drawTools(); }
}
function drawTools() {
  const el = document.getElementById("folder-tools"); if (!el) return;
  const kind = H.place.split(":")[0], key = H.place.slice(kind.length + 1), own = H.tree.own, n = H.picked.size, ids = [...H.picked], name = placeName(H.place);
  const cancel = h("button", { onclick: () => mode(null) }, "Cancel"), heads = k => plural(k, "headline").replace(/^\d+/, count(k));
  const target = but => { const s = h("select", { "aria-label": "Folder" }, own.filter(f => String(f.id) !== but).map(f => h("option", { value: f.id }, f.name))); return s; };
  const naming = (label, field, start, data, save) => { const box = h("input", { "aria-label": label, placeholder: label, maxlength: 80, value: start }); const d = aiDraft(box, "folder", field, data); if (start && !box.value) box.value = start;
    const done = () => save(box.value, aiModel("folder", field), () => aiSaved("folder", field)); box.addEventListener("keydown", ev => { if (ev.key === "Enter" && !box.readOnly) done(); }); return [box, d, h("button", { class: "primary", onclick: done }, "Save"), cancel]; };
  let body = null;
  if (H.mode === "new") body = [h("span", {}, n ? `New folder for the ${heads(n)} selected:` : "New folder:"), naming("The folder's name", "new", "", () => ({ ids }), (v, by, ok) => act("/api/folders", { name: v, ids, drafted_by: by }, r => `“${r.name}” was created` + (r.moved ? `, with ${heads(r.moved)}.` : "."), r => { ok(); if (r.moved && !finding()) H.place = "own:" + r.id; }))];
  else if (H.mode === "rename" && kind === "own") body = [h("span", {}, "New name:"), naming("The folder's name", H.place, name, () => ({ folder: key }), (v, by, ok) => act("/api/folders/rename", { id: key, name: v, drafted_by: by }, r => `The folder is now named “${r.name}”.`, ok))];
  else if (H.mode === "merge") { const s = target(kind === "own" ? key : ""); body = s.options.length ? [h("span", {}, `Move every headline of “${name}” into`), s, h("span", {}, kind === "own" ? `? “${name}” is then removed.` : "?"), h("button", { class: "primary", onclick: () => act("/api/folders/merge", { folder: H.place, into: s.value }, r => `${heads(r.moved)} moved into “${r.into}”.`, () => { H.place = "own:" + s.value; }) }, "Go ahead"), cancel] : [h("span", {}, "There is no folder of yours to merge it into. Make one first with “New folder”."), cancel]; }
  else if (H.mode === "delete" && kind === "own") body = [h("span", {}, `Delete the folder “${name}”? Its headlines are kept and go back to their date folders.`), h("button", { class: "primary", onclick: () => act("/api/folders/delete", { id: key }, r => `The folder was deleted. ${heads(r.back)} went back to the date folders.`, () => { H.place = "all"; }) }, "Go ahead"), cancel];
  else if (n) { const s = h("select", { "aria-label": "Move to" }, own.map(f => h("option", { value: f.id }, f.name)), h("option", { value: "date" }, "Their date folders"), h("option", { value: "new" }, "A new folder…")); body = [h("strong", {}, `${heads(n)} selected`), h("span", {}, "Move to"), s, h("button", { class: "primary", onclick: () => s.value === "new" ? mode("new") : act("/api/folders/move", { ids, into: s.value === "date" ? null : s.value }, r => r.moved ? `${heads(r.moved)} moved.` : "They were there already.") }, "Move")]; }
  else if (!finding() && ["own", "day", "month"].includes(kind)) body = [h("span", { class: "grow soft" }, kind === "own" ? "Your folder" : "Filled by itself, by date"), kind === "own" ? h("button", { onclick: () => mode("rename") }, "Rename") : null, h("button", { onclick: () => mode("merge") }, "Merge into…"), kind === "own" ? h("button", { onclick: () => mode("delete") }, "Delete") : null];
  fill(el, H.note ? h("div", { class: "status" + (H.note.bad ? " bad" : ""), role: H.note.bad ? "alert" : "status" }, H.note.text) : null, body ? h("div", { class: "panel row tools" }, body) : null);
  el.oninput = ev => ev.stopPropagation();
}

function byHand() {
  const url = h("input", { class: "grow", placeholder: "Article address" }), head = h("input", { class: "grow", placeholder: "Headline" });
  return h("details", { class: "panel" }, h("summary", {}, "Add a headline by hand"), h("div", { class: "row" }, url, head,
    h("button", { onclick: async () => { try { const r = await api("/api/articles", { rows: [{ url: url.value, headline: head.value }] }); H.note = r.new ? { text: "Added. It is in today's folder, because no date was given." } : { text: "Nothing was added. Give a web address and a headline that are not in the list yet.", bad: true }; } catch (e) { H.note = { text: e.message, bad: true }; } draw(); } }, "Add")));
}
