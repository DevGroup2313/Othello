"use strict";
// Stage 3's page: a list of the events from Stage 1; choosing one opens its workspace, with five steps above:
// your thoughts, sources and labels, writing, checks, export.
const view = document.getElementById("view"), jobEl = document.getElementById("job"), stepsEl = document.getElementById("steps");
let tab = null, S = null, L = null, W = null, timer = null, seenJob, stepsSig = null, sentAt;
let chosen = null;
try { chosen = Number(localStorage.getItem("event:" + location.port)) || null; } catch (e) { /* private window */ }
const T = tabs(document.getElementById("tabs"), [["events", "Events"], ["record", "Record"]], id => { tab = id; draw(); });
const DOCS = { factsheet: "Fact sheet", story: "Story" };
const KIND = { agreed: "reported the same way", conflict: "outlets differ", only_one: "one outlet only", claim: "claim", post: "post", article: "article" };
const INPUTS = [["typed", "Typed"], ["dictated", "Spoken with Handy"], ["mixed", "Both"]];
const METHOD = { typed: "typed", dictated: "spoken with Handy", mixed: "typed and spoken", model: "written by a model", restored: "restored" };
const FORMAT = { md: "Markdown", txt: "plain text", html: "a web page" };
const STORY_HINT = "Start with a headline on the first line, then your story. After each fact, put the number of its source in square brackets, such as [2]: the Cite buttons do this. When you name the outlet, put the mark straight after the name: “BBC News [2] reported…”.";

// what is being written, kept while the page redraws
const notesDraft = {};      // event id -> {text, input}
const edits = {};           // "event:doc" -> {body, input, accepted: {rules, model}, base, dirty}
const planDraft = {};       // event id -> "both", until you say who writes the story
const previews = {};        // "event:doc" -> the preview, while it is open
const ignored = new Set();  // suggestions put aside
let lastExport = null, notesOnly = false;
const docNote = {};         // "event:doc" -> {text, bad, back}: what happened to the last writing, said beside its button
let asking = null;          // "event:doc" of a text whose "write it again" waits for a yes
let following = null;       // the id of the work this page started or saw running, until its end has been shown
let liveTimer = null, liveSince = 0;

const mine = () => W ? W.sources.filter(s => !s.removed) : [];
const jobRunning = () => !!(S && S.jobs.current);
const modelName = task => !S || !S.models ? "unknown" : S.models.error ? "the model gateway did not answer" :
  S.models[task] === "none" ? "none is set: choose one in Settings" : (S.models[task] || "unknown");

function choose(id) {
  chosen = id;
  try { id ? localStorage.setItem("event:" + location.port, id) : localStorage.removeItem("event:" + location.port); } catch (e) { /* ignore */ }
  window.scrollTo(0, 0);
  tab === "events" ? draw() : T.pick("events");
}

async function draw() {
  try {
    L = await api("/api/events");
    if (chosen && !L.events.some(e => e.id === chosen)) chosen = null;
    W = chosen ? await api("/api/event?event_id=" + chosen) : null;
    stepsSig = null;
    drawSteps();
    if (tab === "record") { await record(); return tab === "record" ? undefined : draw(); }
    W ? workspace() : list();
  } catch (e) { fill(view, h("div", { class: "status bad" }, e.message)); }
}

async function act(path, body, okText) {
  try { await api(path, body); if (okText) say(jobEl, okText); await draw(); } catch (e) { say(jobEl, e.message, true); }
}

async function run(path, body) {
  try { following = (await api(path, body)).id; } catch (e) { return say(jobEl, e.message, true); }
  poll();
}

// A model writes the fact sheet or the story. Whatever happens is said beside the button, where the person is looking.
// (A browser's own "are you sure" box does not open inside a stage, so the question is asked on the page.)
async function writeDoc(doc, sure) {
  const eid = W.event.id, key = eid + ":" + doc, v = W.docs[doc].versions[0];
  if (tab !== "events") T.pick("events");
  docNote[key] = null; asking = null;
  if (editState(doc).dirty) docNote[key] = { text: "Save your changes first, so they are kept as a version.", bad: true };
  else if (v && !sure) asking = key;
  else {
    docNote[key] = { text: "Asking the model…" };
    workspace(); go("doc-" + doc);
    try { following = (await api(doc === "factsheet" ? "/api/factsheet" : "/api/draft", { event_id: eid })).id; docNote[key] = null; }
    catch (e) { docNote[key] = { text: e.message, bad: true }; return workspace(); }
    return poll();
  }
  workspace(); go("doc-" + doc);
}

const writingNow = (eid, doc) => { const j = S && S.jobs.current; return j && j.step === 3 && j.event_id === eid && j.doc === doc ? j : null; };

// while a model writes: its words as they arrive, five times a second, in the text's own box
async function followWriting() {
  clearTimeout(liveTimer);
  const j = S && S.jobs.current;
  if (!j || j.step !== 3 || !j.doc) return;
  let r = null;
  try { r = await api("/api/live"); } catch (e) { /* the next look, or poll, says what is wrong */ }
  if (r && (!r.current || r.current.id !== j.id)) return poll();        // it has ended
  if (r) { j.text = r.current.text || ""; j.message = r.current.message; showWriting(j); }
  liveTimer = setTimeout(followWriting, 200);
}

function showWriting(j) {
  const key = j.event_id + ":" + j.doc, box = document.getElementById("ed-" + key), line = document.getElementById("say-" + key);
  if (!box || !line) return;
  if (box.value !== (j.text || "")) { box.value = j.text || ""; box.scrollTop = box.scrollHeight; }
  const n = (j.text || "").split(/\s+/).filter(Boolean).length;
  line.textContent = (n ? `The model is writing: ${plural(n, "word")} so far` : j.message) + `, ${Math.round((Date.now() - liveSince) / 1000)} seconds.`;
}

// the end of a writing: said beside the button. What a model wrote before it failed stays in the box, not saved.
function wrote(r) {
  if (r.step !== 3 || !r.doc) return;
  const key = r.event_id + ":" + r.doc;
  if (r.status === "done") { docNote[key] = { text: `Written by ${r.result.model}, and saved as version ${r.result.version}. Read it, and change what you need to.${r.result.note || ""}` }; return; }
  docNote[key] = { text: r.error + (r.text ? " What the model had written is in the box, and is not saved." : ""), bad: true, back: !!r.text };
  if (r.text && W && W.event.id === r.event_id) Object.assign(editState(r.doc), { body: r.text, dirty: true });
}

