"use strict";
// Social Sources is drawn by Stage 2's page, in its frame; the platform's own page is a browser view that Othello's
// window lays over it (v2/social.py). Stage 2's page says where it keeps room for the view; this passes that on in
// this page's own pixels, and hides the view whenever Stage 2 is not the part of Othello on screen.
const SocialRoom = (() => {
  let room = null, shown = false, queue = Promise.resolve(), hidden = true;

  function place() {
    const f = frames.stage2;
    if (!f) return queue;
    const r = f.getBoundingClientRect(), visible = !!(room && shown && room.visible && r.width > 0);
    if (!visible && hidden) return queue;
    hidden = !visible;
    const p = visible ? { platform: room.platform, x: r.left + room.x, y: r.top + room.y, w: room.w, h: room.h, ratio: window.devicePixelRatio || 1, visible } : { visible };
    // one after the other, so a view hidden last stays hidden
    return queue = queue.then(() => api("/api/social/place", p)).catch(() => { hidden = false; });
  }

  // only Stage 2's own frame may say where a platform's view goes
  window.addEventListener("message", ev => {
    const d = ev.data || {}, f = frames.stage2;
    if (!f || ev.source !== f.contentWindow || d.othello !== "social-room") return;
    const n = k => Math.max(-20000, Math.min(20000, Number(d[k]) || 0));
    room = { platform: String(d.platform || "").slice(0, 20), x: n("x"), y: n("y"), w: n("w"), h: n("h"), visible: !!d.visible };
    place();
  });
  window.addEventListener("resize", () => place());
  return { shown(now) { shown = now; place(); }, hide() { shown = false; return place(); } };
})();
