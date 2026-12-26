"use strict";
// Stage 2's page. "From an event" is a list of events; choosing one opens its workspace, with five steps above. "Social
// Sources" (social.js) needs no event. Both save to the same posts, listed under "Saved posts".
const view = document.getElementById("view"), jobEl = document.getElementById("job"), stepsEl = document.getElementById("steps");
let tab = null, S = null, D = null, timer = null, seenJob, stepsSig = null, sentAt, seenWaiting = 0;
const wordsFor = {};   // search words a person edited, kept while the page redraws
let chosen = null;
try { chosen = Number(localStorage.getItem("event:" + location.port)) || null; } catch (e) { /* private window */ }
const T = tabs(document.getElementById("tabs"), [["events", "From an event"], ["social", "Social Sources"], ["posts", "Saved posts"], ["record", "Record"]], id => {
  tab = id;
  document.body.classList.toggle("in-social", id === "social");      // the platform's page gets all the room there is
  document.body.classList.toggle("no-steps", id !== "events" && id !== "record");
  Social.left();
  draw();
});
const SITE = { x: "X", tiktok: "TikTok", youtube: "YouTube", instagram: "Instagram", facebook: "Facebook", reddit: "Reddit" };
// Settings chooses which are switched on. X, TikTok and YouTube open in Social Sources; the others in a window of their own.
const platforms = () => S && S.platforms ? S.platforms.map(p => p[0]).filter(p => SITE[p]) : Object.keys(SITE);
const current = () => D && chosen ? D.events.find(e => e.id === chosen) || null : null;
// an event's outlets by the names typed in Stage 1 (posts not linked to an event use every name Stage 1 sent)
const namesFor = e => namer(D && D.names, e ? e.outlets : []);

function choose(id) {
  chosen = id;
  try { id ? localStorage.setItem("event:" + location.port, id) : localStorage.removeItem("event:" + location.port); } catch (e) { /* ignore */ }
  window.scrollTo(0, 0);
  tab === "events" ? draw() : T.pick("events");
}

async function draw() {
  try {
    D = await api("/api/events");
    if (chosen && !current()) chosen = null;
    drawSteps();
    if (tab === "social") { await Social.draw(); return tab === "social" ? undefined : draw(); }
    if (tab === "posts") return savedPosts();
    if (tab === "record") { await record(); return tab === "record" ? undefined : draw(); }
    const e = current();
    e ? workspace(e) : list();
  } catch (e) { fill(view, h("div", { class: "status bad" }, e.message)); }
}

// the events and posts as they are now, without drawing the page again
async function fresh() { D = await api("/api/events"); drawSteps(); }

async function run(path, body) {
  try { await api(path, body); } catch (e) { return say(jobEl, e.message, true); }
  poll();
}

// checks every second while work runs, and every 5 seconds otherwise; the view is redrawn when work starts or ends
async function poll() {
  clearTimeout(timer);
  try { S = await api("/api/state"); } catch (e) { say(jobEl, e.message, true); timer = setTimeout(poll, 5000); return; }
  const j = S.jobs.current, key = j ? j.name + j.started : null;
  if (j) {
    const bar = h("div", { class: "bar" }, h("div"));
    fill(jobEl, h("div", {}, `${j.name}: ${j.message}`), bar);
    bar.firstChild.style.width = (j.total ? Math.round(100 * j.done / j.total) : 0) + "%";
    jobEl.className = "status";
  } else if (seenJob && S.jobs.last) {
    const r = S.jobs.last;
    say(jobEl, r.status === "done" ? `${r.name}: finished.` + ((r.result || {}).errors || []).map(x => " " + x).join("") : `${r.name} failed: ${r.error}`, r.status !== "done");
  }
  const changed = seenJob !== undefined && key !== seenJob;
  seenJob = key;
  // events newly sent to this stage appear by themselves in the list; an open event waits, so nothing being written is disturbed
  const sent = S.inbox.made_at || null, arrived = sentAt !== undefined && sent !== sentAt && !chosen;
  sentAt = sent;
  // an event begun here has its number now
  const numbered = seenWaiting && seenWaiting > S.waiting.length; seenWaiting = S.waiting.length;
  if (tab && ((changed && tab !== "posts") || arrived || numbered) && tab !== "social") draw(); else drawSteps();
  clearTimeout(timer);
  timer = setTimeout(poll, j ? 1000 : 5000);
}