// checks every second while work runs, and every 5 seconds otherwise; the view is redrawn when work starts or ends
async function poll() {
  clearTimeout(timer);
  try { S = await api("/api/state"); } catch (e) { say(jobEl, e.message, true); timer = setTimeout(poll, 5000); return; }
  const j = S.jobs.current, key = j ? j.id : null;
  let ended = false;
  if (j) {
    if (following !== j.id || key !== seenJob) liveSince = Date.now();
    following = j.id;
    const bar = h("div", { class: "bar" }, h("div"));
    fill(jobEl, h("div", {}, `${j.name}: ${j.message}`), bar);
    bar.firstChild.style.width = (j.total ? Math.round(100 * j.done / j.total) : 0) + "%";
    jobEl.className = "status";
  } else if (following && S.jobs.last && S.jobs.last.id === following) {   // even if it ended before this first look
    const r = S.jobs.last;
    following = null;
    ended = true;
    wrote(r);
    say(jobEl, r.status === "done" ? `${r.name}: finished.` : `${r.name} failed: ${r.error}`, r.status !== "done");
  }
  const changed = ended || (seenJob !== undefined && key !== seenJob);
  seenJob = key;
  // events newly sent to this stage appear by themselves in the list; an open event waits, so nothing being written is disturbed
  const sent = [S.inbox.stage1.made_at, S.inbox.stage2.made_at].join(), arrived = sentAt !== undefined && sent !== sentAt && !chosen;
  sentAt = sent;
  if ((changed || arrived) && tab) draw(); else drawSteps();
  clearTimeout(timer);
  timer = setTimeout(poll, j ? 1000 : 5000);
  if (j) followWriting();
}

function go(id) { const el = document.getElementById(id); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }

// ---------------------------------------------------------------- guided steps, for the event chosen
function drawSteps() {
  if (!L || !S) return;
  const j = S.jobs.current;
  const ev = chosen ? L.events.find(e => e.id === chosen) : null;
  const P = ev ? ev.piece : null, make = P && P.make, docs = P ? P.docs : {};
  const need = make === "both" ? ["factsheet", "story"] : make ? [make] : [];
  const written = need.length > 0 && need.every(d => docs[d].versions > 0);
  const checked = written && need.every(d => docs[d].checked);
  const ex = P && P.exported;
  let next = null;
  if (!ev) next = L.events.length ? 1 : null;
  else if (!P.notes) next = 1;
  else if (!P.sources) next = 2;
  else if (!written) next = 3;
  else if (!checked) next = 4;
  else if (!ex || !ex.current) next = 5;
  const docLine = d => `${DOCS[d]}: ${docs[d].versions ? "version " + docs[d].versions : "not written yet"}`;
  const checkLine = d => `${DOCS[d]}: ${docs[d].checked ? "checked" : docs[d].changed_since_check ? "changed since it was checked" : docs[d].versions ? "not checked yet" : "not written yet"}`;
  const writeButtons = [];
  if (ev && (make === "factsheet" || make === "both")) writeButtons.push([docs.factsheet.versions ? "Write the fact sheet again" : "Write the fact sheet", () => writeDoc("factsheet"), false, !P.sources]);
  if (ev && make === "both" && P.story_writer === "model") writeButtons.push([docs.story.versions ? "Draft the story again" : "Draft the story", () => writeDoc("story"), false, !P.sources]);
  if (ev) writeButtons.push(["Go to writing", () => go("sec-write"), true]);
  const steps = [
    { n: 1, title: "Choose an event and note your thoughts", done: !!(ev && P.notes),
      what: !ev ? (L.events.length ? `${plural(L.events.length, "event")} from Stage 1. Pick one below.` : "No events from Stage 1 yet. In Stage 1, use step 4, “Send to Stages 2 and 3”.")
        : P.notes ? `${ev.title}. Your thoughts are saved.` : `${ev.title}. Write down how you want to approach it, below.`,
      buttons: ev ? [["All events", () => choose(null), true], ["Your thoughts", () => go("sec-notes"), true]] : [] },
    { n: 2, title: "Choose sources and labels", done: !!(P && P.sources),
      what: !ev ? "Choose an event first." : P.sources ? `${plural(P.sources, "source")} chosen.` : !P.notes ? "Opens once your thoughts are saved." : "Choose what you will cite, below.",
      buttons: ev ? [["Sources", () => go("sec-sources"), true]] : [] },
    { n: 3, title: "Choose what to write, and write it", done: written,
      what: !ev ? "Choose an event first." : !make ? "Choose a full story draft, a fact sheet, or both." : need.map(docLine).join(". ") + ".",
      buttons: writeButtons },
    { n: 4, title: "Check", done: checked,
      what: !ev ? "Choose an event first." : !need.length ? "Write something first." : need.map(checkLine).join(". ") + ".",
      buttons: ev ? [["Go to the checks", () => go("sec-check"), true]] : [] },
    { n: 5, title: "Export", done: !!(ex && ex.current),
      what: !ev ? "Choose an event first." : !checked ? (ex ? `Exported ${short(ex.at)} as ${FORMAT[ex.format]}; the text has changed since. Opens again once every text is checked.` : "Opens once every text is checked (step 4).")
        : ex ? `Exported ${short(ex.at)} as ${FORMAT[ex.format]}${ex.current ? "" : "; the text has changed since"}.` : "Not exported yet.",
      buttons: ev ? [["Go to export", () => go("sec-export"), true]] : [] },
  ];
  stepsEl.style.setProperty("--n", steps.length);
  const sig = JSON.stringify([steps.map(x => [x.what, x.done, x.buttons.map(y => [y[0], y[3]])]), next, j && [j.step, j.name], chosen]);
  if (sig === stepsSig) return;
  stepsSig = sig;
  fill(stepsEl, steps.map(x => {
    const running = j && j.step === x.n && j.event_id === chosen;
    return h("li", { class: "step" + (running ? " running" : x.n === next ? " next" : x.done ? " done" : "") },
      h("div", { class: "head" }, h("span", { class: "num" }, x.done && !running && x.n !== next ? "✓" : String(x.n)), x.title),
      running ? h("div", { class: "tag" }, "Running now") : x.n === next ? h("div", { class: "tag" }, "Next step") : null,
      h("div", { class: "what" }, x.what),
      x.buttons.length ? h("div", { class: "row" }, x.buttons.map(([label, fn, always, off]) => h("button", {
        class: x.n === next && !always ? "primary" : null, disabled: off || (j && !always) ? true : null,
        title: off ? "Choose at least one source first" : j && !always ? `Wait for “${j.name}” to finish` : null, onclick: fn }, label))) : null);
  }));
}

