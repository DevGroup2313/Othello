"use strict";
// Social Sources: X, TikTok and YouTube, each in its own page, signed in as the person. This page draws the bar and keeps
// a room; the platform's own page is a browser view that Othello's window lays over the room. Nothing on the platform's
// page reaches Othello until the person presses "Save to Othello".
const Social = (() => {
  let el = null, room, bar, strip, foot, tabsRow, box, target, back, fwd, addr, saveBtn, forgetBtn;
  let all = null, view = null, now = null, timer = 0, sent = "", drawn = "", busy = false, opening = false, looks = 0;
  let event = null;                       // the event this visit began from, or null
  const saved = [];                       // what was saved since Othello opened: {id, event_id}
  try { now = localStorage.getItem("social:" + location.port); } catch (e) { /* private window */ }

  const one = () => all && all.platforms.find(p => p.id === now) || null;
  const nameOf = id => SITE[id] || id;
  const seen = () => el && el.isConnected && room.getBoundingClientRect().width > 0;

  function build() {
    const icon = (label, sign, what) => h("button", { class: "icon", title: label, "aria-label": label, onclick: () => act(what) }, sign);
    tabsRow = h("div", { class: "row platforms-row", role: "tablist", "aria-label": "Platforms" });
    box = h("input", { class: "grow", id: "social-words", placeholder: "Words to search, or a link to open", "aria-label": "Words to search on this platform, or a link to open",
      spellcheck: "false", onkeydown: ev => { if (ev.key === "Enter") search(); } });
    target = h("select", { id: "social-target", "aria-label": "Where saved posts go", onchange: () => { event = Number(target.value) || null; drawFoot(); } });
    back = icon("Back", "←", "back"); fwd = icon("Forward", "→", "forward");
    addr = h("div", { class: "address small", title: "This page's address" });
    saveBtn = h("button", { class: "primary", id: "social-save", title: "Reads this page's address, its title and the words you selected, once", onclick: () => save({}) }, "Save to Othello");
    forgetBtn = h("button", { title: "Forget this platform on this computer", onclick: askForget }, "Sign out and forget");
    bar = h("div", { class: "row social-bar" }, back, fwd, icon("Reload", "⟳", "reload"), addr, saveBtn, forgetBtn);
    strip = h("div", { id: "social-strip", class: "hidden", role: "status" });
    room = h("div", { id: "social-room" });
    foot = h("div", { class: "row small", id: "social-foot" });
    el = h("div", { class: "social" },
      h("div", { class: "row social-top" }, tabsRow, box, h("button", { onclick: search }, "Search"), aiDraft(box, "words", "social", () => ({ event_id: event })), h("label", { class: "row small soft" }, "Save to", target)),
      bar, strip, h("div", { class: "social-body" }, room, side()), foot);
    new ResizeObserver(place).observe(room);
    addEventListener("resize", place); addEventListener("scroll", place, true);
  }

  // the same sidebar as in the Clavis tab. The window it opens is Othello's own, laid over the platform's page, so this
  // page only asks for it.
  function side() {
    const ask = what => () => window.parent.postMessage({ othello: what }, "*");
    return h("aside", { class: "saved-side", "aria-label": "Saved posts" },
      h("button", { id: "saved-button", title: "Opens your saved posts in a small window over this page", onclick: ask("saved-toggle") }, h("span", { "aria-hidden": "true" }, "▤"), "Saved posts"),
      h("button", { title: "Keeps this page's title and address in Saved posts. To use a post in an event, press “Save to Othello”.", onclick: ask("saved-add") }, h("span", { "aria-hidden": "true" }, "+"), "Save this page"),
      h("div", { class: "said", role: "status" }));
  }
  window.addEventListener("message", ev => {        // Othello's answer, and nobody else's
    if (ev.source !== window.parent || !ev.data || ev.data.othello !== "saved-said") return;
    const said = document.querySelector(".saved-side .said");
    if (said) { said.textContent = String(ev.data.text || "").slice(0, 300); said.classList.toggle("bad", !!ev.data.bad); }
  });

  async function draw() {
    if (!el) build();
    if (el.parentElement !== view_()) { fill(view_(), el); sent = ""; }
    drawTarget(); drawFoot();
    looks = 0; await look();
  }
  const view_ = () => document.getElementById("view");

  // who and what: every 5 seconds; the page on screen: about every second, and only while this tab is on screen
  async function look() {
    clearTimeout(timer);
    if (tab !== "social") { place(); return; }
    try {
      if (seen() || !all) {
        if (looks++ % 6 === 0 || !all) { all = await api("/api/social"); view = one(); }
        else if (now) view = { ...one(), ...(await api("/api/social/now?platform=" + now)).views[now] };
        if (now && !one()) now = null;
        // closed while it was out of sight, to save memory: it opens again where it was
        if (view && view.on && view.resting && !view.open && !opening && seen()) open(null);
        show();
      }
    } catch (e) { note("Social Sources is not available", e.message); }
    timer = setTimeout(look, 900);
  }

  function pick(id) {
    now = id; view = one(); drawn = ""; tell();
    try { localStorage.setItem("social:" + location.port, id); } catch (e) { /* private window */ }
    show();
    if (view && view.on && !view.open) open(null);
  }

  function show() {
    if (!all) return;
    fill(tabsRow, all.platforms.map(p => h("button", { role: "tab", "aria-selected": String(p.id === now), class: p.id === now ? "on" : null, disabled: p.on ? null : true,
      title: !p.on ? `An admin has switched ${p.name} off in Settings (2 · Social media).` : p.problem || null, onclick: () => pick(p.id) }, p.name)));
    const up = !!(view && view.open && view.on && !view.error && !view.problem);
    back.disabled = !(up && view.back); fwd.disabled = !(up && view.forward);
    saveBtn.disabled = !up || busy; forgetBtn.disabled = !view || busy;
    addr.textContent = view && view.url ? view.url.replace(/^https?:\/\/(www\.)?/, "") : "";
    const clear = () => { if (drawn) { fill(room); drawn = ""; } };
    if (!all.native) note("The platforms open only in Othello's own window", "Othello is running in a web browser now. You can still add posts by hand under Saved posts.");
    else if (!view) note("Choose X, TikTok or YouTube above", "You sign in, search and read on the platform's own page, with your own account. Othello keeps nothing until you press “Save to Othello”.");
    else if (!view.on) note(view.name + " is switched off", "An admin has switched it off in Settings (2 · Social media). The other platforms are not affected, and posts from it can still be added by hand under Saved posts.");
    else if (view.problem && view.problem.startsWith("This connector is faulty")) note(view.name + " is not available", view.problem + " The other platforms are not affected.");
    else if (view.error) note("This page stopped working", view.error.replace(/^This page stopped working\.\s*/, ""), h("button", { class: "primary", onclick: () => act("reload") }, "Reload"));
    else if (view.open && view.problem) note(view.name + " could not open its page", "Othello itself is not affected. The computer said: " + view.problem, h("button", { onclick: () => open(null) }, "Try again"));
    else if (!view.open) note(opening ? "Opening " + view.name : view.name + " is not open", opening ? "One moment." : "Its page opens here, in Othello's window.",
      opening ? null : h("button", { class: "primary", onclick: () => open(null) }, "Open " + view.name));
    else clear();
    if (all.note) tell(all.note, "clavis"); else if (strip.dataset.about === "clavis") tell();
    place();
  }

  function note(title, text, ...buttons) {
    const k = title + text; if (drawn === k) return; drawn = k;
    fill(room, h("div", { class: "note" }, h("h2", {}, title), h("p", {}, text), h("div", { class: "row" }, buttons)));
    place();
  }

  // a line under the bar. It takes its own place, so the platform's page never covers it.
  function tell(text, about, ...more) {
    if (about === "clavis" && !strip.classList.contains("hidden")) return;
    strip.dataset.about = about || "";
    fill(strip, text, more); strip.className = about === "bad" ? "bad" : ""; strip.classList.toggle("hidden", !text && !more.length);
    place();
  }

  function place() {
    if (!room || window.parent === window) return;
    const r = room.getBoundingClientRect(), top = Math.max(r.top, 0), bottom = Math.min(r.bottom, innerHeight);
    const visible = tab === "social" && !drawn && !!(view && view.open) && r.width > 0 && bottom - top > 60;
    const p = { othello: "social-room", platform: now, x: r.left, y: top, w: r.width, h: Math.max(0, bottom - top), visible };
    const key = visible ? JSON.stringify(p) : "hidden";
    if (key === sent) return;
    sent = key;
    window.parent.postMessage(p, "*");       // the shell takes it only from this stage's own frame
  }

  async function open(words) {
    if (!now) return say(jobEl, "Choose X, TikTok or YouTube first.", true);
    opening = true; const p = now; drawn = "x"; show();
    try {
      const got = await api("/api/social/open", { platform: p, words, event_id: event });
      if (p === now) view = { ...one(), ...got.views[p] };
      sent = ""; tell();
    } catch (e) { tell(e.message, "bad"); }
    opening = false; looks = 0; look();
  }
  function search() { if (box.value.trim()) open(box.value); else box.focus(); }

  async function act(what) {
    if (!now) return;
    try { view = { ...one(), ...(await api("/api/social/do", { platform: now, what })).views[now] }; sent = ""; } catch (e) { tell(e.message, "bad"); }
    show();
  }

  async function save(more) {
    busy = true; show();
    try {
      const got = await api("/api/social/save", { platform: now, event_id: event, ...more });
      if (got.whose) whose(got);
      else {
        saved.push({ id: got.id, event_id: event });
        const by = got.handle || "author not known yet: add the author under Saved posts";
        tell(got.duplicate ? `Already saved (${by})` + (got.attached ? "; it is now attached to this event too." : got.added.length ? "; what was new was added to it." : ".")
          : `Saved: ${nameOf(got.platform)}, ${by}.` + (got.embed && !["answered", "not asked"].includes(got.embed) ? " " + got.embed : ""));
        await fresh(); drawFoot();
      }
    } catch (e) { tell(e.message, "bad"); }
    busy = false; show();
  }

  // words under a post are often a comment by someone else, and must not be credited to the post's author
  function whose(d) {
    const name = h("input", { placeholder: "Who wrote it, as the page shows it", "aria-label": "Who wrote the comment" });
    tell(h("div", {}, h("strong", {}, "Whose words are these? "), "“" + (d.words.length > 160 ? d.words.slice(0, 160) + "…" : d.words) + "”"), "whose",
      h("div", { class: "row" }, h("button", { class: "primary", onclick: () => save({ draft: d.whose, whose: "post" }) }, d.author ? `The post's own (${d.author})` : "The post's own"),
        h("span", { class: "small soft" }, "or a comment by"), name, h("button", { onclick: () => save({ draft: d.whose, whose: "comment", name: name.value }) }, "Save as a comment"),
        h("button", { class: "link small", onclick: () => tell() }, "Do not save")));
  }

  function askForget() {
    const p = now;
    tell(`Forget ${nameOf(p)} on this computer? Its sign-in, history and stored files here are removed. Posts you saved stay. To end the sign-in on other devices, sign out on ${nameOf(p)}'s own page first.`, "ask",
      h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
        busy = true; tell("Forgetting " + nameOf(p) + "…");
        try { const r = await api("/api/social/forget", { platform: p }); tell(nameOf(p) + " is forgotten on this computer." + (r.rest_at_next_start ? " The computer still holds a few of its files open; they are removed when Othello next starts." : "")); }
        catch (e) { tell(e.message, "bad"); }
        busy = false; view = null; now = null; looks = 0; look();
      } }, "Sign out and forget"), h("button", { onclick: () => tell() }, "Cancel")));
  }

  function drawTarget() {
    const evs = D ? D.events : [];
    if (event && !evs.some(e => e.id === event)) event = null;
    fill(target, h("option", { value: "" }, "no event yet"), evs.map(e => h("option", { value: e.id }, e.title.slice(0, 60))));
    target.value = event || "";
  }

  function drawFoot() {
    const ids = [...new Set(saved.map(s => s.id))].filter(id => D && D.posts.some(p => p.id === id));
    const loose = ids.filter(id => !D.posts.find(p => p.id === id).events.length);
    fill(foot, h("span", {}, `Saved now: ${plural(ids.length, "post")}` + (ids.length && ids.length !== loose.length ? `, ${ids.length - loose.length} with an event` : "")),
      ids.length ? postActions(() => loose.length ? loose : ids, () => { drawTarget(); drawFoot(); }) : h("span", { class: "soft" }, "Select the words you want to keep on the page, then press “Save to Othello”."),
      h("span", { class: "grow" }), h("button", { class: "link", onclick: () => T.pick("posts") }, `All saved posts (${D ? D.posts.length : 0})`));
  }

  return { draw, place,
    // step 2 of "From an event": the same view, with the event's words and the event attached
    from(e, platform, words) { event = e.id; now = platform; view = null; if (!el) build(); aiSaved("words", "social"); box.value = words; T.pick("social"); drawTarget(); open(words); },
    left() { place(); } };
})();

