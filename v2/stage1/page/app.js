"use strict";
const collectEl = document.getElementById("collect");
let seenCollect, collectTimer = null, typed = false;     // typed: words in the view that a redraw would lose
try { var closedCollect = sessionStorage.getItem("collect-closed"); } catch (e) { /* private window */ }
const view = document.getElementById("view"), jobEl = document.getElementById("job"), stepsEl = document.getElementById("steps");
let tab = null, S = null, timer = null, seenJob, focusEvent = null;
let NAMES = {};   // outlet web address -> the name you typed for its feed
const T = tabs(document.getElementById("tabs"), [["sources", "Sources"], ["events", "Events"], ["outlets", "Outlet profiles"],
  ["headlines", "Headlines"], ["record", "Record"]], id => { tab = id; draw(); });

async function draw() {
  const asked = tab;
  typed = false;
  try { await ({ sources, events, outlets, headlines, record }[asked])(); }
  catch (e) { fill(view, h("div", { class: "status bad" }, e.message)); }
  if (tab !== asked) return draw();    // another tab was chosen while this one was being drawn: that one is shown
}

// start a piece of background work; the page follows it until it ends
async function collect() {
  try { await api("/api/collect", {}); } catch (e) { return say(jobEl, e.message, true); }
  poll();
}
view.addEventListener("input", () => { typed = true; });
// what is in the view is out of date: it is drawn again, unless that would lose what someone is typing in it
function refresh() {
  if (!tab) return;
  if (typed) say(jobEl, "There is something new here. The page was not refreshed, to keep what you are typing. Choose its tab again to see it.");
  else draw();
}

async function run(path, body) {
  try { await api(path, body); } catch (e) { return say(jobEl, e.message, true); }
  poll();
}

// the stage's state now: its sources, counts, steps and the work running
async function fresh() {
  S = await api("/api/state");
  drawSteps();
  return S;
}

// checks every second while work runs, and every 5 seconds otherwise; the view is redrawn when work starts or ends
async function poll() {
  clearTimeout(timer);
  try { await fresh(); } catch (e) { say(jobEl, e.message, true); timer = setTimeout(poll, 5000); return; }
  const j = S.jobs.current, key = j ? j.name + j.started : null;
  if (j) {
    const pct = j.total ? Math.round(100 * j.done / j.total) : 0;
    const bar = h("div", { class: "bar" }, h("div"));
    fill(jobEl, h("div", {}, `${j.name}: ${j.message}`), bar);
    bar.firstChild.style.width = pct + "%";
    jobEl.className = "status";
  } else if (seenJob && S.jobs.last) {   // the work this page was following has ended
    const r = S.jobs.last;
    say(jobEl, r.status === "done" ? `${r.name}: finished. ${summary(r.result)}` : `${r.name} failed: ${r.error}`, r.status !== "done");
  }
  const changed = seenJob !== undefined && key !== seenJob;
  seenJob = key;
  drawCollect();
  if (changed) refresh();
  clearTimeout(timer);
  timer = setTimeout(poll, j ? 1000 : 5000);
}

function summary(r) {
  if (!r || typeof r !== "object") return "";
  const parts = [];
  for (const k of ["new", "seen", "events", "read", "refused", "failed", "extra_found", "listed"]) if (k in r) parts.push(`${k.replace("_", " ")}: ${r[k]}`);
  if (r.errors && r.errors.length) parts.push("problems: " + r.errors.map(e => typeof e === "string" ? e : `${e.source}: ${e.error}`).join("; "));
  if (r.window) parts.push(`searched ${r.window.from} to ${r.window.to}`);
  if (r.search_notes && r.search_notes.length) parts.push("search notes: " + r.search_notes.join("; "));
  if (r.credit) parts.push("some reports found through " + r.credit);
  return parts.join(", ");
}

