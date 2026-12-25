"""`--selftest`: checks, without a window, the parts of the packaged app that packaging can break.

The build machines run it on each app before making the download: its pages, both stages started in their own
processes by the app's own program, the built-in Clavis (its service, its news search and its GDELT file reader)
and the built-in engine (with a tiny model when one is given). A report is printed and, with --report, saved.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str, headers: dict | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with OPENER.open(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def selftest(engine_chat: list[str] | None = None, report_path: str | None = None) -> int:
    from v2 import RELEASE, __version__
    report: dict = {"app": f"Othello v2 {__version__}-{RELEASE}", "python": sys.version.split()[0],
                    "platform": sys.platform, "frozen": bool(getattr(sys, "frozen", False)), "checks": {}}
    failures: list[str] = []

    def check(name: str, fn) -> None:
        started = time.time()
        try:
            report["checks"][name] = {"ok": True, "detail": fn(), "seconds": round(time.time() - started, 2)}
        except Exception as exc:  # report every failure, not only the first
            report["checks"][name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
            failures.append(name)

    def libraries():
        import anthropic, cryptography, feedparser, httpx, webview
        return {m.__name__: getattr(m, "__version__", "?") for m in (anthropic, cryptography, feedparser, httpx, webview)}

    def app():
        from v2.host import Host
        os.environ["OTHELLO_GDELT_FILES"] = "0"   # the check downloads nothing from GDELT
        data = Path(tempfile.mkdtemp(prefix="othello-v2-selftest-"))
        host = Host(data)
        url = host.start(0)
        out = {}
        try:
            # sign-in: the first account becomes the admin, and every stage hears who is signed in
            user = host.accounts.create("selftest", "Self-test", secrets.token_urlsafe(12), "admin", by="self-test")
            host.sign_in(user)
            status, page = _get(url)
            assert status == 200 and b"Othello" in page, "the main page is missing"
            assert _get(url + "common/base.js")[0] == 200, "the shared page script is missing"
            for st in ("stage1", "stage2", "stage3"):
                info = host.stage_info.get(st) or {}
                log = data / st / "helper.log"
                assert info.get("url"), f"{st} did not start: " + (log.read_text(errors="replace")[-600:] if log.exists() else "no log")
                assert _get(info["url"])[0] == 200, f"{st}'s page is missing"
                status, body = _get(info["url"] + "api/state", {"X-Token": info["token"]})
                assert status == 200, f"{st} did not answer: {body[:200]!r}"
                out[st] = "started in its own process and answered"
            c = host.clavis
            assert c is not None and c.info, "the built-in Clavis did not start"
            status, body = _get(c.info["url"] + "/v1/status", {"X-Clavis-Key": c.info["key"]})
            st = json.loads(body)
            assert status == 200 and {"news", "open"} <= set(st.get("abilities", [])), f"Clavis's status: {body[:200]!r}"
            assert c.proc.pid != os.getpid() and b"Clavis" in _get(c.home)[1][:4000], "Clavis Othello's page is missing"
            first = c.proc.pid                       # ended on purpose: Othello answers, and starts it again
            c.proc.kill()
            assert _get(url)[0] == 200, "Othello stopped with Clavis Othello"
            end = time.time() + 60
            while time.time() < end and not (c.restarts and c.state == "running"):
                time.sleep(0.2)
            assert c.state == "running" and c.proc.pid != first, f"Clavis Othello was not started again: {c.state} {c.note}"
            out["clavis_again"] = "ended on purpose, and started again while Othello went on"
            said = host.headlines.run([{"text": "Ataque deja 14 muertos en el puerto"}, {"text": "台灣總統大選結果公布"}], translate=False)["rows"]
            assert [r["code"] for r in said] == ["es", "zh"], f"languages: {said}"
            out["translator"] = {"languages": [r["language"] for r in said], **host.headlines._ask({"about": True}, 60)[0]}
            from v2.stage1 import countries
            assert countries.of("bbc.co.uk") == "United Kingdom", "the table of outlets' countries is missing"
            out["clavis"] = f"service {st.get('service')}, abilities {', '.join(st.get('abilities', []))}"
            # GDELT's 15-minute file reader, on a small made-up file
            from v2.clavis import _load, clavis_dir
            service = _load("clavis_selftest_service", clavis_dir() / "platforms" / "desktop" / "service.py")
            cols = [""] * 27
            cols[1], cols[3], cols[4] = "20261223000000", "paper.example", "https://paper.example/a"
            cols[11], cols[25] = "jane doe", "srclc:spa;eng:GT-SPA 1.0"
            cols[26] = "<PAGE_TITLE>Ataque en el puerto</PAGE_TITLE>"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("x.gkg.csv", "\t".join(cols) + "\n")
            rows = service.parse_gkg(buf.getvalue())
            assert rows and rows[0][5] == "spa" and "jane" in rows[0][6], f"GDELT file reader: {rows!r}"
            out["gdelt_reader"] = "reads English and other-language files"
        finally:
            host.stop()
        return out

    def engine_run():
        from othello import engine as eng
        from othello.models.builtin import BuiltinProvider
        manager = eng.EngineManager(Path(tempfile.mkdtemp(prefix="othello-v2-engine-")))
        exe = manager.engine_path()
        assert exe is not None, "llama-server is not inside the app"
        out = {"engine": str(exe), "version": manager.engine_version()}
        if not engine_chat:
            return out
        files = []
        for p in map(Path, engine_chat):
            data = p.read_bytes()
            target = manager.model_dir("selftest-chat") / p.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            files.append(eng.ModelFile(p.name, "", len(data), hashlib.sha256(data).hexdigest()))
        vision = len(engine_chat) > 1
        eng.CATALOG["selftest-chat"] = eng.CatalogModel(id="selftest-chat", name="selftest-chat", role="chat", about="",
                                                        files=tuple(files), source="", licence="", vision=vision,
                                                        context=2048, projector=Path(engine_chat[1]).name if vision else None)
        provider = BuiltinProvider(manager, offline=True)
        try:
            started = time.time()
            answer = provider.chat(model="selftest-chat", system="Answer briefly.", user="What is the capital of France?",
                                   temperature=0.0, max_tokens=24)
            out["chat"] = {"answer": answer.text[:80], "seconds": round(time.time() - started, 1)}
        finally:
            provider.close()
            manager.stop_all()
        return out

    check("libraries", libraries)
    check("app", app)
    check("engine", engine_run)
    report["ok"] = not failures
    text = json.dumps(report, indent=2, default=str)
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    if sys.stdout is not None:  # a windowed Windows app has no console
        print(text)
    return 0 if report["ok"] else 1
