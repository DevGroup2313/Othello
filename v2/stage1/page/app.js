"use strict";
const view = document.getElementById("view"), jobEl = document.getElementById("job");
let tab = null, lastJob = null;
const T = tabs(document.getElementById("tabs"), [["sources", "Sources"], ["events", "Events"], ["outlets", "Outlet profiles"],
  ["headlines", "Headlines"], ["record", "Record"]], id => { tab = id; draw(); });

async function draw() {
  try { await ({ sources, events, outlets, headlines, record }[tab])(); }
  catch (e) { fill(view, h("div", { class: "status bad" }, e.message)); }
}

async function run(path, body) {
  try { await api(path, body); poll(); } catch (e) { say(jobEl, e.message, true); }
}

async function poll() {
  const s = await api("/api/state");
  const j = s.jobs.current;
  if (j) {
    const pct = j.total ? Math.round(100 * j.done / j.total) : 0;
    fill(jobEl, h("div", {}, `${j.name}: ${j.message}`), h("div", { class: "bar" }, Object.assign(h("div"), { style: "" })));
    jobEl.querySelector(".bar > div").style.width = pct + "%";
    jobEl.className = "status";
    setTimeout(poll, 1000);
  } else if (s.jobs.last && s.jobs.last !== lastJob && JSON.stringify(s.jobs.last) !== JSON.stringify(lastJob)) {
    lastJob = s.jobs.last;
    const r = s.jobs.last;
    say(jobEl, r.status === "done" ? `${r.name}: finished. ${summary(r.result)}` : `${r.name} failed: ${r.error}`, r.status !== "done");
    draw();
  }
  return s;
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

// ---------------------------------------------------------------- sources
async function sources() {
  const s = await poll();
  const name = h("input", { placeholder: "Name (e.g. BBC World)" }), url = h("input", { class: "grow", placeholder: "Feed address, https://…" });
  const gq = h("input", { class: "grow", placeholder: "Words to search in GDELT (through Clavis)" });
  fill(view,
    h("div", { class: "panel" }, h("strong", {}, "Clavis: "), s.clavis.ok ? h("span", { class: "chip ok" }, "built in, research service ready")
      : h("span", { class: "chip bad" }, s.clavis.error || "not reachable"),
      h("div", { class: "small soft" }, "Othello reads pages and searches only through Clavis, which Othello starts itself. Clavis honours each site's robots.txt, waits between requests to a site, and finds other outlets' reports of an event through GDELT, Wikipedia's Current events pages and the outlets' own news sitemaps."),
      gdeltLine(s.clavis.gdelt_files)),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: () => run("/api/collect", {}) }, "Collect headlines"),
      h("button", { onclick: () => run("/api/overlaps", {}) }, "Find events several outlets report"),
      h("button", { onclick: async () => { const r = await api("/api/handover", {}); say(jobEl, `Sent ${r.events} events to Stage 2.`); } }, "Send events to Stage 2")),
    h("h2", {}, "Sources"),
    h("table", {}, h("tr", {}, h("th", {}, "Name"), h("th", {}, "Kind"), h("th", {}, "Address or search"), h("th", {}, "Last run"), h("th")),
      s.sources.map(x => h("tr", {}, h("td", {}, x.name), h("td", {}, x.kind === "rss" ? "Feed" : "GDELT"),
        h("td", { class: "small" }, x.url ? link(x.url) : x.query), h("td", { class: "small" + (String(x.last_status || "").startsWith("error") ? " status bad" : "") }, x.last_status || "never"),
        h("td", {}, h("button", { onclick: async () => { await api("/api/sources/remove", { id: x.id }); draw(); } }, "Remove"))))),
    h("div", { class: "panel" }, h("h3", {}, "Add a news feed"), h("div", { class: "row" }, name, url,
      h("button", { onclick: async () => { try { await api("/api/sources", { kind: "rss", name: name.value, url: url.value }); draw(); } catch (e) { say(jobEl, e.message, true); } } }, "Add")),
      h("div", { class: "small soft" }, "Adding a feed lets Stage 1 contact that one site. Nothing else is opened to it.")),
    h("div", { class: "panel" }, h("h3", {}, "Add a GDELT search"), h("div", { class: "row" }, gq,
      h("button", { onclick: async () => { try { await api("/api/sources", { kind: "gdelt", query: gq.value }); draw(); } catch (e) { say(jobEl, e.message, true); } } }, "Add"))),
    h("div", { class: "small soft" }, "Stage 1 may contact: " + s.allowed.join(", ")));
}