// ---------------------------------------------------------------- guided steps
function drawSteps() {
  const s = S, st = s.steps || {}, c = s.counts, j = s.jobs.current;
  const col = st.collect, ov = st.overlaps, sent = st.handover;
  let next = null;
  if (!s.sources.length || !col) next = 1;
  else if (!ov || ov.at < col.at) next = 2;
  else if (!c.events) next = 1;
  else if (!c.researched) next = 3;
  else if (!sent || (c.last_research && sent.at < c.last_research)) next = 4;
  const steps = [
    { n: 1, title: "Collect headlines", done: !!col,
      what: !s.sources.length ? "Add a news feed under Sources first."
        : col ? `${short(col.at)}: ${col.new} new of ${col.seen} from ${plural(col.sources, "source")}${col.problems ? `, ${plural(col.problems, "problem")} (see Sources)` : ""}`
        : `${plural(s.sources.length, "source")} ready, not collected yet.`,
      button: s.sources.length ? ["Collect headlines", collect] : ["Add a source", () => T.pick("sources")] },
    { n: 2, title: "Find events", done: !!ov,
      what: ov ? `${plural(c.events, "event")} so far; last looked ${short(ov.at)}${ov.at < (col || {}).at ? ", before the latest headlines" : ""}.`
        : col ? "Group headlines that several outlets published." : "Collect headlines first.",
      button: ["Find events", () => run("/api/overlaps", {})], off: !col },
    { n: 3, title: "Research", done: c.researched > 0,
      what: c.events ? `${c.researched} of ${plural(c.events, "event")} researched.` : "Find events first.",
      button: ["Choose an event", () => T.pick("events")], off: !c.events, always: true },
    { n: 4, title: "Send to Stages 2 and 3", done: !!sent,
      what: sent ? `${plural(sent.events, "event")} sent ${short(sent.at)}${next === 4 ? "; research has changed since" : ""}.`
        : c.events ? "Not sent yet." : "Find events first.",
      button: ["Send on", sendToStage2], off: !c.events },
  ];
  fill(stepsEl, steps.map(x => {
    const gathering = s.collecting.current, running = (j && j.step === x.n) || (gathering && x.n === 1);
    // while headlines are collected only collecting itself and grouping them wait: the rest goes on
    const held = x.n === 1 ? gathering || j : x.n === 2 ? j || gathering : j;
    const [label, fn] = x.button;
    return h("li", { class: "step" + (running ? " running" : x.n === next ? " next" : x.done ? " done" : "") },
      h("div", { class: "head" }, h("span", { class: "num" }, x.done && !running && x.n !== next ? "✓" : String(x.n)), x.title),
      running ? h("div", { class: "tag" }, "Running now") : x.n === next ? h("div", { class: "tag" }, "Next step") : null,
      h("div", { class: "what" }, x.what),
      h("button", { class: x.n === next ? "primary" : null, disabled: x.off || (held && !x.always) ? true : null,
        title: held && !x.always ? `Wait for “${held.name}” to finish` : null, onclick: fn }, label));
  }));
}

// ---------------------------------------------------------------- the progress of a collection
// Its own panel, under the steps: what is read now, a bar for the whole run and running counts; then a summary that
// stays until it is closed. It is changed in place, so nothing else on the page moves or is drawn again.
async function followCollect() {
  clearTimeout(collectTimer);
  try { S.collecting = await api("/api/collecting"); } catch (e) { /* poll says what is wrong */ }
  if (!S.collecting.current) return poll();
  drawCollect();
}