// ---------------------------------------------------------------- guided steps, for the event chosen
function drawSteps() {
  if (!D || !S) return;
  const e = current(), j = S.jobs.current;
  const caps = e ? e.captures : [], n = caps.length, read = caps.filter(c => c.reading).length;
  const bySite = {};
  for (const c of caps) bySite[c.platform] = (bySite[c.platform] || 0) + 1;
  const b = e && e.brief, stale = b && n !== b.captures_then;
  const sent = S.handover, sentStale = sent && D.changed_at && sent.made_at < D.changed_at;
  let next = null;
  if (!e) next = D.events.length ? 1 : null;
  else if (!n) next = 2;
  else if (read < n) next = 3;
  else if (!b || stale) next = 4;
  else if (!sent || sentStale) next = 5;
  const steps = [
    { n: 1, title: "Choose an event", done: !!e,
      what: e ? e.title : D.events.length ? `${plural(D.events.length, "event")} from Stage 1. Pick one below.` : "No events from Stage 1 yet. In Stage 1, use step 4, “Send to Stages 2 and 3”.",
      buttons: e ? [["All events", () => choose(null), true]] : [] },
    { n: 2, title: "Search and save posts", done: n > 0, words: !!e,
      what: !e ? "Choose an event first." : n ? `${plural(n, "post")} saved (` + Object.entries(bySite).map(([k, v]) => `${v} from ${SITE[k] || k}`).join(", ") + ")."
        : "No posts saved yet. X, TikTok and YouTube open in Social Sources; the others in a window of their own.",
      buttons: [], platforms: !!e, off: !e },
    { n: 3, title: "Read the saved posts", done: n > 0 && read === n,
      what: !e ? "Choose an event first." : !n ? "Save posts first." : `${read} of ${plural(n, "post")} read.`,
      buttons: [["Read the saved posts", () => run("/api/read", { event_id: e.id })]], off: !e || !n || read === n },
    { n: 4, title: "Write the brief", done: !!b && !stale,
      what: !e ? "Choose an event first." : b ? `Written ${short(b.made_at)} from ${plural(b.captures_then, "post")}${stale ? "; saved posts have changed since" : ""}.`
        : n ? "Not written yet." : "Save posts first.",
      buttons: [[b ? "Write it again" : "Write the brief", () => run("/api/brief", { event_id: e.id })]], off: !e || !n },
    { n: 5, title: "Send to Stage 3", done: !!sent && !sentStale,
      what: sent ? `Sent ${short(sent.made_at, true)}: ${plural(sent.posts, "post")} from ${plural(sent.events, "event")}${sentStale ? "; posts have changed since" : ""}.`
        : "Not sent yet. Stage 3 (Review and writing) uses the posts as sources.",
      buttons: [[sent ? "Send again" : "Send to Stage 3", sendToStage3, true]], off: false },
  ];
  stepsEl.style.setProperty("--n", steps.length);
  // redraw only when something changed, so search words being typed are not lost
  const sig = JSON.stringify([steps.map(x => [x.what, x.done, x.off, x.buttons.map(y => y[0])]), next, j && [j.step, j.name], e && e.id, !!j, platforms()]);
  if (sig === stepsSig) return;
  stepsSig = sig;
  fill(stepsEl, steps.map(x => {
    const running = j && j.step === x.n && j.event_id === chosen;
    return h("li", { class: "step" + (running ? " running" : x.n === next ? " next" : x.done ? " done" : "") },
      h("div", { class: "head" }, h("span", { class: "num" }, x.done && !running && x.n !== next ? "✓" : String(x.n)), x.title),
      running ? h("div", { class: "tag" }, "Running now") : x.n === next ? h("div", { class: "tag" }, "Next step") : null,
      h("div", { class: "what" }, x.what),
      x.words ? wordsInput(e) : null,
      x.platforms ? h("div", { class: "row platforms" }, h("span", { class: "small soft" }, "Search on:"),
        platforms().map(p => h("button", { class: x.n === next ? "primary" : null, disabled: j ? true : null,
          title: S.social.includes(p) ? `Opens ${SITE[p]}'s own search in Social Sources` : `Opens ${SITE[p]}'s own search in its own window`, onclick: () => browse(e.id, p) }, SITE[p]))) : null,
      x.buttons.length ? h("div", { class: "row" }, x.buttons.map(([label, fn, always]) => h("button", {
        class: x.n === next ? "primary" : null, disabled: (x.off && !always) || (j && !always) ? true : null,
        title: j && !always ? `Wait for “${j.name}” to finish` : null, onclick: fn }, label))) : null);
  }));
}

