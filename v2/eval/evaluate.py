"""Stage 1's model tests: the same prompts the app uses, on labelled fictional articles, scored automatically.

    python -m v2.eval.evaluate tasks  --out DIR                 # write every task (system + user text) as JSON
    python -m v2.eval.evaluate local  --url http://127.0.0.1:8080/v1 --name qwen3-4b --out v2/eval/results/qwen3-4b.json
    python -m v2.eval.evaluate score  v2/eval/results/*.json    # the table

Extraction is scored on: valid JSON; how many labelled facts were found; figures that are not in the article
(invented or altered numbers); quotes that are not word for word. Comparison (given the same correct claims to
every model, so it does not depend on extraction) is scored on: finding the planted conflict; naming the right
outlier outlets; flagging an outlet that is not an outlier (the most harmful mistake, because it marks that
outlet's profile); and sorting agreed and single-outlet claims.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.common.clients import parse_json_reply  # noqa: E402
from v2.common.text import norm, numbers  # noqa: E402
from v2.stage1 import prompts  # noqa: E402

CASES = Path(__file__).parent / "cases.json"
WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
         "ten": "10", "eleven": "11", "twelve": "12", "twenty": "20", "hundred": "100", "dozen": "12",
         "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5", "sixth": "6", "seventh": "7",
         "eighth": "8", "ninth": "9", "tenth": "10"}


def load_cases() -> dict:
    return json.loads(CASES.read_text())


def tasks(live: list[dict] | None = None) -> list[dict]:
    out = []
    for ev in load_cases()["events"]:
        for a in ev["articles"]:
            out.append({"id": f"extract:{a['id']}", "kind": "extract", "system": prompts.EXTRACT_SYSTEM,
                        "user": prompts.extract_user(a["outlet"], a["headline"], a["text"])})
        out.append({"id": f"compare:{ev['id']}", "kind": "compare", "system": prompts.COMPARE_SYSTEM,
                    "user": prompts.compare_user(ev["title"], ev["gold_claims"])})
    posts = load_cases().get("posts")
    if posts:
        from v2.stage2.core import READ_SYSTEM
        ev = next(x for x in load_cases()["events"] if x["id"] == posts["event"])
        claims = [{"outlet": o, "text": c["text"]} for o, cs in ev["gold_claims"].items() for c in cs]
        listing = "\n".join(f"{i + 1}. ({c['outlet']}) {c['text']}" for i, c in enumerate(claims))
        for item in posts["items"]:   # the same words Stage 2 sends (v2/stage2/core.py Stage2.read)
            user = (f"News event: {ev['title']}\nNews claims:\n{listing}\n\nPost by {item['author']} on {item['platform']} "
                    f"(https://example.org/{item['id']}):\n{item['text']}\nNote from the person who saved it: (none)")
            out.append({"id": f"read:{item['id']}", "kind": "read", "system": READ_SYSTEM, "user": user})
    for i, a in enumerate(live or [], 1):
        out.append({"id": f"extract:L{i}", "kind": "extract", "system": prompts.EXTRACT_SYSTEM,
                    "user": prompts.extract_user(a["outlet"], a["headline"], a["text"]), "live": True})
    return out


# ------------------------------------------------------------------ scoring

def figures(text: str) -> set[str]:
    t = re.sub(r"\b(no|any|every|some)\s?one\b", " ", norm(text))   # "no one" is not the number 1
    found = set(numbers(t))
    for w, d in WORDS.items():
        if re.search(rf"\b{w}\b", t):
            found.add(d)
    return {f.rstrip(".").lstrip("0") or "0" for f in found}


def claim_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("text", "number", "quote", "who"))


def score_extract(raw: str, article: dict | None, article_text: str) -> dict:
    try:
        data = parse_json_reply(raw)
        claims = data.get("claims") if isinstance(data, dict) else data
        claims = [c for c in claims or [] if isinstance(c, dict) and c.get("text")]
        valid = bool(claims)
    except Exception:
        return {"valid": False, "claims": 0, "recall": 0.0 if article else None, "bad_figures": 0, "bad_quotes": 0}
    have = figures(article_text)
    bad_fig = bad_quote = 0
    for c in claims:
        figs = figures(str(c.get("text") or "") + " " + str(c.get("number") or ""))
        if figs - have:
            bad_fig += 1
        q = norm(str(c.get("quote") or "")).strip(" \"'")
        if q and q not in ("null", "none") and not prompts.grounded({"quote": c.get("quote")}, article_text):
            bad_quote += 1
    out = {"valid": valid, "claims": len(claims), "bad_figures": bad_fig, "bad_quotes": bad_quote}
    if article:
        found = 0
        for f in article["facts"]:
            for c in claims:
                t = norm(claim_text(c))
                num_ok = True
                if f.get("number"):
                    want = f["number"].replace(",", "")
                    num_ok = want in {x.replace(",", "") for x in figures(t)} or any(w in t for w in f.get("word_numbers", []))
                kw_ok = any(k in t for k in f["keywords"])
                if num_ok and kw_ok:
                    found += 1
                    break
        out["recall"] = round(found / len(article["facts"]), 3)
        out["facts_found"] = f"{found}/{len(article['facts'])}"
    return out


def score_compare(raw: str, event: dict, guard: bool = False) -> dict:
    lab = event["compare_labels"]
    try:
        d = parse_json_reply(raw)
        assert isinstance(d, dict)
        if guard:   # the app's fixed rules, applied after the model (v2/stage1/prompts.py check_comparison)
            d = prompts.check_comparison(d)
    except Exception:
        return {"valid": False, "conflict_found": 0.0, "outliers_right": 0.0, "false_flags": 0, "agreed": 0.0, "only_one": 0.0}
    outlets = set(event["gold_claims"])

    def low(x):
        return norm(json.dumps(x, ensure_ascii=False))
    conflicts = [c for c in d.get("conflicts") or [] if isinstance(c, dict)]
    found = right = 0
    used = set()
    for lc in lab["conflicts"]:
        match = next((i for i, c in enumerate(conflicts) if i not in used and any(k in low(c) for k in lc["keywords"])), None)
        if match is None:
            continue
        used.add(match)
        found += 1
        named = {str(o).lower().removeprefix("www.") for o in conflicts[match].get("outliers") or []}
        right += named == set(lc["outliers"])
    allowed = {o for lc in lab["conflicts"] for o in lc["outliers"]}
    false_flags = 0
    for c in conflicts:
        for o in c.get("outliers") or []:
            o = str(o).lower().removeprefix("www.")
            if o in outlets and o not in allowed:
                false_flags += 1
    agreed_text = low(d.get("agreed") or [])
    agreed = sum(any(k in agreed_text for k in a["keywords"]) for a in lab["agreed"]) / len(lab["agreed"])
    singles = [s for s in d.get("only_one") or [] if isinstance(s, dict)]
    one = sum(any(str(s.get("outlet", "")).lower() == x["outlet"] and any(k in low(s) for k in x["keywords"]) for s in singles)
              for x in lab["only_one"]) / len(lab["only_one"])
    n = len(lab["conflicts"])
    return {"valid": True, "conflict_found": round(found / n, 3), "outliers_right": round(right / n, 3),
            "false_flags": false_flags, "agreed": round(agreed, 3), "only_one": round(one, 3)}


def score_read(raw: str, item: dict) -> dict:
    try:
        d = parse_json_reply(raw)
        assert isinstance(d, dict)
    except Exception:
        return {"valid": False, "stance": 0, "firsthand": 0 if item["firsthand"] is not None else None, "link": 0}
    out = {"valid": True, "stance": int(str(d.get("stance", "")).lower() in item["stance"])}
    out["firsthand"] = None if item["firsthand"] is None else int(bool(d.get("firsthand")) == item["firsthand"])
    links = [l for l in d.get("links_to_news") or [] if isinstance(l, dict)]
    if item["links"] is None:
        out["link"] = int(not links)
    else:
        def num(l):
            try:
                return int(l.get("claim"))
            except (TypeError, ValueError):
                return None
        good = any(num(l) in item["links"]["claims"] and l.get("relation") in item["links"]["relations"] for l in links)
        wrong = any(num(l) in item["links"]["claims"] and l.get("relation") not in item["links"]["relations"] for l in links)
        out["link"] = int(good and not wrong)
    return out


def score_file(path: Path, live: list[dict] | None = None) -> dict:
    res = json.loads(path.read_text())
    cases = load_cases()
    arts = {a["id"]: a for e in cases["events"] for a in e["articles"]}
    events = {e["id"]: e for e in cases["events"]}
    ex, cm, lv, rd, cg = [], [], [], [], []
    posts = {p["id"]: p for p in (cases.get("posts") or {}).get("items", [])}
    seconds = []
    for tid, out in res["outputs"].items():
        kind, key = tid.split(":")
        raw = out["text"] if isinstance(out, dict) else out
        if isinstance(out, dict) and out.get("seconds"):
            seconds.append(out["seconds"])
        if kind == "extract" and key in arts:
            ex.append(score_extract(raw, arts[key], arts[key]["text"]))
        elif kind == "extract" and live and key.startswith("L"):
            lv.append(score_extract(raw, None, live[int(key[1:]) - 1]["text"]))
        elif kind == "compare":
            cm.append(score_compare(raw, events[key]))
            cg.append(score_compare(raw, events[key], guard=True))
        elif kind == "read" and key in posts:
            rd.append(score_read(raw, posts[key]))

    def mean(xs, k):
        vals = [x[k] for x in xs if x.get(k) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    summary = {
        "model": res["model"], "how": res.get("how"),
        "extract_valid": f"{sum(x['valid'] for x in ex)}/{len(ex)}", "extract_recall": mean(ex, "recall"),
        "claims": sum(x["claims"] for x in ex), "bad_figures": sum(x["bad_figures"] for x in ex),
        "bad_quotes": sum(x["bad_quotes"] for x in ex),
        "compare_valid": f"{sum(x['valid'] for x in cm)}/{len(cm)}", "conflict_found": mean(cm, "conflict_found"),
        "outliers_right": mean(cm, "outliers_right"), "false_flags": sum(x["false_flags"] for x in cm),
        "agreed": mean(cm, "agreed"), "only_one": mean(cm, "only_one"),
        "false_flags_in_app": sum(x["false_flags"] for x in cg), "outliers_right_in_app": mean(cg, "outliers_right"),
        "seconds_per_task": round(sum(seconds) / len(seconds), 1) if seconds else None,
    }
    if rd:
        summary.update(read_valid=f"{sum(x['valid'] for x in rd)}/{len(rd)}", read_stance=mean(rd, "stance"),
                       read_firsthand=mean(rd, "firsthand"), read_link=mean(rd, "link"))
    if lv:
        summary.update(live_valid=f"{sum(x['valid'] for x in lv)}/{len(lv)}", live_claims=sum(x["claims"] for x in lv),
                       live_bad_figures=sum(x["bad_figures"] for x in lv), live_bad_quotes=sum(x["bad_quotes"] for x in lv))
    summary["detail"] = {"extract": ex, "compare": cm, "live": lv, "read": rd}
    return summary


# ------------------------------------------------------------------ running a local model (llama.cpp's server)

def run_local(url: str, name: str, out: Path, live: list[dict] | None, model: str = "local", max_tokens: int = 1800,
              no_think: bool = False, schema: bool = False) -> None:
    results = json.loads(out.read_text()) if out.exists() else {
        "model": name, "outputs": {}, "how": f"llama.cpp server at {url}" + (", JSON schema kept" if schema else "")}
    for t in tasks(live):
        if t["id"] in results["outputs"]:
            continue
        system = t["system"] + "\nReply with JSON only, no other text."   # what the host's gateway adds
        user = t["user"] + (" /no_think" if no_think else "")
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0.1, "max_tokens": max_tokens}
        if schema:   # what the host's gateway asks of models on this computer (v2/common/schemas.py)
            from v2.common.schemas import SCHEMAS
            task = {"extract": "extract", "compare": "compare", "read": "social_read"}[t["kind"]]
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "othello_result", "schema": SCHEMAS[task]}}
        req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        started = time.time()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=1800) as r:
            data = json.loads(r.read())
        text = data["choices"][0]["message"].get("content") or ""
        results["outputs"][t["id"]] = {"text": text, "seconds": round(time.time() - started, 1),
                                       "output_tokens": (data.get("usage") or {}).get("completion_tokens")}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        print(f"{name} {t['id']}: {results['outputs'][t['id']]['seconds']}s", flush=True)


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("tasks")
    a.add_argument("--out", required=True)
    a.add_argument("--live")
    b = sub.add_parser("local")
    b.add_argument("--url", required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--live")
    b.add_argument("--no-think", action="store_true")
    b.add_argument("--schema", action="store_true", help="keep answers to each task's JSON schema, as the app does")
    b.add_argument("--max-tokens", type=int, default=1800)
    c = sub.add_parser("score")
    c.add_argument("files", nargs="+")
    c.add_argument("--live")
    c.add_argument("--json")
    args = p.parse_args(argv)
    live = json.loads(Path(args.live).read_text()) if getattr(args, "live", None) else None
    if args.cmd == "tasks":
        Path(args.out).mkdir(parents=True, exist_ok=True)
        for t in tasks(live):
            Path(args.out, t["id"].replace(":", "_") + ".json").write_text(json.dumps(t, ensure_ascii=False, indent=1))
    elif args.cmd == "local":
        run_local(args.url, args.name, Path(args.out), live, max_tokens=args.max_tokens, no_think=args.no_think,
                  schema=args.schema)
    else:
        rows = [score_file(Path(f), live) for f in args.files]
        keys = ["model", "extract_valid", "extract_recall", "bad_figures", "bad_quotes", "compare_valid", "conflict_found",
                "outliers_right", "false_flags", "false_flags_in_app", "outliers_right_in_app", "agreed", "only_one",
                "seconds_per_task"]
        if live:
            keys += ["live_valid", "live_claims", "live_bad_figures", "live_bad_quotes"]
        keys += ["read_valid", "read_stance", "read_firsthand", "read_link"]
        print(" | ".join(keys))
        for r in rows:
            print(" | ".join(str(r.get(k)) for k in keys))
        if args.json:
            Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