function drawCollect() {
  clearTimeout(collectTimer);
  const c = S.collecting.current, l = S.collecting.last, id = c ? c.id : null;
  if (seenCollect !== undefined && seenCollect && !id) refresh();
  seenCollect = id;
  const x = c || l;
  if (!x || (!c && closedCollect === x.id)) { collectEl.className = "hidden"; return; }
  const r = c || { ...l, ...(l.result || {}) }, errors = r.errors || [], broken = !c && l.status === "failed";
  const dup = c ? c.duplicates || 0 : l.result ? l.result.seen - l.result.new : l.duplicates || 0, n = r.of || 0;
  const allFailed = !c && !broken && n > 0 && errors.length >= n;
  const pct = c ? (c.total ? Math.min(100, Math.round(100 * c.done / c.total)) : 0) : broken ? Math.round(100 * (l.done || 0) / (l.total || 1)) : 100;
  const names = errors.map(e => e.source).join(", ");
  const title = c ? (c.source ? `Collecting ${c.source}, ${c.nth} of ${n}` : c.phase === "languages" ? "All sources are read. Now the languages of the new headlines" : "Starting to collect")
    : broken ? `Collecting stopped${l.source ? " at " + l.source : ""}` : allFailed ? "Collecting failed: no source could be read"
    : errors.length ? `Finished, but ${errors.length} of ${plural(n, "source")} failed: ${names}` : `Finished: ${plural(n, "source")} read, no errors`;
  const stat = (k, v, bad) => h("div", { class: "stat" + (bad && v ? " bad" : "") }, h("strong", {}, v.toLocaleString()), h("span", {}, k));
  const bar = h("div", { class: "bar", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct, "aria-label": "Progress of the whole run" }, h("div"));
  bar.firstChild.style.width = pct + "%";
  const wasOpen = !!collectEl.querySelector("details[open]");
  collectEl.className = "panel collect " + (c ? "running" : broken || allFailed ? "failed" : errors.length ? "partly" : "finished");
  fill(collectEl,
    h("div", { class: "row" }, h("strong", { class: "grow", role: "status" }, c ? "" : broken || allFailed ? "✕ " : errors.length ? "! " : "✓ ", title), c ? h("span", { class: "small soft" }, pct + "%")
      : h("button", { class: "small", onclick: () => { closedCollect = x.id; try { sessionStorage.setItem("collect-closed", x.id); } catch (e) { /* private window */ } drawCollect(); } }, "Close")),
    bar,
    h("div", { class: "stats" }, stat("headlines collected", r.new || 0), stat("duplicates skipped", dup), stat(errors.length === 1 ? "error" : "errors", errors.length, true),
      !c && l.result && l.result.translated ? stat("translated into English", l.result.translated) : null),
    broken ? h("p", { class: "bad" }, l.error + " What was collected before this is kept.") : null,
    errors.length ? h("ul", { class: "small bad" }, errors.map(e => h("li", {}, h("strong", {}, e.source), ": " + e.error))) : null,
    !c && l.result && l.result.problem ? h("p", { class: "small soft" }, "Translation: " + l.result.problem) : null,
    (r.read || []).length ? h("details", { class: "small", open: wasOpen || null }, h("summary", {}, `Sources read so far: ${r.read.length} of ${n}`.replace(c ? "" : " so far", "")),
      h("ul", {}, r.read.map(s => h("li", {}, s.source + ": ", s.failed ? h("span", { class: "bad" }, "failed") : `${s.new} new, ${plural(s.duplicates, "duplicate")}`)))) : null,
    c ? h("div", { class: "small soft" }, "You can go on working in Othello meanwhile.") : null);
  if (c) collectTimer = setTimeout(followCollect, 500);
}

async function sendToStage2() {
  try { const r = await api("/api/handover", {}); say(jobEl, `Sent ${plural(r.events, "event")} to Stage 2 (Social media) and Stage 3 (Review and writing).`); }
  catch (e) { say(jobEl, e.message, true); }
  await fresh();
}