// ---------------------------------------------------------------- the list of events
function countBadge(e, small) {
  return h("div", { class: "count" + (small ? " small" : ""), title: "Different outlets that published this story (from Stage 1)" },
    h("strong", {}, e.outlet_count), h("span", {}, e.outlet_count === 1 ? "outlet" : "outlets"));
}

function workLine(p) {
  const parts = [p.notes ? "thoughts noted" : null, p.sources ? plural(p.sources, "source") : null,
    ...Object.entries(p.docs).filter(([, d]) => d.versions).map(([k, d]) => `${DOCS[k].toLowerCase()} v${d.versions}${d.checked ? ", checked" : ""}`),
    p.exported ? "exported" : null].filter(Boolean);
  return parts.length ? parts.join(" · ") : "not started";
}

function list() {
  const i1 = S && S.inbox.stage1, i2 = S && S.inbox.stage2;
  if (!L.events.length) return fill(view, h("p", { class: "soft" }, "No events from Stage 1 yet. In Stage 1, use step 4, “Send to Stages 2 and 3”."));
  fill(view,
    h("p", { class: "small soft" }, `${plural(L.events.length, "event")} from Stage 1, sent ${short(i1 && i1.made_at, true)}. `,
      i2 && !i2.missing ? `Posts from Stage 2, sent ${short(i2.made_at, true)}. ` : "No posts from Stage 2 yet (Stage 2, step 5). ",
      "Newest first, by each story's latest report."),
    h("table", { class: "pick" }, h("tr", {}, h("th", {}, "Outlets"), h("th", {}, "Event"), h("th", {}, "Posts"), h("th", {}, "Your work"), h("th")),
      L.events.map(e => h("tr", { onclick: () => choose(e.id) },
        h("td", { class: "fit" }, countBadge(e, true)),
        h("td", {}, h("strong", {}, e.title), titleNote(e), onlySocial(e),
          h("div", { class: "small soft" }, (e.outlets || []).map(outletAt).join(" · "), e.last_seen ? ` · latest ${short(e.last_seen, true)}` : "")),
        h("td", { class: "small nowrap" }, e.posts ? plural(e.posts, "post") : "none"),
        h("td", { class: "small" }, workLine(e.piece)),
        h("td", { class: "fit" }, h("button", { onclick: ev => { ev.stopPropagation(); choose(e.id); } }, "Open"))))));
}

// ---------------------------------------------------------------- one event's workspace
function section(id, n, title, ...kids) {
  return h("section", { id, class: "sec" }, h("h2", {}, h("span", { class: "num" }, String(n)), title), ...kids);
}

function radios(name, opts, value, onChange) {
  return h("span", { class: "radios" }, opts.map(([v, t]) => h("label", {},
    h("input", { type: "radio", name, value: v, checked: v === value || null, onchange: () => onChange(v) }), t)));
}

function fit(box) { box.style.height = "auto"; box.style.height = Math.max(box.scrollHeight + 2, 130) + "px"; }

// the place you were typing, and how far down the page you were, survive a redraw
function remember() {
  const a = document.activeElement;
  return { y: window.scrollY, id: a && a.id, s: a && a.selectionStart, e: a && a.selectionEnd };
}
function restoreView(k) {
  window.scrollTo(0, k.y);
  const el = k.id && document.getElementById(k.id);
  if (el) { el.focus({ preventScroll: true }); if (k.s != null && el.setSelectionRange) try { el.setSelectionRange(k.s, k.e); } catch (e) { /* not a text box */ } }
}

function workspace() {
  const k = remember();
  fill(view, h("button", { class: "link", onclick: () => choose(null) }, "← All events"),
    header(), notesSection(), sourcesSection(), writeSection(), checkSection(), exportSection());
  restoreView(k);
}

// an event that began from posts says so until Stage 1 finds a news report of it; its exports say so as well
const onlySocial = e => e.only_social ? h("div", {}, h("span", { class: "chip warn" }, "began from social media"), h("span", { class: "small soft" }, " no news report found yet; a post is not news evidence")) : null;

function header() {
  const e = W.event, nm = namer(e.outlets || []);
  const posts = W.options.filter(o => o.kind === "post").length;
  return h("div", { class: "panel" }, h("div", { class: "event-head" }, countBadge(e),
    h("div", { class: "grow" }, h("h2", {}, e.title), titleNote(e), onlySocial(e),
      h("div", {}, (e.outlets || []).map(o => h("span", { class: "chip", title: o.domain }, outletAt({ ...o, name: nm(o.domain) })))),
      h("div", { class: "small soft" }, e.first_seen && e.last_seen && e.first_seen !== e.last_seen
        ? `First reported ${short(e.first_seen, true)}, latest ${short(e.last_seen, true)}` : e.first_seen ? `Reported ${short(e.first_seen, true)}` : ""),
      h("div", { class: "small" }, e.claims ? `In the news: ${plural(e.claims, "claim")}${e.compared ? ", compared across outlets" : " (not compared yet)"}. `
        : e.only_social ? "No news report of it has been found, so there is nothing from the news to cite. Research it in Stage 1. "
        : "Not researched in Stage 1 yet: there are articles to cite, but no claims. ",
        posts ? `On social media: ${plural(posts, "saved post")}.` : "No saved posts from Stage 2."),
      W.brief && W.brief.main_takeaway ? h("div", { class: "small" }, h("strong", {}, "Social media brief: "), W.brief.main_takeaway) : null)));
}

// 1. your thoughts: a free draft of how you want to approach the event
function notesSection() {
  const eid = W.event.id, p = W.piece;
  const d = notesDraft[eid] || (notesDraft[eid] = { text: p.notes || "", input: p.notes_input || "typed" });
  const box = h("textarea", { id: "notes-" + eid, class: "notes", spellcheck: "true", value: d.text,
    placeholder: "For example: I want to look at why the outlets' figures differ, and what people who were there are saying. Who could explain the difference?" });
  const msg = h("span", { class: "small soft" }, d.text !== (p.notes || "") ? "Not saved yet" : p.notes ? `Saved ${short(p.updated_at)} by ${p.updated_by}` : "");
  box.addEventListener("input", () => { d.text = box.value; msg.textContent = "Not saved yet"; fit(box); });
  box.addEventListener("paste", () => { if (d.input === "typed") say(jobEl, "Text was pasted. If it came from Handy, choose “Spoken with Handy” below the box."); });
  requestAnimationFrame(() => fit(box));
  return section("sec-notes", 1, "Your thoughts",
    h("p", { class: "small soft" }, "Write freely how you want to approach this event: the angle, what matters, what you want to find out. Nothing here is published. It guides your choice of sources, and a model that writes for you follows it."),
    box, aiDraft(box, "notes", eid, () => ({ event_id: eid })),
    h("div", { class: "row" }, radios("notes-input-" + eid, INPUTS, d.input, v => { d.input = v; }), h("span", { class: "grow" }), msg,
      h("button", { class: "primary", onclick: async () => {
        try { await api("/api/notes", { event_id: eid, notes: d.text, input: d.input, drafted_by: aiModel("notes", eid) }); aiSaved("notes", eid); say(jobEl, "Your thoughts are saved."); await draw(); }
        catch (e) { say(jobEl, e.message, true); } } }, "Save your thoughts")),
    handyHint());
}