// ---------------------------------------------------------------- events
async function events() {
  const { events } = await api("/api/events");
  if (!events.length) return fill(view, h("p", { class: "soft" }, "No events yet. Collect headlines, then press “Find events several outlets report”."));
  fill(view, events.map(eventCard));
}

function eventCard(e) {
  const outlets = [...new Set(e.articles.map(a => a.outlet))];
  const comp = e.comparison;
  const byOutlet = {};
  for (const c of e.claims) (byOutlet[c.outlet] = byOutlet[c.outlet] || []).push(c);
  return h("div", { class: "panel" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, e.title),
      h("button", { class: "primary", onclick: () => run("/api/research", { event_id: e.id }) }, e.researched_at ? "Research again" : "Research through Clavis"),
      e.claims.length ? h("button", { onclick: () => run("/api/compare", { event_id: e.id }) }, "Compare again") : null),
    h("div", { class: "small soft" }, `${outlets.length} outlets · ${e.articles.length} articles · ${e.researched_at ? "researched " + when(e.researched_at) : "not researched yet"}`),
    comp ? comparison(comp, e) : null,
    h("details", {}, h("summary", {}, "Articles and how each was read"),
      h("table", {}, e.articles.map(a => h("tr", {},
        h("td", {}, h("span", { class: "chip" }, a.outlet), a.role === "research" ? h("span", { class: "chip" }, "found by search") : null),
        h("td", {}, link(a.url, a.headline), a.summary ? h("div", { class: "small soft" }, a.summary) : null,
          a.wire_credit ? h("div", { class: "small" }, "Credits a news agency: " + a.wire_credit) : null),
        h("td", { class: "small" }, when(a.published_at), h("div", { class: "soft" }, a.time_is || "")),
        h("td", { class: "small" }, readChip(a.read_status), a.read_note ? h("div", { class: "soft" }, a.read_note) : null),
        h("td", {}, h("button", { class: "small", title: "This article is about something else",
          onclick: async () => { await api("/api/events/remove-article", { event_id: e.id, article_id: a.id }); draw(); } }, "Remove from this event")))))),
    foundList(e),
    h("details", {}, h("summary", {}, `Claims by outlet (${e.claims.length})`),
      Object.entries(byOutlet).map(([o, cs]) => h("div", {}, h("h3", {}, o),
        h("ul", {}, cs.map(c => h("li", {}, c.text, c.number ? h("span", { class: "chip" }, c.number) : null,
          c.who ? h("span", { class: "small soft" }, " · credited to " + c.who) : null,
          c.grounded === 0 ? h("span", { class: "chip warn", title: "A figure or quote in this claim was not found in the article" }, "check") : null,
          c.method === "person" ? h("span", { class: "chip" }, "added by you") : null,
          c.quote ? h("blockquote", {}, "“" + c.quote + "”") : null,
          h("button", { class: "small", onclick: async () => { await api("/api/claims/remove", { id: c.id }); draw(); } }, "Remove")))))),
      addClaim(e)));
}

function readChip(s) {
  if (!s) return h("span", { class: "chip" }, "not read");
  return h("span", { class: "chip " + (s === "done" ? "ok" : s === "refused" ? "warn" : "bad") },
    s === "done" ? "read" : s === "refused" ? "not read (site asks robots not to)" : "could not read");
}