// ---------------------------------------------------------------- sources
async function sources() {
  const s = await fresh();
  const name = h("input", { placeholder: "Name (e.g. BBC News)" }), url = h("input", { class: "grow", placeholder: "The site's address or its feed's, https://…" });
  const gq = h("input", { class: "grow", placeholder: "Words to search in GDELT (through Clavis)" });
  fill(view,
    h("div", { class: "panel" }, h("strong", {}, "Clavis: "), s.clavis.ok ? h("span", { class: "chip ok" }, "built in, research service ready")
      : h("span", { class: "chip bad" }, s.clavis.error || "not reachable"),
      gdeltLine(s.clavis.gdelt_files)),
    h("h2", {}, "Sources"),
    s.sources.length ? h("table", {}, h("tr", {}, h("th", {}, "Name"), h("th", {}, "Kind"), h("th", {}, "Address or search"), h("th", {}, "Last run"), h("th")),
      s.sources.map(x => h("tr", {}, h("td", { class: "name" }, x.name), h("td", { class: "fit" }, x.kind === "rss" ? "Feed" : "GDELT"),
        h("td", { class: "small" }, x.url ? link(x.url) : x.query,
          x.feed_url && x.feed_url !== x.url ? h("div", { class: "soft" }, "Reads ", link(x.feed_url), ` (${x.feed_how})`) : null),
        h("td", { class: "small" + (String(x.last_status || "").startsWith("error") ? " status bad" : "") }, x.last_status || "never",
          x.last_run ? h("div", { class: "soft" }, short(x.last_run)) : null),
        h("td", { class: "fit" }, h("button", { onclick: async () => { await api("/api/sources/remove", { id: x.id }); draw(); } }, "Remove")))))
      : h("p", { class: "soft" }, "No sources yet. Add a news feed below."),
    h("div", { class: "panel" }, h("h3", {}, "Add a news feed"), h("div", { class: "row" }, name, url,
      h("button", { onclick: async () => { try { await api("/api/sources", { kind: "rss", name: name.value, url: url.value }); draw(); } catch (e) { say(jobEl, e.message, true); } } }, "Add")),
      h("div", { class: "small soft" }, "The name you give is the name Othello shows for this outlet. Give the site's address: Othello looks for its feed when it collects headlines, and shows which one it reads. Adding a site lets Stage 1 contact that site and the public address it gives for its feed; nothing else.")),
    h("div", { class: "panel" }, h("h3", {}, "Add a GDELT search"), h("div", { class: "row" }, gq,
      h("button", { onclick: async () => { try { await api("/api/sources", { kind: "gdelt", query: gq.value }); draw(); } catch (e) { say(jobEl, e.message, true); } } }, "Add"))),
    h("div", { class: "small soft" }, "Stage 1 may contact: " + s.allowed.join(", ")));
}

// ---------------------------------------------------------------- events
async function events() {
  const { events, names } = await api("/api/events");
  NAMES = names || {};
  if (!events.length) return fill(view, h("p", { class: "soft" }, "No events yet. Use steps 1 and 2 above: collect headlines, then find events."));
  fill(view, h("p", { class: "small soft" }, `${plural(events.length, "event")}, newest first (by each story's latest report). `
    + "The number on each card is how many different outlets published the story."), events.map(eventCard));
  if (focusEvent) {
    const el = document.getElementById("ev-" + focusEvent);
    focusEvent = null;
    if (el) el.scrollIntoView({ block: "start" });
  }
}