// The search words wrap onto more lines and the box grows with them, so every word stays in view, however narrow
// the window. Enter searches X, as before; the words are sent on one line.
function wordsInput(e) {
  const box = h("textarea", { id: "search-words", class: "words", rows: 1, spellcheck: "false", value: wordsFor[e.id] ?? e.search_words });
  box.addEventListener("input", () => { wordsFor[e.id] = box.value; fitWords(box); });
  box.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); browse(e.id, "x"); } });
  requestAnimationFrame(() => fitWords(box));
  return [h("label", { class: "words" }, h("span", {}, "Search words (you can change them)"), box), aiDraft(box, "words", e.id, () => ({ event_id: e.id }))];
}
function fitWords(box) { box.style.height = "auto"; box.style.height = box.scrollHeight + 2 + "px"; }
addEventListener("resize", () => { const box = document.getElementById("search-words"); if (box) fitWords(box); });

async function sendToStage3() {
  try { const r = await api("/api/handover", {}); say(jobEl, `Sent ${plural(r.events, "event")} to Stage 3.`); stepsSig = null; poll(); }
  catch (err) { say(jobEl, err.message, true); }
}

async function browse(eventId, site) {
  const e = D.events.find(x => x.id === eventId);
  const words = wordsFor[eventId] ?? e.search_words;
  if (S && S.social.includes(site)) return Social.from(e, site, words);
  try {
    await api("/api/browse", { event_id: eventId, site, words });
    say(jobEl, `${SITE[site]}'s own search opened in its own window. Posts you save there appear below.`);
  } catch (err) { say(jobEl, err.message, true); }
}

// ---------------------------------------------------------------- the list of events
function clavisNote() {
  if (!S) return null;
  if (!S.clavis.ok) return h("div", { class: "status bad" }, "Clavis is not reachable: " + (S.clavis.error || ""));
  if (!S.clavis.browse) return h("div", { class: "status" }, "Clavis's research window opens only in Othello's own window, not when Othello runs in a web browser. You can still add posts by hand.");
  return null;
}

function countBadge(e, small) {
  return h("div", { class: "count" + (small ? " small" : ""), title: "Different outlets that published this story (from Stage 1)" },
    h("strong", {}, e.outlet_count), h("span", {}, e.outlet_count === 1 ? "outlet" : "outlets"));
}