function comparison(c, e) {
  const flagsByTopic = {};
  for (const f of e.flags) (flagsByTopic[f.topic] = flagsByTopic[f.topic] || []).push(f);
  return h("div", {},
    c.note ? h("p", { class: "soft" }, c.note) : null,
    (c.conflicts || []).length ? h("h3", {}, "Conflicting accounts") : null,
    (c.conflicts || []).map(x => h("div", { class: "conflict" }, h("strong", {}, x.topic),
      h("div", { class: "versions" }, (x.versions || []).map(v => h("div", { class: "version" + ((x.outliers || []).includes(v.outlet) ? " outlier" : "") },
        h("div", { class: "small soft" }, v.outlet + ((x.outliers || []).includes(v.outlet) ? " · differs from most outlets" : "")), v.says))),
      (flagsByTopic[x.topic] || []).map(f => h("div", { class: "row small" }, `Flag on ${f.outlet}: ${f.status}`,
        f.status === "open" ? h("button", { onclick: async () => { await api("/api/flags/decide", { id: f.id }); draw(); } }, "Keep the flag") : null,
        f.status === "open" ? h("button", { onclick: async () => { await api("/api/flags/decide", { id: f.id, dismiss: true }); draw(); } }, "Not a real difference") : null)))),
    (c.agreed || []).length ? h("h3", {}, "Reported the same way by several outlets") : null,
    (c.agreed || []).map(x => h("div", { class: "agree" }, x.claim, " ", (x.outlets || []).map(o => h("span", { class: "chip" }, o)))),
    (c.only_one || []).length ? h("details", {}, h("summary", {}, `Reported by one outlet only (${c.only_one.length})`),
      h("ul", {}, c.only_one.map(x => h("li", {}, h("span", { class: "chip" }, x.outlet), " ", x.claim)))) : null,
    h("div", { class: "small soft" }, "Compared by " + (e.compared_by || "?") + ". Nothing is hidden: every outlet's version is shown, and differences are flagged, not removed."));
}

function addClaim(e) {
  const art = h("select", {}, e.articles.map(a => h("option", { value: a.id }, a.outlet + ": " + a.headline.slice(0, 60))));
  const text = h("input", { class: "grow", placeholder: "The claim, in your words" }), num = h("input", { placeholder: "Figure (optional)" });
  return h("div", { class: "row" }, art, text, num, h("button", { onclick: async () => {
    if (!text.value.trim()) return;
    await api("/api/claims", { event_id: e.id, article_id: Number(art.value), text: text.value, number: num.value || null }); draw(); } }, "Add a claim"));
}

// ---------------------------------------------------------------- outlet profiles
async function outlets() {
  const { outlets } = await api("/api/outlets");
  fill(view, h("p", { class: "soft small" }, "A profile builds up as events are researched. “Differs from most” counts the points where this outlet's account disagreed with most other outlets and you kept the flag. Flags a model raised that you have not looked at yet are shown as “to review” and do not count. Each is listed with the other versions so you can judge. A difference is not proof of error."),
    h("table", {}, h("tr", {}, ["Outlet", "Articles", "Events", "First to report", "Agrees", "Differs from most (kept)", "Read through Clavis", "Credits agencies"].map(t => h("th", {}, t))),
      outlets.map(o => [h("tr", {}, h("td", {}, h("strong", {}, o.name || o.domain), h("div", { class: "small soft" }, o.domain), o.owner_group ? h("div", { class: "small" }, "Owner: " + o.owner_group) : null),
        h("td", {}, o.articles), h("td", {}, o.events), h("td", {}, o.first_to_report), h("td", {}, o.agreed_points),
        h("td", {}, o.outlier_points ? h("span", { class: "chip warn" }, o.outlier_points) : "0",
          o.flags_to_review ? h("div", { class: "small" }, `${o.flags_to_review} flag(s) to review`) : null,
          o.agreement_rate !== null ? h("div", { class: "small soft" }, `agreement ${Math.round(o.agreement_rate * 100)}%${o.flags_to_review ? " before review" : ""}`) : null),
        h("td", { class: "small" }, Object.entries(o.reads).map(([k, v]) => h("div", {}, `${k}: ${v}`))),
        h("td", { class: "small" }, (o.wire_credits || []).join(", "))),
      o.flags.length ? h("tr", {}, h("td", { colspan: 8 }, h("details", {}, h("summary", { class: "small" }, `Differences recorded for ${o.domain}`),
        o.flags.map(f => h("div", { class: "conflict small" }, h("strong", {}, f.event + " · " + f.topic), h("div", {}, o.domain + " said: " + f.outlet_says),
          h("div", { class: "soft" }, "Others: " + f.others_say), h("div", {}, "Status: " + f.status)))))) : null,
      h("tr", {}, h("td", { colspan: 8 }, outletEdit(o)))])));
}