function eventCard(e) {
  const comp = e.comparison, j = S && S.jobs.current;
  const mine = j && j.event_id === e.id, busy = !!j;
  const wait = busy ? `Wait for “${j.name}” to finish` : null;
  const nm = namer(NAMES, e.outlets, e.articles.map(a => ({ domain: a.outlet, name: a.outlet_name })));
  const byOutlet = {};
  for (const c of e.claims) (byOutlet[c.outlet] = byOutlet[c.outlet] || []).push(c);
  const when2 = e.first_seen && e.last_seen && e.first_seen !== e.last_seen
    ? `First reported ${short(e.first_seen, true)}, latest ${short(e.last_seen, true)}` : e.first_seen ? `Reported ${short(e.first_seen, true)}` : e.origin === "social" ? `Begun ${short(e.created_at, true)}` : "No times given";
  return h("div", { class: "panel", id: "ev-" + e.id },
    h("div", { class: "event-head" },
      h("div", { class: "count", title: "Different outlets that published this story" }, h("strong", {}, e.outlet_count), h("span", {}, e.outlet_count === 1 ? "outlet" : "outlets")),
      h("div", { class: "grow" }, h("h2", {}, e.title), titleNote(e), fromSocial(e),
        h("div", {}, e.outlets.map(o => h("span", { class: "chip", title: o.domain }, outletAt(o)))),
        e.found_outlets ? h("div", { class: "small" }, `Clavis's news search found ${plural(e.found_outlets, "more outlet")} with a report that may be this story (see “Other reports found”).`) : null,
        h("div", { class: "small soft" }, `${when2} · ${plural(e.articles.length, "article")} · `,
          mine ? h("span", { class: "chip now" }, "Researching now") : e.researched_at ? "researched " + short(e.researched_at) : "not researched yet")),
      mine ? null : h("div", { class: "actions" },
        h("button", { class: e.researched_at ? null : "primary", disabled: busy || null, title: wait, onclick: () => run("/api/research", { event_id: e.id }) },
          e.researched_at ? "Research again" : "Research through Clavis"),
        e.claims.length && e.researched_at ? h("button", { disabled: busy || null, title: wait, onclick: () => run("/api/compare", { event_id: e.id }) }, "Compare again") : null)),
    comp ? comparison(comp, e, nm) : null,
    e.articles.length ? null : h("p", { class: "small soft" }, "No news report yet. “Research through Clavis” searches the news for this event's title, in the days since it was begun and the two before."),
    e.articles.length ? h("details", {}, h("summary", {}, "Articles and how each was read"),
      h("table", {}, e.articles.map(a => h("tr", {},
        h("td", {}, h("span", { class: "chip", title: a.outlet }, a.outlet_name || a.outlet), a.role === "research" ? h("span", { class: "chip" }, "found by search") : null),
        h("td", {}, headline(a, undefined, correct), a.summary ? h("div", { class: "small soft" }, a.summary) : null,
          a.wire_credit ? h("div", { class: "small" }, "Credits a news agency: " + a.wire_credit) : null),
        h("td", { class: "small" }, when(a.published_at), h("div", { class: "soft" }, a.time_is || "")),
        h("td", { class: "small" }, readChip(a.read_status), a.read_note ? h("div", { class: "soft" }, a.read_note) : null),
        h("td", {}, h("button", { class: "small", title: "This article is about something else",
          onclick: async () => { await api("/api/events/remove-article", { event_id: e.id, article_id: a.id }); draw(); } }, "Remove from this event")))))) : null,
    foundList(e, nm),
    h("details", {}, h("summary", {}, `Claims by outlet (${e.claims.length})`),
      Object.entries(byOutlet).map(([o, cs]) => h("div", {}, h("h3", { title: o }, nm(o)),
        h("ul", {}, cs.map(c => h("li", {}, c.text, c.number ? h("span", { class: "chip" }, c.number) : null,
          c.who ? h("span", { class: "small soft" }, " · credited to " + c.who) : null,
          c.grounded === 0 ? h("span", { class: "chip warn", title: "A figure or quote in this claim was not found in the article" }, "check") : null,
          c.method === "person" ? h("span", { class: "chip" }, "added by you") : null,
          c.quote ? h("blockquote", {}, "“" + c.quote + "”") : null,
          h("button", { class: "small", onclick: async () => { await api("/api/claims/remove", { id: c.id }); draw(); } }, "Remove")))))),
      e.articles.length ? addClaim(e, nm) : null));
}

// An event a person began from posts in Stage 2. Until a news report is found it says so plainly; afterwards, in small print.
function fromSocial(e) {
  if (e.origin !== "social") return null;
  const posts = h("details", { class: "small" }, h("summary", {}, `Begun from ${plural(e.social_posts.length, "social media post")} by ${e.started_by}, ${short(e.created_at, true)}`),
    e.social_posts.map(p => h("div", {}, link(p.url, `${p.author || "author not known"} on ${p.platform}`))));
  return h("div", {}, e.outlet_count ? null : [h("span", { class: "chip warn" }, "began from social media"),
    h("span", { class: "small soft" }, " no news report of it has been found yet. A post is not news evidence.")], posts);
}