function list() {
  const other = h("p", { class: "small" }, "You do not need an event to begin: ", h("button", { class: "small", onclick: () => T.pick("social") }, "Open Social Sources"));
  if (!D.events.length) return fill(view, clavisNote(), h("p", { class: "soft" }, "No events from Stage 1 yet. In Stage 1, use step 4, “Send to Stages 2 and 3”."), other, waitingNote());
  fill(view, clavisNote(), waitingNote(),
    h("p", { class: "small soft" }, S && S.inbox.made_at ? `${plural(D.events.length, "event")}, from Stage 1's list sent ${short(S.inbox.made_at, true)}. Newest first, by each story's latest report.` : plural(D.events.length, "event") + "."),
    h("table", { class: "pick" }, h("tr", {}, h("th", {}, "Outlets"), h("th", {}, "Event"), h("th", {}, "Saved posts"), h("th", {}, "Brief"), h("th")),
      D.events.map(e => {
        const n = e.captures.length;
        return h("tr", { onclick: () => choose(e.id) },
          h("td", { class: "fit" }, countBadge(e, true)),
          h("td", {}, h("strong", {}, e.title), titleNote(e), fromSocial(e),
            h("div", { class: "small soft" }, (e.outlets || []).map(outletAt).join(" · "), e.last_seen ? ` · latest ${short(e.last_seen, true)}` : "")),
          h("td", { class: "small nowrap" }, n ? plural(n, "post") : "none yet"),
          h("td", { class: "small nowrap" }, e.brief ? "written " + short(e.brief.made_at) : "not yet"),
          h("td", { class: "fit" }, h("button", { onclick: ev => { ev.stopPropagation(); choose(e.id); } }, "Open")));
      })),
    other,
    h("p", { class: "small soft" }, "Saved posts reach Stage 3 (Review and writing) when you send them: step 5. ",
      h("button", { class: "small", onclick: sendToStage3 }, "Send to Stage 3 now")));
}

// an event that began from posts says so until Stage 1 finds a news report of it: a post is not news evidence
const fromSocial = e => e.origin === "social" && !e.outlet_count ? h("div", {}, h("span", { class: "chip warn", title: "No news report of it has been found yet. A post is not news evidence." }, "began from social media"),
  h("span", { class: "small soft" }, " no news report found yet")) : null;
const waitingNote = () => D.waiting.length ? h("div", { class: "status" }, D.waiting.map(w => h("div", {}, `“${w.title}” waits for its number from Stage 1. It appears by itself.`))) : null;

// ---------------------------------------------------------------- every saved post, with or without an event
const picked = new Set();
let only = "all";
function savedPosts() {
  for (const id of [...picked]) if (!D.posts.some(p => p.id === id)) picked.delete(id);
  const loose = D.posts.filter(p => !p.events.length).length;
  const kinds = [["all", `All posts (${D.posts.length})`], ["loose", `Without an event (${loose})`], ...Object.entries(SITE).filter(([k]) => D.posts.some(p => p.platform === k)).map(([k, n]) => [k, "From " + n])];
  if (!kinds.some(([k]) => k === only)) only = "all";
  const rows = D.posts.filter(p => only === "all" || (only === "loose" ? !p.events.length : p.platform === only));
  const count = h("span", {}, plural(picked.size, "post") + " chosen");
  const tick = (id, on) => { on ? picked.add(id) : picked.delete(id); fill(count, plural(picked.size, "post") + " chosen"); };
  fill(view, waitingNote(),
    h("div", { class: "row" }, h("label", { class: "row small" }, "Show", h("select", { id: "only", onchange: ev => { only = ev.target.value; savedPosts(); } }, kinds.map(([k, n]) => h("option", { value: k, selected: k === only }, n)))),
      h("span", { class: "grow" }), D.posts.length ? [count, postActions(() => [...picked], () => { picked.clear(); savedPosts(); })] : null),
    rows.length ? rows.map(c => captureRow(c, null, tick)) : h("p", { class: "soft" }, D.posts.length ? "No posts of this kind." : "No posts saved yet. Open Social Sources, or add one by hand below."),
    addByHand(null));
}