function handyHint() {
  return h("details", { class: "small soft" }, h("summary", {}, "Speaking with Handy"),
    h("p", {}, "Handy is a free, open-source speech-to-text app that works offline. Click in a box, press your Handy shortcut and speak: Handy types your words in. Then choose “Spoken with Handy”, so the record shows how the words were given. Othello itself never uses the microphone. ",
      link("https://github.com/cjpais/Handy", "Handy on GitHub")));
}

// 2. sources and labels
function sourcesSection() {
  const eid = W.event.id;
  const byKey = new Map(W.sources.map(s => [s.key, s]));
  const gone = W.sources.filter(s => s.removed);
  const left = h("div", { class: "panel mine" }, h("h3", {}, `Your sources (${mine().length})`),
    mine().length ? mine().map(sourceRow) : h("p", { class: "small soft" }, "None yet. Choose from the list beside this one: press “Use”."),
    gone.length ? h("details", { class: "small" }, h("summary", {}, `Removed (${gone.length})`),
      gone.map(s => h("div", { class: "src removed" }, h("div", { class: "top" }, h("span", { class: "n" }, `[${s.n}]`), h("span", { class: "text" }, s.text.slice(0, 140)),
        h("button", { class: "small", onclick: () => act("/api/sources/add", { event_id: eid, key: s.key }) }, "Use again"))))) : null);
  const groups = [
    ["agreed", "Reported the same way", "A point several outlets reported the same way. Outlets from different owners count as independent."],
    ["conflict", "Where outlets differ", "Each outlet's version, side by side."],
    ["only_one", "Reported by one outlet only", ""],
    ["claim", "Every claim, by outlet", "Each claim Stage 1 found, with its short quote or figure."],
    ["post", "Posts and videos from Stage 2", "Saved by a person in Stage 2. Each stays its author's: it is cited with their name and a link."],
    ["article", "Whole articles", "An article as a whole: its headline and link."],
  ];
  // your thoughts come first: until they are saved, sources cannot be chosen (the helper refuses too)
  if (!String(W.piece.notes || "").trim()) {
    return section("sec-sources", 2, "Sources and labels",
      h("p", { class: "locked" }, "Save your thoughts first (step 1). The sources open once they are saved, even if they are a single line."),
      mine().length ? h("div", { class: "cols" }, left) : null);
  }
  const opts = W.options.filter(o => !notesOnly || o.matches_notes);
  const right = h("div", { class: "panel" }, h("h3", {}, "What you can cite"),
    h("label", { class: "small row" }, h("input", { type: "checkbox", checked: notesOnly || null,
      onchange: ev => { notesOnly = ev.target.checked; workspace(); } }), "Show only what matches your thoughts"),
    h("div", { class: "small soft" }, "“Matches your thoughts” compares words, not meaning, and leaves out the words in the event's headline. Something marked may not fit, and something unmarked may still fit."),
    groups.map(([kind, title, about], i) => {
      const items = opts.filter(o => o.kind === kind);
      const noOwner = kind === "agreed" && items.some(o => ownersNote(o.detail));
      return h("details", { open: items.length && (i < 2 || kind === "post") ? true : null }, h("summary", {}, `${title} (${items.length})`),
        about ? h("div", { class: "small soft" }, about) : null,
        noOwner ? h("div", { class: "small owners" }, "“No owner entered” means Stage 1's outlet profiles have no owner for that outlet, so it counts as its own owner, and the point may be marked independent when it is not. " + OWNERS_HOW) : null,
        items.length ? (kind === "claim" ? byOutlet(items, byKey) : items.map(o => optionRow(o, byKey))) : h("div", { class: "small soft" }, emptyText(kind)));
    }));
  return section("sec-sources", 2, "Sources and labels",
    h("p", { class: "small soft" }, "Choose what your writing will rely on. Each source gets a label suggested from Stage 1's comparison; change it if you know better. A model that writes for you sees only these sources."),
    h("div", { class: "cols" }, left, right));
}

function emptyText(kind) {
  if (["agreed", "conflict", "only_one"].includes(kind)) return W.event.compared ? "None for this event." : "Stage 1 has not compared the outlets for this event yet.";
  if (kind === "claim") return "Stage 1 has not researched this event yet, so there are no claims. Research it in Stage 1 and send it again.";
  if (kind === "post") return "No posts from Stage 2 for this event. In Stage 2, save posts and use step 5, “Send to Stage 3”.";
  return "None.";
}

function byOutlet(items, byKey) {
  const groups = new Map();
  for (const o of items) { const k = o.detail.outlet_name || o.detail.outlet || "?"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(o); }
  return [...groups].map(([name, list]) => h("div", {}, h("div", { class: "small", title: list[0].detail.outlet }, h("strong", {}, name)), list.map(o => optionRow(o, byKey))));
}

const refOf = key => W.refs[key] || {};