function outletEdit(o) {
  const owner = h("input", { value: o.owner_group || "", placeholder: "Owner or group (optional)" });
  const notes = h("input", { class: "grow", value: o.notes || "", placeholder: "Your notes on this outlet" });
  return h("div", { class: "row small" }, owner, notes, h("button", { onclick: async () => { await api("/api/outlets/update", { id: o.id, owner_group: owner.value, notes: notes.value }); say(jobEl, "Saved."); } }, "Save"));
}

// ---------------------------------------------------------------- headlines
async function headlines() {
  const { articles } = await api("/api/articles");
  const url = h("input", { class: "grow", placeholder: "Article address" }), head = h("input", { class: "grow", placeholder: "Headline" });
  fill(view, h("div", { class: "panel row" }, url, head, h("button", { onclick: async () => { await api("/api/articles", { rows: [{ url: url.value, headline: head.value }] }); draw(); } }, "Add by hand")),
    h("table", {}, h("tr", {}, h("th", {}, "Outlet"), h("th", {}, "Headline"), h("th", {}, "Time"), h("th", {}, "Event")),
      articles.map(a => h("tr", {}, h("td", {}, a.outlet), h("td", {}, link(a.url, a.headline)), h("td", { class: "small" }, when(a.published_at)), h("td", {}, a.events || "")))));
}

async function record() {
  const r = await api("/api/record");
  fill(view, h("p", { class: "soft" }, r.check.ok ? `Stage 1's record is unbroken (${r.check.entries} entries).` : `The record was changed at line ${r.check.first_bad_line}.`),
    h("table", {}, r.entries.map(e => h("tr", {}, h("td", { class: "small" }, when(e.at)), h("td", {}, e.who), h("td", {}, e.action), h("td", { class: "small soft" }, JSON.stringify(e.details))))));
}

T.pick(T.start);
poll();

// GDELT's 15-minute files, kept by Clavis: what they cover, and the credit GDELT's terms ask for
function gdeltLine(g) {
  if (!g) return h("div", { class: "small soft" }, "GDELT's 15-minute files: off.");
  const when = t => (t || "").slice(0, 16).replace("T", " ");
  const what = g.articles ? `${g.articles.toLocaleString()} articles kept, ${when(g.from)} to ${when(g.to)} UTC` : "being downloaded, none kept yet";
  return h("div", { class: "small soft" }, `GDELT's 15-minute files: ${what}${g.last_problem ? " (last problem: " + g.last_problem + ")" : ""}. Data: `,
    link("https://www.gdeltproject.org/", "The GDELT Project"), ".");
}

// every report Clavis's news search found for an event: the first few are read automatically, the person may read more
function foundList(e) {
  const f = e.found || [];
  if (!f.length) return null;
  const outlets = new Set(f.map(r => r.site)).size;
  const langs = new Set(f.map(r => r.language || "English")).size;
  const gdelt = f.some(r => r.credit);
  return h("details", {}, h("summary", {}, `Other reports found (${f.length} from ${outlets} outlets, ${langs} language${langs === 1 ? "" : "s"})`),
    h("p", { class: "small soft" }, "Found by Clavis's news search inside the event's dates. The first few from new outlets are read automatically; press “Read and add” to read another. A headline in another language was matched on the names GDELT found in the article, so check that it is about this event."),
    h("table", {}, f.map(r => h("tr", {},
      h("td", {}, h("span", { class: "chip" }, r.site), r.language && r.language !== "English" ? h("span", { class: "chip" }, r.language) : null),
      h("td", {}, link(r.url, r.title || r.url),
        r.copies ? h("div", { class: "small soft" }, `The same headline at ${r.copies} other outlet${r.copies === 1 ? "" : "s"} (often one agency's story)`) : null,
        r.matched_on ? h("div", { class: "small soft" }, "Matched on " + r.matched_on) : null),
      h("td", { class: "small" }, when(r.date), h("div", { class: "soft" }, r.date_is || ""), h("div", { class: "soft" }, r.source || "")),
      h("td", { class: "fit" }, r.article_id ? readChip(r.read_status)
        : h("button", { class: "small", onclick: () => run("/api/found/read", { id: r.id }) }, "Read and add"))))),
    gdelt ? h("p", { class: "small soft" }, "Some reports found through ", link("https://www.gdeltproject.org/", "The GDELT Project"), ".") : null);
}