function readChip(s) {
  if (!s) return h("span", { class: "chip" }, "not read");
  return h("span", { class: "chip " + (s === "done" ? "ok" : s === "refused" ? "warn" : "bad") },
    s === "done" ? "read" : s === "refused" ? "not read (site asks robots not to)" : "could not read");
}

function comparison(c, e, nm) {
  const flagsByTopic = {};
  for (const f of e.flags) (flagsByTopic[f.topic] = flagsByTopic[f.topic] || []).push(f);
  return h("div", {},
    c.note ? h("p", { class: "soft" }, c.note) : null,
    (c.conflicts || []).length ? h("h3", {}, "Conflicting accounts") : null,
    (c.conflicts || []).map(x => h("div", { class: "conflict" }, h("strong", {}, x.topic),
      h("div", { class: "versions" }, (x.versions || []).map(v => h("div", { class: "version" + ((x.outliers || []).includes(v.outlet) ? " outlier" : "") },
        h("div", { class: "small soft", title: v.outlet }, nm(v.outlet) + ((x.outliers || []).includes(v.outlet) ? " · differs from most outlets" : "")), v.says))),
      (flagsByTopic[x.topic] || []).map(f => h("div", { class: "row small" }, `Flag on ${nm(f.outlet)}: ${f.status}`,
        f.status === "open" ? h("button", { onclick: async () => { await api("/api/flags/decide", { id: f.id }); draw(); } }, "Keep the flag") : null,
        f.status === "open" ? h("button", { onclick: async () => { await api("/api/flags/decide", { id: f.id, dismiss: true }); draw(); } }, "Not a real difference") : null)))),
    (c.agreed || []).length ? h("h3", {}, "Reported the same way by several outlets") : null,
    (c.agreed || []).map(x => h("div", { class: "agree" }, x.claim, " ", (x.outlets || []).map(o => outletChip(nm, o)))),
    (c.only_one || []).length ? h("details", {}, h("summary", {}, `Reported by one outlet only (${c.only_one.length})`),
      h("ul", {}, c.only_one.map(x => h("li", {}, outletChip(nm, x.outlet), " ", x.claim)))) : null,
    h("div", { class: "small soft" }, "Compared by " + (e.compared_by || "?") + ". Nothing is hidden: every outlet's version is shown, and differences are flagged, not removed."));
}

function addClaim(e, nm) {
  const art = h("select", {}, e.articles.map(a => h("option", { value: a.id }, nm(a.outlet) + ": " + (a.headline_en || a.headline).slice(0, 60))));
  const text = h("input", { class: "grow", placeholder: "The claim, in your words" }), ai = aiDraft(text, "claim", e.id, () => ({ event_id: e.id, article_id: Number(art.value) })), num = h("input", { placeholder: "Figure (optional)" });
  return h("div", { class: "row" }, art, text, num, h("button", { onclick: async () => {
    if (!text.value.trim()) return;
    await api("/api/claims", { event_id: e.id, article_id: Number(art.value), text: text.value, number: num.value || null, drafted_by: aiModel("claim", e.id) }); aiSaved("claim", e.id); draw(); } }, "Add a claim"), ai);
}