function optionBody(o) {
  const d = o.detail;
  switch (o.kind) {
    case "agreed": return [h("div", {}, o.text), h("div", { class: "small" }, (d.outlet_names || []).map(n => h("span", { class: "chip" }, n)),
      d.independent >= 2 ? null : h("span", { class: "chip warn" }, "one owner group")), ownersNote(d)];
    case "conflict": return [h("strong", {}, o.text), (d.versions || []).map(v => h("div", { class: "small" }, `${v.outlet_name}: ${v.says} `,
      (d.outliers || []).includes(v.outlet) ? h("span", { class: "chip warn" }, "differs from most") : null))];
    case "only_one": return [h("div", {}, o.text), h("div", { class: "small" }, h("span", { class: "chip" }, d.outlet_name))];
    case "claim": return [h("div", {}, o.text), o.label_suggested === "two_plus_independent" ? ownersNote(d) : null, d.quote ? h("blockquote", {}, `“${d.quote}”`, d.who ? ` (${d.who})` : "") : null,
      d.grounded === 0 ? h("span", { class: "chip warn" }, "its figure or quote was not found in the article") : null,
      o.refs[0] ? h("div", { class: "small" }, link(refOf(o.refs[0]).url, "open the article"), whence(refOf(o.refs[0]))) : null];
    case "post": return [h("div", { class: "small row" }, h("span", { class: "chip" }, d.site), d.video ? h("span", { class: "chip" }, "video") : null, d.comment_on ? h("span", { class: "chip", title: d.comment_on.title || null }, "comment") : null,
      h("strong", {}, d.author || "author unknown"), link(d.url, d.video ? "open the video" : "open the post")),
      h("blockquote", {}, o.text.length > 400 ? o.text.slice(0, 400) + "…" : o.text),
      d.stance || d.perspective ? h("div", { class: "small soft" }, [d.stance, d.perspective, d.firsthand ? "says they saw it" : null].filter(Boolean).join(" · ")) : null];
    default: return [headline({ ...d, url: refOf(o.refs[0]).url }, d.headline || o.text), h("div", { class: "small soft" }, d.outlet_name || "", d.published_at ? " · " + short(d.published_at, true) : "")];
  }
}

// "independent" rests on the owners entered in Stage 1's outlet profiles; an outlet with none counts as its own owner
const OWNERS_HOW = "Add the owners in Stage 1 (Outlet profiles, “Add owner and notes”), then send the event to Stage 3 again.";
function ownersNote(d, label, full) {
  const missing = d.owners_missing || [];
  if (!missing.length || (label && label !== "two_plus_independent") || (d.independent !== undefined && d.independent < 2)) return null;
  if (!full) return h("div", { class: "small owners" }, h("span", { class: "chip warn", title: OWNERS_HOW }, "no owner entered: " + missing.join(", ")));
  return h("div", { class: "small owners" }, h("span", { class: "chip warn" }, "no owner entered"),
    ` Stage 1's outlet profiles have no owner for ${missing.join(", ")}, so each counts as its own owner. `,
    "If two of these outlets share an owner, they are not independent. " + OWNERS_HOW);
}

function optionRow(o, byKey) {
  const s = byKey.get(o.key), on = s && !s.removed;
  return h("div", { class: "opt" }, h("div", { class: "body" }, optionBody(o),
    h("div", { class: "small" }, h("span", { class: "chip label" }, "Suggested label: " + W.labels[o.label_suggested]),
      o.matches_notes ? h("span", { class: "chip match" }, "matches your thoughts") : null)),
    on ? h("span", { class: "chip ok" }, `chosen as [${s.n}]`)
      : h("button", { onclick: () => act("/api/sources/add", { event_id: W.event.id, key: o.key }) }, s ? "Use again" : "Use"));
}

function sourceRow(s) {
  const eid = W.event.id;
  const sel = h("select", { title: "Label", onchange: ev => act("/api/sources/label", { event_id: eid, n: s.n, label: ev.target.value }) },
    Object.entries(W.labels).map(([k, t]) => h("option", { value: k, selected: k === s.label || null }, t + (k === s.label_suggested ? " (suggested)" : ""))));
  return h("div", { class: "src" },
    h("div", { class: "top" }, h("span", { class: "n" }, `[${s.n}]`), h("span", { class: "chip" }, KIND[s.kind] || s.kind),
      h("span", { class: "text" }, s.text.length > 220 ? s.text.slice(0, 220) + "…" : s.text)),
    s.kind === "conflict" ? (s.detail.versions || []).map(v => h("div", { class: "small" }, `${v.outlet_name}: ${v.says}`)) : null,
    // the owners as Stage 1 last sent them, not as they were when the source was chosen
    ownersNote(((W.options.find(o => o.key === s.key) || {}).detail) || s.detail || {}, s.label, true),
    h("div", { class: "row small" }, sel, h("span", { class: "grow" }),
      h("button", { class: "small", onclick: () => act("/api/sources/remove", { event_id: eid, n: s.n }) }, "Remove")),
    h("div", { class: "refs small" }, s.refs.map(refLine)));
}

// every work behind a source opens from here; a post's author and date, or an article's reporter, can be added
function refLine(r) {
  const label = r.kind === "post" ? `${r.author || "author unknown"} on ${r.site}${r.video ? " (video)" : ""}${r.date ? ", " + String(r.date).slice(0, 10) : ""}`
    : `${r.author}${r.site ? ", " + r.site : ""}${r.date ? ", " + String(r.date).slice(0, 10) : ""}`;
  const cut = t => t.length > 80 ? t.slice(0, 80) + "…" : t;
  const title = r.kind === "article" && r.title ? `: “${cut(r.title_en || r.title)}”${r.title_en ? ` (original: “${cut(r.title)}”)` : ""}` : null;
  return h("div", {}, link(r.url, label), title ? h("span", { class: "soft" }, title, whence(r)) : null, " ",
    h("button", { class: "link small", onclick: ev => ev.target.replaceWith(refEditor(r)) }, r.kind === "post" ? "add or correct the author or date" : "add the reporter or date"));
}

function refEditor(r) {
  const a = h("input", { placeholder: r.kind === "post" ? "Author, as the post shows it" : "Reporter's name, if the article gives one",
    value: r.kind === "post" ? (r.author || "") : (r.edited && r.site ? r.author : "") });
  const d = h("input", { placeholder: "Date, e.g. 2026-12-24", value: r.date ? String(r.date).slice(0, 10) : "", size: 14 });
  return h("span", { class: "row" }, a, d, h("button", { class: "small", onclick: () => act("/api/refs/edit", { event_id: W.event.id, ref: r.key, author: a.value, date: d.value }, "Reference saved.") }, "Save"));
}

// 3. what to write, and who writes it
function docOrder() {
  const m = W.piece.make;
  return m === "both" ? ["factsheet", "story"] : m ? [m] : Object.keys(DOCS).filter(d => W.docs[d].versions.length);
}