// ---------------------------------------------------------------- one event's workspace
function workspace(e) {
  const n = e.captures.length;
  fill(view,
    h("button", { class: "link", onclick: () => choose(null) }, "← All events"),
    h("div", { class: "panel" }, h("div", { class: "event-head" }, countBadge(e),
      h("div", { class: "grow" }, h("h2", {}, e.title), titleNote(e), fromSocial(e),
        h("div", {}, (e.outlets || []).map(o => h("span", { class: "chip", title: o.domain }, outletAt(o)))),
        h("div", { class: "small soft" }, e.first_seen && e.last_seen && e.first_seen !== e.last_seen
          ? `First reported ${short(e.first_seen, true)}, latest ${short(e.last_seen, true)}` : e.first_seen ? `Reported ${short(e.first_seen, true)}` : ""),
        newsLine(e), reports(e)))),
    clavisNote(),
    h("h2", {}, `Saved posts (${n})`),
    n ? e.captures.map(c => captureRow(c, e))
      : h("p", { class: "small soft" }, "None yet. Use step 2 above to open a platform's own search. Sign in with your own account if you wish, select the words you want to keep, and press “Save to Othello”. You choose every post."),
    addByHand(e),
    e.brief ? brief(e.brief, namesFor(e)) : null);
}

// the reports themselves, each with its English, its original, its language and its country
function reports(e) {
  const a = e.articles || [];
  return a.length ? h("details", { class: "small" }, h("summary", {}, `News reports of this event (${a.length})`),
    a.map(x => h("div", { class: "version" }, h("span", { class: "chip", title: x.outlet }, x.outlet_name || x.outlet), headline(x)))) : null;
}

// what Stage 1 found in the news, so posts can be compared with it
function newsLine(e) {
  const claims = e.claims || [], comp = e.comparison, nm = namesFor(e);
  if (e.origin === "social" && !(e.articles || []).length) return h("div", { class: "small" }, `Begun from social media by ${e.started_by || "a person"}, ${short(e.started_at, true)}. No news report of it has been found yet, and a post is not news evidence. `
    + (e.not_sent_on ? "It is in Stage 1 now: research it there, then use Stage 1's step 4 to send it on to Stage 3 as well." : "Research it in Stage 1, then send the events again."));
  if (!claims.length) return h("div", { class: "small" }, "Not researched in Stage 1 yet, so the posts cannot be compared with news claims. Research it in Stage 1, then send the events again.");
  const outlets = new Set(claims.map(c => c.outlet)).size;
  const conflicts = comp ? (comp.conflicts || []) : [], agreed = comp ? (comp.agreed || []) : [];
  return h("details", { class: "small" }, h("summary", {}, `In the news: ${plural(claims.length, "claim")} from ${plural(outlets, "outlet")}`
      + (comp ? `; ${agreed.length} reported the same way, ${plural(conflicts.length, "conflicting account")}` : "")),
    agreed.length ? h("div", {}, h("h3", {}, "Reported the same way"), agreed.map(x => h("div", { class: "agree" }, x.claim))) : null,
    conflicts.length ? h("div", {}, h("h3", {}, "Conflicting accounts"), conflicts.map(x => h("div", { class: "conflict" }, h("strong", {}, x.topic),
      (x.versions || []).map(v => h("div", {}, `${nm(v.outlet)}: ${v.says}`))))) : null,
    !comp ? h("ul", {}, claims.slice(0, 20).map(c => h("li", {}, outletChip(nm, c.outlet), c.text))) : null);
}