// ---------------------------------------------------------------- outlet profiles
async function outlets() {
  const { outlets } = await api("/api/outlets");
  const nm = namer(outlets);
  if (!outlets.length) return fill(view, h("p", { class: "soft" }, "No outlets yet. They appear when headlines are collected."));
  fill(view, h("div", { class: "lead soft small" }, "A profile builds up as events are researched. A difference from other outlets is not proof of error.",
      h("details", { class: "help" }, h("summary", {}, "What the figures mean"),
        h("ul", {},
          h("li", {}, "“First to report”: events where this outlet's article has the earliest time."),
          h("li", {}, "“Agrees”: points the comparison found reported the same way by this outlet and others."),
          h("li", {}, "“Differs from most”: points where this outlet's account disagreed with most other outlets and you kept the flag. Flags a model raised that you have not looked at yet are shown as “to review” and do not count."),
          h("li", {}, "Each difference is listed with the other versions, so you can judge it.")))),
    h("table", {}, h("tr", {}, ["Outlet", "Articles", "Events", "First to report", "Agrees", "Differs from most (kept)", "Read through Clavis", "Credits agencies"].map(t => h("th", {}, t))),
      outlets.map(o => [h("tr", {}, h("td", {}, h("strong", {}, outletName(o)), o.name ? h("div", { class: "small soft" }, o.domain) : null,
          h("div", { class: "small", title: o.country_from ? "From: " + o.country_from : null }, o.country || "country unknown"),
          o.owner_group ? h("div", { class: "small" }, "Owner: " + o.owner_group) : null,
          o.notes ? h("div", { class: "small soft" }, o.notes) : null, outletEdit(o)),
        h("td", {}, o.articles), h("td", {}, o.events), h("td", {}, o.first_to_report), h("td", {}, o.agreed_points),
        h("td", {}, o.outlier_points ? h("span", { class: "chip warn" }, o.outlier_points) : "0",
          o.flags_to_review ? h("div", { class: "small" }, `${o.flags_to_review} flag(s) to review`) : null,
          o.agreement_rate !== null ? h("div", { class: "small soft" }, `agreement ${Math.round(o.agreement_rate * 100)}%${o.flags_to_review ? " before review" : ""}`) : null),
        h("td", { class: "small" }, Object.entries(o.reads).map(([k, v]) => h("div", {}, `${k}: ${v}`))),
        h("td", { class: "small" }, (o.wire_credits || []).join(", "))),
      o.flags.length ? h("tr", {}, h("td", { colspan: 8 }, h("details", {}, h("summary", { class: "small" }, `Differences recorded for ${outletName(o)}`),
        o.flags.map(f => h("div", { class: "conflict small" }, h("strong", {}, f.event + " · " + f.topic), h("div", {}, outletName(o) + " said: " + f.outlet_says),
          h("div", { class: "soft" }, "Others: " + (f.others ? f.others.map(x => `${nm(x.outlet)}: ${x.says}`).join("; ") : f.others_say)),
          h("div", {}, "Status: " + f.status)))))) : null])));
}

// owner and notes open only when asked for, so each outlet keeps one row
function outletEdit(o) {
  const owner = h("input", { value: o.owner_group || "", placeholder: "Owner or group (optional)" });
  const country = h("input", { value: o.country || "", placeholder: "Country (empty: as Wikidata records it)" });
  const notes = h("textarea", { placeholder: "Your notes on this outlet" });
  notes.value = o.notes || "";
  return h("details", { class: "small" }, h("summary", {}, o.owner_group || o.notes ? "Edit country, owner and notes" : "Add country, owner or notes"),
    h("div", { class: "panel" }, country, owner, notes, aiDraft(notes, "outlet", o.id, () => ({ id: o.id })), h("button", { onclick: async () => {
      await api("/api/outlets/update", { id: o.id, country: country.value, owner_group: owner.value, notes: notes.value, drafted_by: aiModel("outlet", o.id) }); aiSaved("outlet", o.id); say(jobEl, "Saved."); draw(); } }, "Save")));
}

// ---------------------------------------------------------------- headlines
async function correct(text, en, drafted_by) {
  try { await api("/api/headlines/correct", { text, en, drafted_by }); say(jobEl, en.trim() ? "Saved: your translation is shown from now on." : "Removed: the machine will translate it again."); } catch (e) { say(jobEl, e.message, true); }
  draw();
}

// how many headlines are in other languages, and what to do when the translator is not on this computer
function languagesLine() {
  const w = S && S.headlines; if (!w || !w.other) return null;
  const busy = !!(S.jobs.current || S.collecting.current);
  return h("div", { class: "panel small" }, `${plural(w.other, "headline")} in other languages: ${w.translated} translated into English on this computer`, w.waiting ? `, ${w.waiting} waiting. ` : ".",
    w.waiting ? [h("button", { class: "small", disabled: busy || null, onclick: () => run("/api/headlines", {}) }, "Translate the waiting headlines"),
      h("span", { class: "soft" }, " If they stay waiting, an admin can download the translator in Settings, under Models on this computer.")] : null);
}