function writeSection() {
  const eid = W.event.id, p = W.piece;
  const make = planDraft[eid] || p.make;
  const plan = h("div", { class: "panel" },
    h("div", {}, h("strong", {}, "What do you want to make?")),
    radios("make-" + eid, [["story", "A full story draft"], ["factsheet", "A fact sheet"], ["both", "Both"]], make, v => {
      if (v === "both" && p.make !== "both") { planDraft[eid] = "both"; workspace(); }
      else { delete planDraft[eid]; act("/api/plan", { event_id: eid, make: v, story_writer: v === "both" ? p.story_writer : null }); }
    }),
    make === "both" ? [h("div", {}, h("strong", {}, "Who writes the story?")),
      radios("writer-" + eid, [["person", "Me: typing, or speaking with Handy"], ["model", "A model, from the fact sheet and my sources"]],
        p.make === "both" ? p.story_writer : null, v => { delete planDraft[eid]; act("/api/plan", { event_id: eid, make: "both", story_writer: v }); }),
      planDraft[eid] ? h("div", { class: "small soft" }, "Choose who writes the story to save this choice.") : null] : null,
    make === "factsheet" || make === "both" ? [h("p", { class: "small" }, "Fact sheet: a model writes it from your sources only, following your thoughts. You can correct it afterwards."),
      modelPicker("fact_sheet")] : null,
    make === "story" || (make === "both" && p.story_writer === "person") ? h("p", { class: "small" }, "Story: you write it, typed or spoken with Handy, with your sources beside it.") : null,
    make === "both" && p.story_writer === "model" ? [h("p", { class: "small" }, "Story: a model drafts it from the fact sheet and your sources. Then you edit it."),
      modelPicker("story_draft")] : null);
  return section("sec-write", 3, "What to write, and who writes it",
    plan, p.make && !planDraft[eid] ? docOrder().map(editorBlock) : h("p", { class: "small soft" }, "Choose what you want to make first."));
}

// whoever writes picks the model, from the models already set up; Settings gives the default
function modelPicker(task) {
  const eid = W.event.id, pick = ((W.picks || {})[task] || {}).model || "";
  const label = task === "fact_sheet" ? "Model for the fact sheet:" : "Model for the story draft:";
  if (W.settings && W.settings.writers_pick === false)   // an admin turned picking off in Settings
    return h("div", { class: "row small picker" }, h("strong", {}, label), h("span", {}, modelName(task)),
      h("span", { class: "soft" }, "Chosen in Settings. An admin has turned off picking another model here."));
  // the Settings choice is the first line, so it is not listed again below it (unless it is the pick itself)
  const all = (S && S.model_choices) || [], choices = all.filter(c => c.id !== modelName(task) || c.id === pick);
  const gone = pick && !all.some(c => c.id === pick);
  const sel = h("select", { "aria-label": task === "fact_sheet" ? "Model for the fact sheet" : "Model for the story draft",
    onchange: ev => act("/api/model", { event_id: eid, task, model: ev.target.value }, "Model choice saved.") },
    h("option", { value: "", selected: !pick || null }, `The Settings choice: ${modelName(task)}`),
    choices.map(c => h("option", { value: c.id, selected: c.id === pick || null }, `${c.id} (${c.how})`)),
    gone ? h("option", { value: pick, selected: true }, `${pick} (not set up any more)`) : null);
  return h("div", { class: "row small picker" }, h("strong", {}, label), sel,
    h("span", { class: "soft" }, "The list holds the models already set up: those named in Settings, the built-in models downloaded on this computer, and model files an admin added. An admin adds others in Settings."));
}

function editState(doc) {
  const key = W.event.id + ":" + doc, v = W.docs[doc].versions[0];
  let E = edits[key];
  if (!E || (E.base !== (v ? v.id : 0) && !E.dirty)) E = edits[key] = { body: v ? v.body : "", input: (E && E.input) || "typed", accepted: { rules: 0, model: 0 }, base: v ? v.id : 0, dirty: false };
  return E;
}

const howMade = v => (METHOD[v.method] || v.method) + (!v.model ? "" : v.method === "model" ? ": " + v.model : ", begun from a draft by " + v.model);

function savedLine(v, E) {
  const base = v ? `Version ${v.no}, saved ${short(v.at)} by ${v.by} (${howMade(v)})` : "Not written yet";
  return base + (E.dirty ? ". Changes not saved yet." : ".");
}

function editorBlock(doc) {
  const eid = W.event.id, key = eid + ":" + doc, D = W.docs[doc], v = D.versions[0], E = editState(doc);
  const byModel = doc === "factsheet" || (W.piece.make === "both" && W.piece.story_writer === "model");
  const box = h("textarea", { id: "ed-" + key, class: "editor", spellcheck: "true", value: E.body,
    placeholder: doc === "story" ? STORY_HINT : "The fact sheet appears here once the model has written it (the button above). You can correct it, then save." });
  const state = h("span", { class: "small soft" }, savedLine(v, E));
  box.addEventListener("input", () => { E.body = box.value; E.dirty = E.body !== (v ? v.body : ""); state.textContent = savedLine(v, E); });
  box.addEventListener("paste", () => { if (E.input === "typed") say(jobEl, "Text was pasted. If it came from Handy, choose “Spoken with Handy” below the box."); });
  const running = writingNow(eid, doc), note = docNote[key];
  const modelButton = byModel ? h("button", { class: v ? null : "primary", disabled: jobRunning() || !mine().length || null,
    title: !mine().length ? "Choose at least one source first" : jobRunning() ? `Wait for “${S.jobs.current.name}” to finish` : null,
    onclick: () => writeDoc(doc) }, doc === "factsheet" ? (v ? "Write it again" : "Write the fact sheet") : (v ? "Draft it again" : "Draft the story with a model")) : null;
  if (running) { box.value = running.text || ""; box.readOnly = true; box.classList.add("writing"); }
  // what is happening, beside the button that was pressed
  const said = running ? h("div", { class: "status", id: "say-" + key, role: "status" }, running.message + "…")
    : asking === key ? h("div", { class: "status row", role: "alert" }, h("span", { class: "grow" }, "This adds a new version written by the model. Earlier versions stay in the list below."),
      h("button", { class: "primary", onclick: () => writeDoc(doc, true) }, "Go ahead"), h("button", { onclick: () => { asking = null; workspace(); } }, "Cancel"))
    : note ? h("div", { class: "status" + (note.bad ? " bad" : ""), role: note.bad ? "alert" : "status" }, note.text,
      note.back ? h("div", {}, h("button", { class: "small", onclick: () => { delete edits[key]; docNote[key] = null; workspace(); } }, v ? "Put back the saved text" : "Clear the box")) : null) : null;
  const cites = h("div", { class: "panel" }, h("h3", {}, "Cite a source"),
    h("div", { class: "small soft" }, "Puts the source's number where your cursor is."),
    mine().length ? h("div", { class: "cite-list" }, mine().map(s => h("div", { class: "cite-row" }, h("span", { class: "n" }, `[${s.n}]`),
      h("span", { class: "grow", title: s.text }, s.text),
      h("button", { onmousedown: ev => ev.preventDefault(), onclick: () => insertCite(box, s.n) }, "Cite"))))
      : h("p", { class: "small soft" }, "Choose sources first (step 2)."));
  const p = previews[key];
  return h("div", { class: "doc panel", id: "doc-" + doc }, h("div", { class: "row" }, h("h3", {}, DOCS[doc]), h("span", { class: "grow" }), modelButton),
    said, state,
    h("div", { class: "cols editor-cols" }, h("div", {}, box, byModel ? null : aiDraft(box, "story", eid, () => ({ event_id: eid })),
      h("div", { class: "row" }, radios("in-" + key, INPUTS, E.input, x => { E.input = x; }), h("span", { class: "grow" }),
        h("button", { onclick: () => togglePreview(doc) }, p ? "Hide the preview" : "Preview with citations"),
        h("button", { class: "primary", onclick: () => saveDoc(doc) }, "Save"))), cites),
    p ? previewBlock(p) : null,
    versionsBlock(doc));
}

