"""No link in an event leaves Othello: each one opens in the Clavis tab, never in another browser.

Two parts. One reads every page and helper for anything that could open another browser. The other runs the pages' own
link code in Node with a stand-in page, presses the link in every way there is, and looks at what was asked for."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

V2 = Path(__file__).resolve().parents[1]
PAGES = [p for p in sorted(V2.rglob("*")) if p.suffix in (".js", ".html") and "tests" not in p.parts]
CODE = [p for p in sorted(V2.rglob("*.py")) if not {"tests", "eval"} & set(p.parts)]


# a copy of the person's own exported text, made in the page (a "blob"), is saved as a file: no website is opened
OWN_FILES = {("stage3/app.js", 'return h("a", { href: url, download: ex.name, class: "btn" }, "Download a copy");')}
# the two places that may start another program, and what each opens: never a report's address
KNOWN = {("host.py", "import webbrowser"), ("host.py", "webbrowser.open(url)"),            # --browser: Othello's own page, when asked for
         ("helper.py", 'subprocess.Popen(["open", str(folder)])'), ("helper.py", 'subprocess.Popen(["xdg-open", str(folder)])'),
         ("helper.py", "os.startfile(str(folder))   # noqa: S606 (a folder of this stage's own)")}    # Stage 3's export folder


def test_no_page_can_open_another_browser():
    assert len(PAGES) >= 9
    wrong = []
    for p in PAGES:
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"_blank|window\.open\s*\(|allow-popups|allow-top-navigation|location\.(href|assign|replace)\s*[=(]", line) \
                    and not line.strip().startswith(("//", "*", "/*")):
                wrong.append(f"{p.relative_to(V2)}:{n}: {line.strip()[:140]}")
            # an address given straight to a link is Othello's own (# or a file from its own helper), never a report's
            for m in re.finditer(r"href:\s*([^,}]+)", line):
                if m.group(1).strip() != '"#"' and (p.parent.parent.name + "/" + p.name, line.strip()) not in OWN_FILES:
                    wrong.append(f"{p.relative_to(V2)}:{n}: href {m.group(1)[:100]}")
    assert wrong == []


def test_no_helper_can_open_another_browser():
    wrong = []
    for p in CODE:
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"webbrowser\.(open|get)|import webbrowser|os\.startfile|xdg-open|\[[\"']open[\"']", line) and (p.name, line.strip()) not in KNOWN:
                wrong.append(f"{p.relative_to(V2)}:{n}: {line.strip()[:140]}")
    assert wrong == []


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not on this computer")
def test_a_pressed_event_link_asks_for_the_clavis_tab_and_nothing_else():
    script = r"""
const fs = require("fs"), vm = require("vm");
const asked = [], opened = [];
class Node_ { constructor(tag) { this.tagName = tag; this.kids = []; this.attrs = {}; this.on = {}; this.style = {}; this.dataset = {}; this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false }; }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; } removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.on[t] = this.on[t] || []).push(f); } append(...k) { this.kids.push(...k); } appendChild(k) { this.kids.push(k); return k; } replaceChildren(...k) { this.kids = k; }
  querySelector() { return new Node_("x"); } querySelectorAll() { return []; } closest() { return null; } }
const doc = new Node_("document"); Object.assign(doc, { createElement: t => new Node_(t), createTextNode: t => ({ text: t }), getElementById: () => new Node_("x"), body: new Node_("body"), documentElement: new Node_("html"), head: new Node_("head"), querySelector: () => new Node_("x") });
const win = { document: doc, Node: Node_, HTMLElement: Node_, addEventListener() {}, setTimeout() {}, setInterval() {}, clearTimeout() {}, console, URL, Map, location: { href: "http://127.0.0.1:1/", origin: "http://127.0.0.1:1", search: "", hash: "", pathname: "/" },
  navigator: { language: "en" }, localStorage: { getItem: () => null, setItem() {} }, fetch: () => new Promise(() => {}), open: u => opened.push(u), parent: { postMessage: m => asked.push(m) }, BOOT: { stage: "stage1", token: "t" } };
win.window = win; win.self = win; win.globalThis = win; vm.createContext(win);
const src = fs.readFileSync(process.argv[1], "utf8") + "\n;globalThis.__link = link; globalThis.__headline = typeof headline === 'function' ? headline : null;";
vm.runInContext(src, win);
const find = (n, out = []) => { if (n && n.tagName) { if (n.attrs.role === "link" || n.tagName === "a") out.push(n); n.kids.flat(9).forEach(k => find(k, out)); } return out; };
const press = (a, type, more = {}) => { let stopped = false; const ev = Object.assign({ type, target: a, currentTarget: a, button: 0, preventDefault() { stopped = true; }, stopPropagation() {} }, more);
  (a.on[type] || []).forEach(f => f.call(a, ev)); if (typeof a["on" + type] === "function") a["on" + type](ev); return stopped; };
const url = "https://paper.example/a?x=1", report = win.__link(url, "The report"), shown = win.__headline({ url, headline: "Ataque", headline_en: "Attack", headline_code: "es", headline_language: "Spanish", country: "Spain", translated_by: "MADLAD-400 3B" });
const words = n => n == null ? "" : n.text !== undefined ? n.text : n.kids ? n.kids.flat(9).map(words).join("") : String(n);
const out = { hrefs: [], asked, opened, words: words(shown) };
for (const a of [...find(report), ...find(shown)]) { out.hrefs.push(a.attrs.href || a.href || null);
  press(a, "click"); press(a, "click", { ctrlKey: true }); press(a, "click", { metaKey: true, shiftKey: true }); press(a, "auxclick", { button: 1 }); press(a, "keydown", { key: "Enter" }); }
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", script, str(V2 / "common" / "page" / "base.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
    out = json.loads(r.stdout)
    assert out["hrefs"] == [None, None]                    # no address of its own: a browser has nothing to follow
    assert out["opened"] == []                             # nothing opens another window
    assert len(out["asked"]) == 10 and all(m == {"othello": "open-link", "url": "https://paper.example/a?x=1"} for m in out["asked"])
    for part in ("Attack", "Original: ", "Ataque", "Spanish", "Spain", "machine translation"):
        assert part in out["words"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not on this computer")
def test_the_tab_chosen_last_is_the_one_shown():
    """A slow tab that was asked for first must not cover the one a person chose after it."""
    src = (V2 / "stage1" / "page" / "app.js").read_text(encoding="utf-8")
    draw = src[src.index("async function draw()"):src.index("// start a piece of background work")]
    script = ("let tab = 'sources', shown = null; const view = {}, h = () => 0, fill = () => { throw Error('unexpected'); };\n"
              "const wait = ms => new Promise(r => setTimeout(r, ms));\n"
              "const sources = async () => { await wait(60); shown = 'sources'; }, events = async () => { await wait(5); shown = 'events'; };\n"
              "const outlets = 0, headlines = 0, record = 0;\n" + draw +
              "\n(async () => { const a = draw(); tab = 'events'; await Promise.all([a, draw()]); console.log(shown); })();")
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "events", r.stderr[-800:]