async function headlines() {
  const { articles } = await api("/api/articles");
  const url = h("input", { class: "grow", placeholder: "Article address" }), head = h("input", { class: "grow", placeholder: "Headline" });
  fill(view, languagesLine(), h("div", { class: "panel row" }, url, head, h("button", { onclick: async () => { await api("/api/articles", { rows: [{ url: url.value, headline: head.value }] }); draw(); } }, "Add by hand")),
    h("table", {}, h("tr", {}, h("th", { class: "name" }, "Outlet"), h("th", {}, "Headline"), h("th", { class: "nowrap" }, "Time"), h("th", {}, "Event")),
      articles.map(a => h("tr", {}, h("td", { class: "name", title: a.outlet }, a.outlet_name || a.outlet), h("td", {}, headline(a, undefined, correct)),
        h("td", { class: "small nowrap" }, short(a.published_at)),
        h("td", { class: "small" }, a.event_id ? h("a", { href: "#", title: a.event_title, onclick: ev => { ev.preventDefault(); focusEvent = a.event_id; T.pick("events"); } },
          a.event_title.length > 48 ? a.event_title.slice(0, 47).trimEnd() + "…" : a.event_title) : "")))));
}

async function record() {
  const r = await api("/api/record");
  fill(view, h("p", { class: "soft" }, r.check.ok ? `Stage 1's record is unbroken (${r.check.entries} entries).` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action), h("td", { class: "small soft" }, recordDetails(e))))));
}

poll().finally(() => T.pick(T.start));   // the state first, so the first view knows what is running

// GDELT's 15-minute files, kept by Clavis: what they cover, and the credit GDELT's terms ask for
function gdeltLine(g) {
  if (!g) return h("div", { class: "small soft" }, "GDELT's 15-minute files: off.");
  const when = t => (t || "").slice(0, 16).replace("T", " ");
  const what = g.articles ? `${g.articles.toLocaleString()} articles kept, ${when(g.from)} to ${when(g.to)} UTC` : "being downloaded, none kept yet";
  return h("div", { class: "small soft" }, `GDELT's 15-minute files: ${what}${g.last_problem ? " (last problem: " + g.last_problem + ")" : ""}. Data: `,
    link("https://www.gdeltproject.org/", "The GDELT Project"), ".");
}

// every report Clavis's news search found for an event: the first few are read automatically, the person may read more
function foundList(e, nm) {
  const f = e.found || [];
  if (!f.length) return null;
  const outlets = new Set(f.map(r => r.site)).size;
  const langs = new Set(f.map(r => r.language || "English")).size;
  const gdelt = f.some(r => r.credit);
  return h("details", {}, h("summary", {}, `Other reports found (${f.length} from ${outlets} outlets, ${langs} language${langs === 1 ? "" : "s"})`),
    h("p", { class: "small soft" }, "Found by Clavis's news search inside the event's dates. The first few from new outlets are read automatically; press “Read and add” to read another. A headline in another language was matched on the names GDELT found in the article, so check that it is about this event."),
    h("table", {}, f.map(r => h("tr", {},
      h("td", {}, outletChip(nm, r.site)),
      h("td", {}, headline(r, r.title || "", correct),
        r.copies ? h("div", { class: "small soft" }, `The same headline at ${r.copies} other outlet${r.copies === 1 ? "" : "s"} (often one agency's story)`) : null,
        r.matched_on ? h("div", { class: "small soft" }, "Matched on " + r.matched_on) : null),
      h("td", { class: "small" }, when(r.date), h("div", { class: "soft" }, r.date_is || ""), h("div", { class: "soft" }, r.source || "")),
      h("td", { class: "fit" }, r.article_id ? readChip(r.read_status)
        : h("button", { class: "small", onclick: () => run("/api/found/read", { id: r.id }) }, "Read and add"))))),
    gdelt ? h("p", { class: "small soft" }, "Some reports found through ", link("https://www.gdeltproject.org/", "The GDELT Project"), ".") : null);
}