function insertCite(box, n) {
  const s = box.selectionStart ?? box.value.length, e = box.selectionEnd ?? s;
  const before = box.value.slice(0, s), after = box.value.slice(e);
  const mark = (before && !/[\s(]$/.test(before) && !/\]$/.test(before) ? " " : "") + `[${n}]`;
  box.value = before + mark + after;
  box.focus();
  box.selectionStart = box.selectionEnd = s + mark.length;
  box.dispatchEvent(new Event("input"));
}

async function saveDoc(doc) {
  const eid = W.event.id, key = eid + ":" + doc, E = editState(doc);
  try {
    const r = await api("/api/save", { event_id: eid, doc, body: E.body, input: E.input, assisted: E.accepted, drafted_by: doc === "story" ? aiModel("story", eid) : null });
    aiSaved("story", eid); docNote[key] = null;
    E.dirty = false; E.accepted = { rules: 0, model: 0 }; E.base = r.version.id; E.body = r.version.body;
    if (previews[key]) previews[key] = await api("/api/preview", { event_id: eid, doc });
    say(jobEl, r.version.unchanged ? "Nothing has changed since the last version." : `Saved as version ${r.version.no}. The checks ran again: see step 4.`);
    await draw();
  } catch (err) { say(jobEl, err.message, true); }
}

async function togglePreview(doc) {
  const eid = W.event.id, key = eid + ":" + doc;
  if (previews[key]) { previews[key] = null; return workspace(); }
  try { previews[key] = await api("/api/preview", { event_id: eid, doc, body: editState(doc).body }); workspace(); }
  catch (err) { say(jobEl, err.message, true); }
}

function previewBlock(p) {
  return h("div", { class: "panel" }, h("h3", {}, "Preview: the citations as they will be exported"),
    h("div", { class: "preview" }, p.text || "(nothing written yet)"),
    p.references.length ? [h("h3", {}, "References"), h("div", { class: "preview-refs" }, p.references.map(r => h("p", {}, r)))]
      : h("p", { class: "small soft" }, "No sources are cited yet."));
}

function versionsBlock(doc) {
  const vs = W.docs[doc].versions;
  if (!vs.length) return null;
  return h("details", { class: "small" }, h("summary", {}, `Every version (${vs.length})`),
    vs.map((v, i) => h("div", { class: "version" },
      h("div", { class: "row" }, h("strong", {}, `Version ${v.no}`),
        `${short(v.at)} · ${v.by} · ${howMade(v)}${v.note ? " · " + v.note : ""}`,
        h("span", { class: "grow" }),
        h("button", { class: "small", onclick: ev => ev.target.closest(".version").querySelector("pre").classList.toggle("hidden") }, "Show"),
        i === 0 ? h("span", { class: "chip" }, "current") : h("button", { class: "small", onclick: () => act("/api/restore", { event_id: W.event.id, doc, version_id: v.id }, `Version ${v.no} is the current text again.`) }, "Restore")),
      h("pre", { class: "out hidden" }, v.body))));
}

// 4. the checks: writing, citations, then your own reading
function checkSection() {
  const docs = docOrder().filter(d => W.docs[d].versions.length);
  return section("sec-check", 4, "Check",
    h("p", { class: "small soft" }, "First the writing check (spelling, grammar, clarity) and the citation check, then your own reading. Your computer's own spell checker may also underline words in the boxes as you type, where it offers one."),
    docs.length ? docs.map(checkBlock) : h("p", { class: "small soft" }, "Write and save something first (step 3)."));
}

const sigOf = (key, v, s) => `${key}:${v.id}:${s.by}:${s.offset}:${s.original}`;

function checkBlock(doc) {
  const eid = W.event.id, key = eid + ":" + doc, D = W.docs[doc], v = D.versions[0], c = D.check, E = editState(doc);
  const stale = !c || !c.current;
  const errors = c && c.citations ? c.citations.errors : [];
  const done = D.checked && D.checked.current;
  const sure = h("input", { type: "checkbox" });
  const mark = h("button", { class: "primary", disabled: true, onclick: () => act("/api/checked", { event_id: eid, doc }, `${DOCS[doc]} marked as checked.`) }, "Mark as checked");
  sure.addEventListener("change", () => { mark.disabled = !(sure.checked && !stale && !errors.length && !editState(doc).dirty); });
  return h("div", { class: "panel doc" }, h("h3", {}, `${DOCS[doc]}: version ${v.no}`),
    h("div", { class: "row" },
      h("button", { onclick: () => E.dirty ? saveDoc(doc) : act("/api/check", { event_id: eid, doc }) }, stale ? "Run the checks" : "Run the checks again"),
      h("button", { disabled: jobRunning() || null, onclick: () => run("/api/check/model", { event_id: eid, doc }) }, "Ask a model to check the writing too"),
      h("span", { class: "small soft" }, `Model: ${modelName("writing_check")}`)),
    E.dirty ? h("div", { class: "status" }, "The box in step 3 has changes that are not saved. Save them; the checks then run again.") : null,
    stale ? h("p", { class: "small soft" }, c ? "The text has changed since the last check." : "Not checked yet.") : [writingResults(doc, c, v), citationResults(c.citations)],
    h("div", { class: "panel" }, h("h3", {}, "Your own check"),
      done ? h("div", { class: "status" }, `Checked by ${D.checked.by} on ${when(D.checked.at)}.`) : [
        D.checked ? h("div", { class: "small soft" }, `Changed since ${D.checked.by} checked it on ${when(D.checked.at)}.`) : null,
        h("label", { class: "row small" }, sure, "I have read the whole text myself, with the warnings above."),
        h("div", { class: "row" }, mark, h("span", { class: "small soft" }, stale ? "Run the checks first." : errors.length ? "Fix the citation errors first." : ""))]));
}

