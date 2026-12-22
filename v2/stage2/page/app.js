"use strict";
const view = document.getElementById("view"), jobEl = document.getElementById("job");
let tab = null, lastJob = null;
const T = tabs(document.getElementById("tabs"), [["events", "Events"], ["record", "Record"]], id => { tab = id; draw(); });

async function draw() {
  try { await ({ events, record }[tab])(); } catch (e) { fill(view, h("div", { class: "status bad" }, e.message)); }
}

async function poll() {
  const s = await api("/api/state");
  const j = s.jobs.current;
  if (j) { say(jobEl, `${j.name}: ${j.message}`); setTimeout(poll, 1000); }
  else if (s.jobs.last && JSON.stringify(s.jobs.last) !== JSON.stringify(lastJob)) {
    lastJob = s.jobs.last;
    say(jobEl, s.jobs.last.status === "done" ? `${s.jobs.last.name}: finished.` + ((s.jobs.last.result || {}).errors || []).map(e => " " + e).join("") : `${s.jobs.last.name} failed: ${s.jobs.last.error}`, s.jobs.last.status !== "done");
    draw();
  }
  return s;
}

async function run(path, body) { try { await api(path, body); poll(); } catch (e) { say(jobEl, e.message, true); } }

async function events() {
  const s = await poll();
  const data = await api("/api/events");
  const head = h("div", { class: "panel" },
    h("div", {}, h("strong", {}, "Clavis: "), s.clavis.ok ? h("span", { class: s.clavis.browse ? "chip ok" : "chip" }, s.clavis.browse ? "built in, research window ready"
      : "built in; the research window opens only in Othello's own window (not when Othello runs in a web browser)")
      : h("span", { class: "chip bad" }, s.clavis.error)),
    h("div", { class: "small soft" }, s.inbox.missing ? "No events from Stage 1 yet. In Stage 1, press “Send events to Stage 2”." : `${s.inbox.events} events from Stage 1, sent ${when(s.inbox.made_at)}.`),
    h("div", { class: "row" }, h("button", { onclick: async () => { const r = await api("/api/handover", {}); say(jobEl, `Hand-over written for ${r.events} events.`); } }, "Write Stage 2's hand-over")));
  const unfiled = data.unfiled.length ? h("div", { class: "panel" }, h("h3", {}, "Saved posts not linked to an event"),
    data.unfiled.map(c => captureRow(c, data.events))) : null;
  fill(view, head, unfiled, data.events.map(e => eventCard(e, data.events)));
}

function eventCard(e, all) {
  const words = h("input", { class: "grow", value: e.search_words });
  const disputes = new Set();
  return h("div", { class: "panel" },
    h("h2", {}, e.title),
    h("div", { class: "small soft" }, `${e.claims.length} claims from ${new Set(e.claims.map(c => c.outlet)).size} outlets in Stage 1` +
      (e.comparison && (e.comparison.conflicts || []).length ? ` · ${e.comparison.conflicts.length} conflicting accounts` : "")),
    h("div", { class: "row" }, h("span", { class: "small" }, "Search words:"), words,
      h("button", { class: "primary", onclick: () => browse(e.id, "x", words.value) }, "Search on X in Clavis"),
      h("button", { class: "primary", onclick: () => browse(e.id, "tiktok", words.value) }, "Search on TikTok in Clavis")),
    h("div", { class: "small soft" }, "Sign in with your own account in the window if you wish. Select the words you want to keep (a caption, a comment, a transcript line), then press Save in the panel. You choose every post."),
    h("h3", {}, `Saved posts (${e.captures.length})`),
    e.captures.map(c => captureRow(c, all)),
    addByHand(e),
    h("div", { class: "row" },
      h("button", { disabled: !e.captures.length || null, onclick: () => run("/api/read", { event_id: e.id }) }, "Read the saved posts"),
      h("button", { class: "primary", disabled: !e.captures.length || null, onclick: () => run("/api/brief", { event_id: e.id }) }, "Write the social listening brief")),
    e.brief ? brief(e.brief) : null);
}

async function browse(eventId, site, words) {
  try { await api("/api/browse", { event_id: eventId, site, words }); say(jobEl, "Clavis opened its research window. Saved posts appear here."); poll(); }
  catch (e) { say(jobEl, e.message, true); }
}

function captureRow(c, all) {
  const r = c.reading;
  const mover = c.event_id === null ? h("select", { onchange: async ev => { await api("/api/captures/move", { id: c.id, event_id: Number(ev.target.value) }); draw(); } },
    h("option", {}, "Link to an event…"), all.map(e => h("option", { value: e.id }, e.title.slice(0, 70)))) : null;
  return h("div", { class: "version" },
    h("div", { class: "row small" }, h("span", { class: "chip" }, c.platform), h("strong", {}, c.handle || "author unknown"), link(c.url, "open the post"),
      h("span", { class: "soft" }, "saved by " + c.by + " · " + when(c.saved_at)), h("span", { class: "grow" }), mover,
      h("button", { onclick: async () => { await api("/api/captures/remove", { id: c.id }); draw(); } }, "Remove")),
    c.selected ? h("blockquote", {}, c.selected.length > 600 ? c.selected.slice(0, 600) + "…" : c.selected) : h("div", { class: "small soft" }, c.title || ""),
    c.note ? h("div", { class: "small" }, "Your note: " + c.note) : null,
    c.picture ? h("div", { class: "small soft" }, "A screenshot is attached.") : null,
    r ? h("div", { class: "small" }, h("span", { class: "chip" }, r.stance), h("span", { class: "chip" }, r.sentiment), h("span", { class: "chip" }, r.perspective),
      r.firsthand ? h("span", { class: "chip ok" }, "says they saw it") : null,
      (r.links_to_news || []).map(l => h("div", {}, `${l.relation} the news claim: “${l.news}” (${l.outlet})`)),
      r.new_information ? h("div", {}, "New: " + r.new_information) : null) : null);
}

