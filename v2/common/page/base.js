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

// Every outside link in Othello is made here, and it opens in the Clavis tab, inside Othello's window. It has no href,
// so no browser has an address of its own to open: not with a middle press, a key held down or the right-press menu.
function link(url, text) {
  if (!/^https?:\/\//i.test(url || "")) return h("span", {}, text || url || "");
  const go = ev => { ev.preventDefault(); ev.stopPropagation(); openInClavis(url); };
  return h("a", { class: "out", role: "link", tabindex: "0", title: url + "\nOpens in the Clavis tab", "data-url": url, onclick: go,
    onauxclick: ev => { if (ev.button === 1) go(ev); }, onkeydown: ev => { if (ev.key === "Enter") go(ev); } }, text || url);
}
// a stage's page asks the shell around it; the shell has the tab itself
function openInClavis(url) {
  if (typeof ClavisTab !== "undefined") ClavisTab.open(url);
  else if (window.parent !== window) window.parent.postMessage({ othello: "open-link", url }, "*");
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
// What stands beside every source: the headline in English, then the original with its language, and the outlet's country.
// Nothing is guessed: a language or a country that is not known says so.
function headline(a, title, onCorrect) {
  const text = title !== undefined ? title : a.headline, en = a.headline_en, other = a.headline_code && a.headline_code !== "en";
  const by = a.translated_by === "MADLAD-400 3B" ? "machine translation" : en ? "translated by " + a.translated_by : null;
  return h("div", { class: "headline" }, link(a.url, en || text || a.url),
    en ? h("div", { class: "small original" }, "Original: ", h("span", { lang: a.headline_code || null, dir: "auto" }, text)) : null,
    h("div", { class: "small soft whence" }, h("span", { title: a.language_from ? "Language: " + a.language_from : null }, a.headline_language || "language not checked yet"),
      " · ", h("span", { title: a.country_from ? "Country: " + (a.country_from === "Wikidata" ? "as Wikidata records it" : /^Othello's/.test(a.country_from) ? "from " + a.country_from : "entered by " + a.country_from) : "No country is known for this outlet. It can be added under Outlets." },
        a.country || "country unknown"),
      by ? [" · ", h("span", { title: a.translated_by === "MADLAD-400 3B" ? "Translated on this computer by MADLAD-400 3B. It can be wrong: check the original." : null }, by)]
        : other ? [" · ", a.translation_note ? "no translation" : "not translated yet"] : null,
      onCorrect && other ? [" · ", correctTranslation(a, text, onCorrect)] : null),
    a.translation_note && en ? h("div", { class: "small" }, h("span", { class: "chip warn" }, a.translation_note)) : null);
}
// the short form, where only a link to the report is shown
const whence = a => h("span", { class: "soft" }, " · ", a.headline_language || "language not checked yet", " · ", a.country || "country unknown");
function correctTranslation(a, text, save) {
  const open = h("button", { class: "link small", onclick: () => {
    const box = h("input", { class: "grow", value: a.headline_en || "", "aria-label": "The headline in English" });
    open.replaceWith(h("span", { class: "row" }, box, h("button", { class: "small", onclick: () => save(text, box.value) }, "Save")));
    box.focus(); } }, a.headline_en ? "correct it" : "write it in English");
  return open;
}
// an event is named after one of its headlines
const titleNote = e => e.title_original ? h("div", { class: "small soft" }, "Original: ", h("span", { dir: "auto" }, e.title_original), " · " + (e.title_language || "")) : null;
const outletAt = o => outletName(o) + " · " + (o.country || "country unknown");
const outletChip = (nm, d) => h("span", { class: "chip", title: d }, nm(d));
