"use strict";
// The Clavis tab. Clavis Othello is a program of its own; what this tab shows is a browser view that Othello's window
// lays over the room kept for it here (v2/webtab.py). This page draws the bar above it, tells the host where the room
// is, and, when Clavis is away or a page fails, takes the view off and says so in the room instead.
const ClavisTab = (() => {
  const room = () => document.getElementById("clavis-room"), bar = () => document.getElementById("clavis-bar");
  let on = false, last = null, sent = "", asked = null, waiting = null, drawn = "", busy = false, failed = false, box, back, fwd, told, restarts = null, reader = null, timer = 0;

  function start() {
    const icon = (label, sign, fn) => h("button", { class: "icon", title: label, "aria-label": label, onclick: fn }, sign);
    back = icon("Back", "←", () => act("back")); fwd = icon("Forward", "→", () => act("forward"));
    box = h("input", { "aria-label": "An address, or words to search with Clavis", placeholder: "Type an address, or words to search with Clavis",
      spellcheck: "false", autocomplete: "off", onfocus: () => box.select(), onkeydown: ev => { if (ev.key === "Enter") { box.blur(); go(box.value); } } });
    const copy = h("button", { title: "Copy this page's address", onclick: async () => {
      try { await navigator.clipboard.writeText(address()); copy.textContent = "Copied"; } catch (e) { copy.textContent = "Not copied"; }
      setTimeout(() => { copy.textContent = "Copy link"; }, 1500); } }, "Copy link");
    told = document.getElementById("clavis-told");
    fill(bar(), back, fwd, icon("Reload", "⟳", () => act("reload")), box, copy,
      h("button", { title: "Clavis's own first page: search, library and rooms", onclick: () => go("") }, "Clavis home"));
    new ResizeObserver(place).observe(room());
    for (const ev of ["resize", "scroll"]) window.addEventListener(ev, place, true);
    // only Othello's own frames may ask for a link to be opened, and only a web address
    window.addEventListener("message", ev => {
      const d = ev.data || {}, ours = [...document.querySelectorAll("#frames iframe, #clavis-room iframe")].some(f => f.contentWindow === ev.source);
      if (ours && d.othello === "open-link" && /^https?:\/\//i.test(d.url || "")) open(d.url);
    });
    look();
  }

  const address = () => (reader && reader.url) || (last && last.view.url) || "";
  // the page's own address stands in the box, except on Clavis's own page, whose address on this computer says nothing
  const shownAddress = () => { const u = address(); return last && last.home && u.startsWith(last.home) ? "" : u; };

  async function look() {
    clearTimeout(timer);
    try {
      last = await api("/api/clavis/tab");
      if (asked === null) asked = last.asked;
      if (restarts !== null && last.restarts > restarts) { told.textContent = "Clavis stopped working and was started again. Othello was not affected."; told.classList.remove("hidden"); setTimeout(() => told.classList.add("hidden"), 20000); }
      restarts = last.restarts;
      if (last.asked !== asked) { asked = last.asked; show("clavis"); }   // a link came from Othello's window itself
      draw();
    } catch (e) { /* the host is closing, or signed out */ }
    timer = setTimeout(look, on || Saved.isOpen() ? 700 : 2500);     // a link in the Saved posts window opens here
  }

  const ready = () => last && last.state === "running";
  const viewUp = () => ready() && last.native && !last.view.error && !busy && !failed;

  function note(title, text, ...buttons) {
    const k = title + text; if (drawn === k) return; drawn = k;
    fill(room(), h("div", { class: "note", role: "status" }, h("h2", {}, title), h("p", {}, text), h("div", { class: "row" }, buttons)));
  }

  function draw() {
    const dot = document.getElementById("clavis-dot");
    dot.className = "dot" + (ready() ? " on" : last.state === "starting" || last.state === "frozen" ? " wait" : "");
    if (!on) return;
    back.disabled = !(viewUp() && last.view.back); fwd.disabled = !(viewUp() && last.view.forward);
    if (document.activeElement !== box) box.value = shownAddress();
    if (failed) { place(); return; }
    if (!ready()) {
      reader = null;
      note(last.state === "starting" ? "Clavis is starting" : "Clavis is not available", [last.message, last.note].filter(Boolean).join(" ")
        + (waiting ? " Your link will open when it is ready." : ""),
        last.state === "stopped" ? h("button", { class: "primary", onclick: again }, "Start Clavis again") : null);
    } else if (waiting) { const u = waiting; waiting = null; open(u); }
    else if (last.native && last.view.error) note("This page did not open", last.view.error, h("button", { class: "primary", onclick: () => act("reload") }, "Reload"),
      h("button", { onclick: () => go("") }, "Clavis home"));
    else if (last.native) { if (drawn) { fill(room()); drawn = ""; } if (!last.view.url && !busy) ask("/api/clavis/go", { text: "", first: true }, null); }
    else if (last.problem) note("The Clavis tab could not open its browser view", "Othello itself is not affected. The computer said: " + last.problem);
    else if (!reader && drawn !== "frame") { drawn = "frame"; fill(room(), h("iframe", { src: last.home, title: "Clavis" })); }
    place();
  }

  function place() {
    if (!last) return;
    const r = room().getBoundingClientRect(), visible = on && viewUp() && r.width > 0;
    const p = { x: r.left, y: r.top, w: r.width, h: r.height, ratio: window.devicePixelRatio || 1, visible };
    const key = visible ? JSON.stringify(p) : "hidden";
    if (key === sent) return;
    sent = key;
    return api("/api/clavis/place", p).catch(() => { sent = ""; });
  }

  // Every link pressed in Othello ends here: the tab comes forward and the page loads in it. Nothing else opens it.
  async function open(url) {
    if (current !== "clavis") show("clavis");
    if (last && last.state !== "running" && last.state !== "missing") { waiting = url; draw(); return; }
    await ask("/api/clavis/open", { url }, url);
  }
  const go = text => ask("/api/clavis/go", { text: String(text || "") }, null);

  async function ask(path, body, url) {
    busy = true; failed = false; reader = null;
    try {
      const got = await api(path, body);
      if (last && !last.native) await readHere(got.url);
      else { drawn = ""; fill(room()); }
      busy = false; look();
    } catch (e) {
      busy = false; failed = true; drawn = ""; note("The link was not opened", e.message, url ? h("button", { class: "primary", onclick: () => open(url) }, "Try again") : null,
        h("button", { onclick: () => { failed = false; drawn = ""; look(); } }, "Close"));
      place(); clearTimeout(timer); timer = setTimeout(look, 700);
    }
  }

  // Othello in a web browser has no window to lay a view over, and most sites refuse a frame: the page's text is shown.
  async function readHere(url) {
    if (last.home && url.startsWith(last.home)) { drawn = "frame"; fill(room(), h("iframe", { src: url, title: "Clavis" })); return; }
    reader = { url }; drawn = ""; note("Opening", url);
    const paragraphs = (t) => String(t || "").split(/\n+/).filter(x => x.trim()).map(x => h("p", {}, x));
    const help = h("p", { class: "small soft" }, "Othello is running in a web browser, so Clavis shows this page's text. In Othello's own window the page itself opens here.");
    try {
      const p = await api("/api/clavis/read", { url });
      fill(room(), h("article", { class: "reader" }, h("h1", {}, p.title || url), h("div", { class: "small soft" }, [p.site, p.published].filter(Boolean).join(" · ")), help, paragraphs(p.text)));
    } catch (e) { fill(room(), h("article", { class: "reader" }, h("h1", {}, url), h("div", { class: "status bad" }, e.message), help)); }
    drawn = "reader";
  }

  async function act(what) {
    if (what === "reload" && last && last.view.error && last.view.url) { await ask("/api/clavis/go", { text: last.view.url }, null); return; }
    try { await api("/api/clavis/do", { what }); } catch (e) { /* the next look says what is there */ }
    look();
  }
  async function again() { try { await api("/api/clavis/restart", {}); } catch (e) { /* said by the next look */ } drawn = ""; setTimeout(look, 200); }

  return { start, open, address, title: () => (last && last.native ? last.view.title : ""), shown(now) { on = now; if (last) { if (on) { drawn = drawn === "reader" ? drawn : ""; look(); } place(); } },
    hide() { on = false; return Promise.resolve(place()); } };
})();
