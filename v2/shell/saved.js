"use strict";
// The Saved posts window: opened from the sidebar in the Clavis tab and in Social Sources. In Othello's own window it is a
// view of its own above every other (v2/saved.py); in a web browser it is a frame above the page. It leaves the page under
// it as it is, and stays while a person goes from one part of Othello to another.
const Saved = (() => {
  let button, saveButton, said, frame = null, timer = 0, isOpen = false;

  function start() {
    button = h("button", { title: "Opens your saved posts in a small window over this page", onclick: toggle }, h("span", { "aria-hidden": "true" }, "▤"), "Saved posts");
    saveButton = h("button", { title: "Keeps this page's title, source, date and address in Saved posts", onclick: add }, h("span", { "aria-hidden": "true" }, "+"), "Save this page");
    said = h("div", { class: "said", role: "status" });
    fill(document.getElementById("clavis-side"), button, saveButton, said);
    window.addEventListener("resize", room);
    window.addEventListener("message", ev => {
      const d = ev.data || {}, stage2 = frames.stage2 && ev.source === frames.stage2.contentWindow, own = frame && ev.source === frame.contentWindow;
      if (stage2 && d.othello === "saved-toggle") toggle();
      if (stage2 && d.othello === "saved-add") add();
      if (own && d.othello === "saved-place") lay(d.place);
      if (own && d.othello === "saved-changed") look();
      if (own && d.othello === "open-link" && /^https?:\/\//i.test(d.url || "")) ClavisTab.open(d.url);
    });
    room().then(look);
  }

  const room = () => api("/api/saved/room", { w: innerWidth, h: innerHeight, ratio: window.devicePixelRatio || 1 }).catch(() => {});

  function lay(p) {
    if (!frame || !p) return;
    const n = v => Math.max(0, Math.min(20000, Number(v) || 0)) + "px";
    Object.assign(frame.style, { left: n(p.x), top: n(p.y), width: n(p.w), height: n(p.folded ? 27 : p.h) });
  }

  async function look() {
    clearTimeout(timer);
    try {
      const got = await api("/api/saved/window");
      isOpen = got.window.open;
      button.classList.toggle("on", got.window.open); button.setAttribute("aria-pressed", String(got.window.open));
      if (!got.native && got.window.open && !frame) { frame = h("iframe", { id: "saved-frame", title: "Saved posts", src: "/saved/index.html" }); document.body.append(frame); lay(got.window); }
      if (frame && (got.native || !got.window.open)) { frame.remove(); frame = null; }
    } catch (e) { /* signed out, or closing */ }
    timer = setTimeout(look, 3000);
  }

  async function toggle() {
    try { await room(); const w = (await api("/api/saved/window")).window; await api("/api/saved/window", { open: !w.open }); tell(""); }
    catch (e) { tell(e.message, true); }
    look();
  }

  async function add() {
    const reading = current === "clavis" ? ClavisTab.address() : "";
    try { const r = await api("/api/saved/add", reading ? { url: reading, title: ClavisTab.title() } : {}); tell(r.already ? "Already saved" : "Saved"); }
    catch (e) { tell(e.message, true); }
  }
  function tell(text, bad) {
    if (current === "stage2" && frames.stage2) frames.stage2.contentWindow.postMessage({ othello: "saved-said", text, bad: !!bad }, new URL(frames.stage2.src).origin);
    fill(said, text); said.classList.toggle("bad", !!bad); if (text && !bad) setTimeout(() => fill(said), 4000);
  }

  return { start, isOpen: () => isOpen };
})();