// Attach to an event, or start a new one: for posts just saved and for posts chosen in the list. The form opens in place.
function postActions(ids, done) {
  const hold = h("span", { class: "row" });
  const close = () => fill(hold, h("button", { onclick: attach }, "Attach to an event"), h("button", { onclick: start }, "Start a new event"));
  const go = async (path, body, said) => {
    if (!ids().length) return say(jobEl, "Choose at least one post first.", true);
    try { const r = await api(path, { ids: ids(), ...body }); say(jobEl, said(r)); await fresh(); close(); done(); }
    catch (e) { say(jobEl, e.message, true); }
  };
  function attach() {
    if (!D.events.length) return say(jobEl, "There are no events yet. Start a new one, or send events from Stage 1.", true);
    const sel = h("select", { "aria-label": "Event" }, D.events.map(e => h("option", { value: e.id }, e.title.slice(0, 70))));
    fill(hold, sel, h("button", { class: "primary", onclick: () => go("/api/posts/attach", { event_id: Number(sel.value) }, r => r.attached ? `${plural(r.attached, "post")} attached to event ${r.event_id}.` : "Already attached to that event.") }, "Attach"),
      h("button", { onclick: close }, "Cancel"));
  }
  function start() {
    const title = h("input", { class: "grow", placeholder: "What happened, in a few words", "aria-label": "The new event's title" });
    const send = () => go("/api/posts/start-event", { title: title.value, drafted_by: aiModel("title", "") }, r => r.event_id ? `“${r.title}” is now event ${r.event_id}. It is in Stage 1 too, marked “began from social media”, where the news can be searched for it.`
      : `“${r.title}” was sent to Stage 1 and waits for its number. It appears by itself.`);
    title.addEventListener("keydown", ev => { if (ev.key === "Enter") send(); });
    aiSaved("title", "");
    fill(hold, title, aiDraft(title, "title", "", () => ({ ids: ids() })), h("button", { class: "primary", onclick: send }, "Start the event"), h("button", { onclick: close }, "Cancel"));
    title.focus();
  }
  close();
  return hold;
}