// One post. In an event's workspace (e) it shows its reading for that event; in the list of all posts (tick) it can be
// chosen, and shows the events it belongs to.
function captureRow(c, e, tick) {
  const r = c.reading, nm = namesFor(e), on = c.comment_on;
  const eventChip = id => { const x = D.events.find(y => y.id === id), t = x ? x.title : "Event " + id;
    return h("span", { class: "chip" }, x ? h("button", { class: "link small", title: t, onclick: () => choose(id) }, t.length > 48 ? t.slice(0, 47) + "…" : t) : t,
      h("button", { class: "link small", title: "Detach this post from the event", "aria-label": "Detach from " + t, onclick: () => detach(c.id, id) }, " ✕")); };
  return h("div", { class: "version" },
    h("div", { class: "row small" }, tick ? h("input", { type: "checkbox", "aria-label": "Choose this post", checked: picked.has(c.id), onchange: ev => tick(c.id, ev.target.checked) }) : null, h("span", { class: "chip" }, SITE[c.platform] || c.platform), c.handle ? h("strong", {}, c.handle) : authorInput(c), link(c.url, "open the post"),
      h("span", { class: "soft" }, "saved by " + c.by + " · " + short(c.saved_at)), c.posted_at ? h("span", { class: "soft", title: "As the platform's embed address gives it" }, "posted " + c.posted_at) : null, h("span", { class: "grow" }),
      e ? h("button", { title: "The post stays saved, without this event", onclick: () => detach(c.id, e.id) }, "Detach") : null,
      h("button", { title: "Removes the post from Othello and from every event", onclick: async () => { try { await api("/api/captures/remove", { id: c.id }); } catch (err) { say(jobEl, err.message, true); } draw(); } }, "Remove")),
    on ? h("div", { class: "small soft" }, "A comment under ", on.title ? `“${on.title}”` : "a post", on.author ? " by " + on.author : "") : null,
    tick ? h("div", { class: "small" }, c.events.length ? c.events.map(eventChip) : h("span", { class: "soft" }, "No event yet")) : null,
    c.selected ? h("blockquote", {}, c.selected.length > 600 ? c.selected.slice(0, 600) + "…" : c.selected) : h("div", { class: "small soft" }, c.title || ""),
    c.note ? h("div", { class: "small" }, "Your note: " + c.note) : null,
    c.picture ? h("div", { class: "small soft" }, "A screenshot is attached.") : null,
    r ? h("div", { class: "small" }, h("span", { class: "chip" }, r.stance), h("span", { class: "chip" }, r.sentiment), h("span", { class: "chip" }, r.perspective),
      r.firsthand ? h("span", { class: "chip ok" }, "says they saw it") : null,
      (r.links_to_news || []).map(l => h("div", {}, `${l.relation} the news claim: “${l.news}” (${nm(l.outlet)})`)),
      r.new_information ? h("div", {}, "New: " + r.new_information) : null) : e ? h("div", { class: "small soft" }, "Not read yet.") : null);
}
async function detach(id, eventId) {
  try { await api("/api/posts/detach", { id, event_id: eventId }); } catch (err) { say(jobEl, err.message, true); }
  draw();
}

// YouTube videos and Reddit posts do not show their author in the address: the person writes it as the post shows it
function authorInput(c) {
  const box = h("input", { class: "author", placeholder: "Add the author, as the post shows it" });
  return h("span", { class: "row" }, box, h("button", { class: "small", onclick: async () => {
    try { await api("/api/captures/author", { id: c.id, author: box.value }); draw(); } catch (err) { say(jobEl, err.message, true); } } }, "Save"));
}

function addByHand(e) {
  const url = h("input", { class: "grow", placeholder: "Post address (https://…)" });
  const words = h("textarea", { placeholder: "The words you want to keep from it (optional)" });
  const note = h("input", { class: "grow", placeholder: "Your note (optional)" });
  const file = h("input", { type: "file", accept: "image/*" });
  const whose = h("select", { "aria-label": "Whose words these are" }, h("option", { value: "" }, "The post's own words"), h("option", { value: "comment" }, "Someone else's comment"));
  const author = h("input", { placeholder: "Author, as shown (if the link does not say)", "aria-label": "Author" });
  return h("details", {}, h("summary", { class: "small" }, "Add a post by hand (a link, words, or a screenshot)"),
    h("div", { class: "panel" }, url, words, h("div", { class: "row" }, whose, author), h("div", { class: "row" }, note, aiDraft(note, "note", e ? e.id : "", () => ({ event_id: e ? e.id : null, words: words.value })), file,
      h("button", { onclick: async () => {
        const body = { event_id: e ? e.id : null, url: url.value, selected: words.value, note: note.value, comment: whose.value === "comment", handle: author.value || null, drafted_by: note.value.trim() ? aiModel("note", e ? e.id : "") : null };
        if (file.files[0]) body.picture_b64 = await toB64(file.files[0]);
        try { const got = await api("/api/captures", body); aiSaved("note", e ? e.id : ""); say(jobEl, got.duplicate ? "That post was already saved" + (got.attached ? "; it is now attached to this event too." : got.added.length ? "; what was new was added to it." : ".") : "Saved."); draw(); } catch (err) { say(jobEl, err.message, true); }
      } }, "Add"))));
}