function addByHand(e) {
  const url = h("input", { class: "grow", placeholder: "Post address (https://…)" });
  const words = h("textarea", { placeholder: "The words you want to keep from it (optional)" });
  const note = h("input", { class: "grow", placeholder: "Your note (optional)" });
  const file = h("input", { type: "file", accept: "image/*" });
  return h("details", {}, h("summary", { class: "small" }, "Add a post by hand (a link, words, or a screenshot)"),
    h("div", { class: "panel" }, url, words, h("div", { class: "row" }, note, file,
      h("button", { onclick: async () => {
        const body = { event_id: e.id, url: url.value, selected: words.value, note: note.value };
        if (file.files[0]) body.picture_b64 = await toB64(file.files[0]);
        try { await api("/api/captures", body); draw(); } catch (err) { say(jobEl, err.message, true); }
      } }, "Add"))));
}

function toB64(f) { return new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1]); r.onerror = bad; r.readAsDataURL(f); }); }

function postRefs(nums, posts) {
  return (nums || []).map(n => { const p = posts[n - 1]; return p ? h("span", { class: "chip" }, link(p.url, `[${n}] ${p.author}`)) : null; });
}

function brief(b) {
  const P = b.posts;
  return h("div", { class: "panel" }, h("h2", {}, "Social listening brief"),
    h("h3", {}, "Summary"), h("p", {}, b.summary.main_takeaway || ""),
    h("div", { class: "small" }, `Saved posts: ${b.summary.volume.saved_posts} · ` + Object.entries(b.summary.volume).filter(([k]) => k !== "saved_posts").map(([k, v]) => `${k}: ${v}`).join(", ")
      + (b.summary.confidence ? " · Confidence: " + b.summary.confidence : "")),
    (b.summary.sentiment_by_community || []).map(x => h("div", { class: "small" }, `${x.community}: ${x.sentiment} `, postRefs(x.posts, P))),
    h("h3", {}, "Themes"), h("table", {}, h("tr", {}, h("th", {}, "Theme"), h("th", {}, "What people say"), h("th", {}, "Evidence")),
      (b.themes || []).map(t => h("tr", {}, h("td", {}, t.theme), h("td", {}, t.what_people_say), h("td", {}, postRefs(t.posts, P))))),
    (b.perspectives || []).length ? h("h3", {}, "Different perspectives") : null, (b.perspectives || []).map(p => h("div", { class: "version" }, h("strong", {}, p.viewpoint), h("div", {}, p.summary), postRefs(p.posts, P))),
    (b.agrees_with_news || []).length ? h("h3", {}, "Where people back the news reports") : null,
    (b.agrees_with_news || []).map(x => h("div", { class: "agree small" }, `“${x.news}” (${x.outlet}) `, postRefs(x.posts, P))),
    (b.disputes_news || []).length ? h("h3", {}, "Where people dispute the news reports") : null,
    (b.disputes_news || []).map(x => h("div", { class: "conflict small" }, `News (${x.outlet}): “${x.news}”. People say: ${x.what_people_say || ""} `, postRefs(x.posts, P))),
    (b.new_leads || []).length ? h("h3", {}, "New leads to check") : null,
    (b.new_leads || []).map(x => h("div", { class: "small" }, x.lead, " ", postRefs(x.posts, P))),
    h("h3", {}, "Notable posts"), (b.notable_posts || []).map(x => { const p = P[x.post - 1]; return h("div", { class: "small" }, postRefs([x.post], P), " ", x.why || "",
      p && p.excerpt ? h("blockquote", {}, p.excerpt) : null); }),
    (b.to_check_next || []).length ? h("h3", {}, "What to check next") : null, h("ul", {}, (b.to_check_next || []).map(x => h("li", {}, x))),
    h("h3", {}, "Caveats"), h("ul", { class: "small" }, b.caveats.map(x => h("li", {}, x))),
    h("div", { class: "small soft" }, `Written by ${b.written_by} on ${when(b.made_at)} from ${b.captures_then} saved posts.`));
}

async function record() {
  const r = await api("/api/record");
  fill(view, h("p", { class: "soft" }, r.check.ok ? `Stage 2's record is unbroken (${r.check.entries} entries).` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action), h("td", { class: "small soft" }, JSON.stringify(e.details))))));
}

T.pick(T.start);
