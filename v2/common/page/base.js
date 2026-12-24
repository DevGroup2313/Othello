// Shared by every Othello page: the page's key, API calls, and building elements without inserting raw HTML.
"use strict";
const TOKEN = (document.querySelector('meta[name="token"]') || {}).content || "";

async function api(path, body) {
  const opts = { method: body === undefined ? "GET" : "POST", headers: { "X-Token": TOKEN } };
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) throw new Error(data.error || data.refused || ("HTTP " + r.status));
  return data;
}

// h("div", {class: "x", onclick: fn}, "text", child...) — text is always text, never markup.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.appendChild(typeof kid === "object" ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function link(url, text) {
  const ok = /^https?:\/\//i.test(url || "");
  return ok ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text || url) : h("span", {}, text || url || "");
}

function fill(el, ...kids) { el.replaceChildren(...kids.flat(Infinity).filter(k => k !== null && k !== undefined && k !== false)); }

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(d) ? String(iso) : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function tabs(container, names, onChange) {
  const bar = h("div", { class: "tabs" });
  const buttons = names.map(([id, label]) => h("button", { onclick: () => pick(id) }, label));
  function pick(id) {
    names.forEach(([nid], i) => buttons[i].classList.toggle("on", nid === id));
    try { localStorage.setItem("tab:" + location.port, id); } catch (e) { /* private window */ }
    onChange(id);
  }
  buttons.forEach(b => bar.appendChild(b));
  container.appendChild(bar);
  let start = names[0][0];
  try { start = localStorage.getItem("tab:" + location.port) || start; } catch (e) { /* ignore */ }
  if (!names.some(([id]) => id === start)) start = names[0][0];
  return { pick, start };
}

function say(el, text, bad) { fill(el, text); el.className = "status" + (bad ? " bad" : ""); el.classList.toggle("hidden", !text); }

// a time, short: "9:24 PM" today ("today 9:24 PM" beside other dates), "Dec 22, 9:24 PM" on another day
function short(iso, sayToday) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const today = new Date().toDateString() === d.toDateString();
  return today ? (sayToday ? "today " : "") + d.toLocaleTimeString([], { timeStyle: "short" })
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;

// an outlet's short name: the name you typed for its feed, otherwise its web address
const outletName = o => o.name || o.domain;

// Turns an outlet's web address into the name to show: the name you typed for its feed, otherwise the address.
// Each list is either [{domain, name}] or {domain: name}. A model may write "www.bbc.co.uk": that still matches.
function namer(...lists) {
  const key = d => String(d || "").trim().toLowerCase().replace(/^www\./, "");
  const m = new Map();
  for (const l of lists) {
    const pairs = Array.isArray(l) ? l.map(o => [o && o.domain, o && (o.name || o.outlet_name)]) : Object.entries(l || {});
    for (const [d, n] of pairs) if (d && n) m.set(key(d), n);
  }
  return d => m.get(key(d)) || d;
}
// an outlet chip: its name, with the web address shown on hover
const outletChip = (nm, d) => h("span", { class: "chip", title: d }, nm(d));