function toB64(f) { return new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1]); r.onerror = bad; r.readAsDataURL(f); }); }

function postRefs(nums, posts) {
  return (nums || []).map(n => { const p = posts[n - 1]; return p ? h("span", { class: "chip" }, link(p.url, `[${n}] ${p.author}`)) : null; });
}

// ---------------------------------------------------------------- the brief: the summary open, every other section folded
function brief(b, nm) {
  const P = b.posts, s = b.summary;
  const fold = (title, items, ...kids) => (items || []).length ? h("details", {}, h("summary", {}, `${title} (${items.length})`), ...kids) : null;
  const volume = Object.entries(s.volume).filter(([k]) => k !== "saved_posts").map(([k, v]) => `${SITE[k] || k}: ${v}`);
  return h("div", { class: "panel" }, h("h2", {}, "Social listening brief"),
    h("p", { class: "takeaway" }, s.main_takeaway || "The model gave no main finding."),
    h("div", { class: "small" }, [plural(s.volume.saved_posts, "saved post"), ...volume, s.confidence ? "confidence: " + s.confidence : null].filter(Boolean).join(" · ")),
    s.stances && Object.keys(s.stances).length ? h("div", {}, Object.entries(s.stances).map(([k, v]) => h("span", { class: "chip" }, `${k}: ${v}`))) : null,
    fold("Sentiment by community", s.sentiment_by_community, (s.sentiment_by_community || []).map(x => h("div", { class: "small" }, `${x.community}: ${x.sentiment} `, postRefs(x.posts, P)))),
    fold("Themes", b.themes, h("table", {}, h("tr", {}, h("th", {}, "Theme"), h("th", {}, "What people say"), h("th", {}, "Evidence")),
      (b.themes || []).map(t => h("tr", {}, h("td", {}, t.theme), h("td", {}, t.what_people_say), h("td", {}, postRefs(t.posts, P)))))),
    fold("Different perspectives", b.perspectives, (b.perspectives || []).map(p => h("div", { class: "version" }, h("strong", {}, p.viewpoint), h("div", {}, p.summary), postRefs(p.posts, P)))),
    fold("Where people back the news reports", b.agrees_with_news, (b.agrees_with_news || []).map(x => h("div", { class: "agree small" }, `“${x.news}” (${nm(x.outlet)}) `, postRefs(x.posts, P)))),
    fold("Where people dispute the news reports", b.disputes_news, (b.disputes_news || []).map(x => h("div", { class: "conflict small" }, `News (${nm(x.outlet)}): “${x.news}”. People say: ${x.what_people_say || ""} `, postRefs(x.posts, P)))),
    fold("New leads to check", b.new_leads, (b.new_leads || []).map(x => h("div", { class: "small" }, x.lead, " ", postRefs(x.posts, P)))),
    fold("Notable posts", b.notable_posts, (b.notable_posts || []).map(x => { const p = P[x.post - 1]; return h("div", { class: "small" }, postRefs([x.post], P), " ", x.why || "",
      p && p.excerpt ? h("blockquote", {}, p.excerpt) : null); })),
    fold("What to check next", b.to_check_next, h("ul", {}, (b.to_check_next || []).map(x => h("li", {}, x)))),
    fold("Caveats", b.caveats, h("ul", { class: "small" }, b.caveats.map(x => h("li", {}, x)))),
    h("div", { class: "small soft" }, `Written by ${b.written_by} on ${when(b.made_at)} from ${plural(b.captures_then, "saved post")}.`));
}

async function record() {
  const r = await api("/api/record");
  fill(view, h("p", { class: "soft" }, r.check.ok ? `Stage 2's record is unbroken (${r.check.entries} entries).` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action), h("td", { class: "small soft" }, recordDetails(e))))));
}

poll().finally(() => T.pick(T.start));   // the state first, so the first view knows what is running