function writingResults(doc, c, v) {
  const key = W.event.id + ":" + doc;
  const list = c.suggestions.filter(s => !ignored.has(sigOf(key, v, s)));
  return h("div", {}, h("h3", {}, `Writing (${list.length})`),
    c.model ? h("div", { class: "small soft" }, `Includes suggestions from a model (${c.model}).` + (c.model_note ? " " + c.model_note : "")) : null,
    list.length ? list.map(s => suggestionRow(doc, v, s)) : h("p", { class: "small soft" }, c.model ? "No suggestions." : "No suggestions from the quick checks. A model can look for more."));
}

const shown = t => /^\s+$/.test(t) ? `${t.length} space${t.length === 1 ? "" : "s"}` : `“${t}”`;

function suggestionRow(doc, v, s) {
  const key = W.event.id + ":" + doc;
  const fixable = s.replacement !== null && s.replacement !== undefined;
  const row = h("div", { class: "sugg" }, h("span", { class: "chip" }, s.kind), s.by === "model" ? h("span", { class: "chip" }, "model") : null,
    fixable ? [h("span", { class: "del" }, shown(s.original)), "→", h("span", { class: "ins" }, shown(s.replacement))] : h("span", {}, `“${s.original}…”`),
    h("span", { class: "small soft grow" }, s.why),
    fixable ? h("button", { class: "small", onclick: () => { if (accept(doc, s)) { row.classList.add("done"); row.querySelectorAll("button").forEach(b => { b.disabled = true; }); } } }, "Accept") : null,
    h("button", { class: "small", onclick: () => { ignored.add(sigOf(key, v, s)); row.remove(); } }, "Ignore"));
  return row;
}

// a change you accept goes into the box in step 3; it is kept when you save
function accept(doc, s) {
  const key = W.event.id + ":" + doc, E = editState(doc), box = document.getElementById("ed-" + key);
  const at = E.body.slice(s.offset, s.offset + s.original.length) === s.original ? s.offset : E.body.indexOf(s.original);
  if (at < 0) { say(jobEl, "Those words are no longer in the text.", true); return false; }
  E.body = E.body.slice(0, at) + s.replacement + E.body.slice(at + s.original.length);
  const shift = s.replacement.length - s.original.length;
  for (const o of W.docs[doc].check.suggestions) if (o !== s && o.offset > at) o.offset += shift;
  E.accepted[s.by === "model" ? "model" : "rules"] += 1;
  E.dirty = true;
  if (box) box.value = E.body;
  say(jobEl, "Changed in the text (step 3). Save there to keep it.");
  return true;
}

function citationResults(r) {
  return h("div", {}, h("h3", {}, "Citations"),
    h("div", { class: "small soft" }, `${r.cited_sentences} of ${plural(r.sentences, "sentence")} cite a source.`),
    r.errors.map(x => h("div", { class: "issue bad" }, "Error: " + x.text)),
    r.warnings.map(x => h("div", { class: "issue warn" }, "Check: " + x.text)),
    r.notes.map(x => h("div", { class: "issue small soft" }, x.text)),
    !r.errors.length && !r.warnings.length ? h("div", { class: "issue" }, "No problems found with the citations.") : null);
}

// 5. export
function exportSection() {
  const eid = W.event.id, docs = docOrder().filter(d => W.docs[d].versions.length);
  const blockers = W.export_blockers || [];
  const ex = lastExport && lastExport.eid === eid ? lastExport : null;
  return section("sec-export", 5, "Export",
    h("p", { class: "small soft" }, "Every export says it is a draft, who checked it, and whether a model helped. Citations are written as (Author, Year), with a reference list and each source's label. Publishing stays outside Othello."),
    blockers.length ? h("div", { class: "locked" }, h("div", {}, "The export opens once you have checked every text (step 4)."),
      h("ul", { class: "small" }, blockers.map(b => h("li", {}, b))), h("button", { onclick: () => go("sec-check") }, "Go to the checks")) : null,
    !docs.length || blockers.length ? null : [
      h("div", { class: "row" }, exportOrder().map(([f, t], i) => h("button", { class: i ? null : "primary", onclick: () => doExport(f) }, `Export as ${t.toLowerCase()}`))),
      ex ? h("div", { class: "panel" }, h("div", { class: "small" }, "Saved as ", h("code", {}, ex.path)),
        h("div", { class: "row" }, h("button", { onclick: openFolder }, "Open the exports folder"), downloadLink(ex)),
        h("details", {}, h("summary", {}, "Show what was exported"), h("pre", { class: "out" }, ex.content))) : null],
    W.exports.length ? h("details", { class: "small" }, h("summary", {}, `Earlier exports (${W.exports.length})`),
      W.exports.map(x => h("div", {}, `${short(x.at)} · ${FORMAT[x.format]} · ${x.by} · ${x.file}`))) : null);
}

// the format an admin chose in Settings comes first; the others stay available
function exportOrder() {
  const all = [["md", "Markdown"], ["txt", "Plain text"], ["html", "Web page"]], first = (W.settings || {}).export_format;
  return all.filter(([f]) => f === first).concat(all.filter(([f]) => f !== first));
}

function downloadLink(ex) {
  const url = URL.createObjectURL(new Blob([ex.content], { type: ex.media + ";charset=utf-8" }));
  return h("a", { href: url, download: ex.name, class: "btn" }, "Download a copy");
}

async function doExport(f) {
  try { const r = await api("/api/export", { event_id: W.event.id, format: f }); lastExport = { ...r, eid: W.event.id }; say(jobEl, `Exported: ${r.name}`); await draw(); go("sec-export"); }
  catch (e) { say(jobEl, e.message, true); }
}

async function openFolder() {
  try { await api("/api/exports/open", {}); } catch (e) { say(jobEl, e.message, true); }
}

async function record() {
  const r = await api("/api/record");
  fill(view, h("p", { class: "soft" }, r.check.ok ? `Stage 3's record is unbroken (${r.check.entries} entries).` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action), h("td", { class: "small soft" }, recordDetails(e))))));
}

poll().finally(() => T.pick(T.start));   // the state first, so the first view knows what is running
