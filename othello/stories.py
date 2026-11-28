"""Stage 5: the story workbench.

Flow, as the plan sets out:
1. Start a story from an event.
2. Choose citations from the event's accepted articles and posts, and set each
   citation's verification label (suggested by the independence rules, M3).
3. Write the angle: typed, or spoken with Handy, which types into the box (A4).
4. Write the text yourself (manual mode), or have a model draft it (AI mode).
   The model sees only the approved citations (headline, outlet, link, label,
   note) and the angle, never anything else.
5. Run the citation check, edit, and save versions (every version is kept, M10).
6. A person marks the draft as checked. The result is always a draft (A1).
"""

from __future__ import annotations

import difflib
import hashlib
import html
import re
import sqlite3
from typing import Callable

from . import audit
from .db import all_rows, one, scalar, tx
from .independence import LABELS, source_groups, suggest_label
from .languages import language_name
from .models import ModelError
from .models.service import ModelService
from .text import keywords, normalize_text
from .util import now_iso

INPUT_METHODS = ("typed", "dictated", "mixed")
MAX_BODY = 60_000
MAX_ANGLE = 20_000

# ------------------------------------------------------------------ reading


def _story_or_error(conn: sqlite3.Connection, story_id: int, user: dict, *, edit: bool = False) -> dict:
    story = one(conn, "SELECT * FROM stories WHERE id = ?", (story_id,))
    if story is None:
        raise LookupError("story not found")
    if story["owner_user_id"] != user["id"] and user["role"] != "admin":
        raise PermissionError("only the writer of this story or an admin can open it")
    return story


def citations(conn: sqlite3.Connection, story_id: int, *, include_removed: bool = True) -> list[dict]:
    rows = all_rows(
        conn,
        "SELECT c.*, i.kind, i.url, i.headline, i.headline_translated, i.language, i.published_at,"
        " i.published_at_approx, i.platform, i.account_handle, i.account_is_public, i.caption, i.transcript,"
        " (SELECT COALESCE(SUM(length(r.text)), 0) FROM readings r WHERE r.item_id = i.id AND r.status = 'done') AS read_chars,"
        " (SELECT r.file_name FROM readings r WHERE r.item_id = i.id AND r.file_name IS NOT NULL ORDER BY r.id LIMIT 1) AS file_name,"
        " o.domain AS outlet, o.name AS outlet_name, o.owner_group FROM story_citations c"
        " JOIN items i ON i.id = c.item_id LEFT JOIN outlets o ON o.id = i.outlet_id"
        " WHERE c.story_id = ? ORDER BY c.number", (story_id,))
    if not include_removed:
        rows = [r for r in rows if r["status"] == "approved"]
    for row in rows:
        row["label_name"] = LABELS.get(row["label"], row["label"])
        row["private_person"] = row["kind"] == "social" and row["account_is_public"] == 0
    return rows


def versions(conn: sqlite3.Connection, story_id: int) -> list[dict]:
    return all_rows(
        conn,
        "SELECT v.id, v.version_no, v.method, v.note, v.created_at, v.model_call_id, v.citation_check_json,"
        " u.username AS created_by_name, mc.provider, mc.model, mc.model_version, LENGTH(v.body) AS characters"
        " FROM story_versions v LEFT JOIN users u ON u.id = v.created_by LEFT JOIN model_calls mc ON mc.id = v.model_call_id"
        " WHERE v.story_id = ? ORDER BY v.version_no DESC", (story_id,))


def get_story(conn: sqlite3.Connection, story_id: int, user: dict) -> dict:
    story = _story_or_error(conn, story_id, user)
    story["event"] = one(conn, "SELECT id, title, status, first_seen, last_updated FROM events WHERE id = ?",
                         (story["event_id"],))
    story["citations"] = citations(conn, story_id)
    story["versions"] = versions(conn, story_id)
    story["current"] = one(conn, "SELECT * FROM story_versions WHERE id = ?", (story["current_version_id"],)) \
        if story["current_version_id"] else None
    cited = {c["item_id"] for c in story["citations"] if c["status"] == "approved"}
    story["available"] = [s for s in available_sources(conn, story["event_id"]) if s["id"] not in cited]
    story["owner"] = scalar(conn, "SELECT username FROM users WHERE id = ?", (story["owner_user_id"],))
    story["checked_by_name"] = scalar(conn, "SELECT username FROM users WHERE id = ?", (story["checked_by"],)) \
        if story["checked_by"] else None
    story["sources_summary"] = source_groups(conn, story["event_id"])
    return story


_READ_COLUMNS = ("(SELECT COALESCE(SUM(length(r.text)), 0) FROM readings r WHERE r.item_id = i.id AND r.status = 'done')"
                 " AS read_chars, (SELECT r.file_name FROM readings r WHERE r.item_id = i.id AND r.file_name IS NOT NULL"
                 " ORDER BY r.id LIMIT 1) AS file_name")


def with_readings(conn: sqlite3.Connection, story: dict, cites: list[dict]) -> list[dict]:
    """Attach what the readers extracted: the full text (for the check) and a short excerpt (for the model)."""
    from .reading import excerpt, readings_text

    texts = readings_text(conn, [c["item_id"] for c in cites])
    event_title = scalar(conn, "SELECT title FROM events WHERE id = ?", (story["event_id"],)) or ""
    focus = set(keywords(f"{event_title} {story.get('angle_notes') or ''}"))
    for c in cites:
        text = texts.get(c["item_id"], "")
        c["read_text"] = text
        c["excerpt"] = excerpt(text, focus | set(keywords(c.get("headline_translated") or c.get("headline") or ""))) if text else ""
    return cites


def available_sources(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    """Accepted articles and posts of the event: what a story may cite."""
    rows = all_rows(
        conn,
        "SELECT i.id, i.kind, i.url, i.headline, i.headline_translated, i.published_at, i.platform, i.account_handle,"
        " i.account_is_public, o.domain AS outlet, " + _READ_COLUMNS + " FROM event_items ei JOIN items i ON i.id = ei.item_id"
        " LEFT JOIN outlets o ON o.id = i.outlet_id WHERE ei.event_id = ? AND ei.status = 'accepted'"
        " UNION ALL "
        "SELECT i.id, i.kind, i.url, i.headline, i.headline_translated, i.published_at, i.platform, i.account_handle,"
        " i.account_is_public, o.domain AS outlet, " + _READ_COLUMNS + " FROM social_candidates sc JOIN items i ON i.id = sc.item_id"
        " LEFT JOIN outlets o ON o.id = i.outlet_id WHERE sc.event_id = ? AND sc.status = 'accepted'",
        (event_id, event_id))
    for row in rows:
        row["suggested_label"], row["suggested_reason"] = suggest_label(conn, event_id, row["kind"])
        row["private_person"] = row["kind"] == "social" and row["account_is_public"] == 0
    return rows


def list_stories(conn: sqlite3.Connection, user: dict, *, everyone: bool = False) -> list[dict]:
    where, params = ("", ()) if (everyone and user["role"] == "admin") else (" WHERE s.owner_user_id = ?", (user["id"],))
    return all_rows(conn, "SELECT s.id, s.title, s.status, s.event_id, s.created_method, s.updated_at, s.created_at,"
                          " e.title AS event_title, u.username AS owner,"
                          " (SELECT COUNT(*) FROM story_citations c WHERE c.story_id = s.id AND c.status = 'approved') AS citations,"
                          " (SELECT COUNT(*) FROM story_versions v WHERE v.story_id = s.id) AS versions"
                          f" FROM stories s JOIN events e ON e.id = s.event_id JOIN users u ON u.id = s.owner_user_id{where}"
                          " ORDER BY s.updated_at DESC", params)


# ------------------------------------------------------------------ writing: story, citations, angle


def _touch(conn: sqlite3.Connection, story_id: int, status: str | None = None) -> None:
    story = one(conn, "SELECT * FROM stories WHERE id = ?", (story_id,))
    if status is None:
        if story["current_version_id"]:
            status = "checked" if story["status"] == "checked" else "needs_check"
        elif scalar(conn, "SELECT COUNT(*) FROM story_citations WHERE story_id = ? AND status = 'approved'", (story_id,)):
            status = "drafting"
        else:
            status = "citations"
    conn.execute("UPDATE stories SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso(), story_id))


def create_story(conn: sqlite3.Connection, *, user: dict, event_id: int, profile: dict | None = None,
                 title: str | None = None, method: str = "manual") -> dict:
    event = one(conn, "SELECT * FROM events WHERE id = ?", (event_id,))
    if event is None or event["status"] != "open":
        raise LookupError("open event not found")
    name = (title or event["title"]).strip()[:300]
    now = now_iso()
    with tx(conn):
        story_id = int(conn.execute(
            "INSERT INTO stories (event_id, owner_user_id, profile_id, title, created_method, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (event_id, user["id"], profile["id"] if profile else None, name, method, now, now)).lastrowid)
        audit.record(conn, stage="drafting", action="story_started", user=user, target_type="story", target_id=story_id,
                     details={"event_id": event_id, "title": name, "method": method})
    return get_story(conn, story_id, user)


def update_story(conn: sqlite3.Connection, *, user: dict, story_id: int, title: str | None = None,
                 angle_notes: str | None = None, angle_input: str | None = None) -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    changes = {}
    if title is not None and title.strip() and title.strip()[:300] != story["title"]:
        changes["title"] = title.strip()[:300]
    if angle_notes is not None and angle_notes[:MAX_ANGLE] != story["angle_notes"]:
        changes["angle_notes"] = angle_notes[:MAX_ANGLE]
    if angle_input is not None:
        if angle_input not in INPUT_METHODS:
            raise ValueError("input method must be typed, dictated or mixed")
        if angle_input != story["angle_input"]:
            changes["angle_input"] = angle_input
    if changes:
        with tx(conn):
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE stories SET {sets}, updated_at = ? WHERE id = ?", (*changes.values(), now_iso(), story_id))
            details = {k: v for k, v in changes.items() if k != "angle_notes"}
            if "angle_notes" in changes:
                details["angle_notes"] = changes["angle_notes"]
                details["angle_input"] = changes.get("angle_input", story["angle_input"])
            audit.record(conn, stage="drafting", action="story_updated", user=user, target_type="story",
                         target_id=story_id, details=details)
    return get_story(conn, story_id, user)


def add_citation(conn: sqlite3.Connection, *, user: dict, story_id: int, item_id: int, label: str | None = None,
                 note: str = "", method: str = "manual") -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    allowed = {s["id"]: s for s in available_sources(conn, story["event_id"])}
    if item_id not in allowed:
        raise ValueError("only articles and posts accepted for this event can be cited; accept the match first")
    suggested, reason = allowed[item_id]["suggested_label"], allowed[item_id]["suggested_reason"]
    chosen = label or suggested
    if chosen not in LABELS:
        raise ValueError("unknown verification label")
    existing = one(conn, "SELECT * FROM story_citations WHERE story_id = ? AND item_id = ?", (story_id, item_id))
    with tx(conn):
        if existing:
            conn.execute("UPDATE story_citations SET status = 'approved', label = ?, label_suggested = ?, label_reason = ?"
                         " WHERE id = ?", (chosen, suggested, reason, existing["id"]))
            citation_id, number = existing["id"], existing["number"]
        else:
            number = int(scalar(conn, "SELECT COALESCE(MAX(number), 0) + 1 FROM story_citations WHERE story_id = ?",
                                (story_id,)))
            citation_id = int(conn.execute(
                "INSERT INTO story_citations (story_id, item_id, number, label, label_suggested, label_reason, note,"
                " added_by, added_method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (story_id, item_id, number, chosen, suggested, reason, (note or "")[:1000], user["id"], method,
                 now_iso())).lastrowid)
        _touch(conn, story_id)
        audit.record(conn, stage="review", action="citation_approved", user=user, target_type="story", target_id=story_id,
                     details={"citation": number, "item_id": item_id, "label": chosen, "suggested_label": suggested,
                              "method": method})
    return one(conn, "SELECT * FROM story_citations WHERE id = ?", (citation_id,))  # type: ignore[return-value]


def update_citation(conn: sqlite3.Connection, *, user: dict, story_id: int, citation_id: int,
                    label: str | None = None, note: str | None = None) -> dict:
    _story_or_error(conn, story_id, user, edit=True)
    cit = one(conn, "SELECT * FROM story_citations WHERE id = ? AND story_id = ?", (citation_id, story_id))
    if cit is None:
        raise LookupError("citation not found")
    changes = {}
    if label is not None and label != cit["label"]:
        if label not in LABELS:
            raise ValueError("unknown verification label")
        changes["label"] = label
    if note is not None and note[:1000] != cit["note"]:
        changes["note"] = note[:1000]
    if changes:
        with tx(conn):
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE story_citations SET {sets} WHERE id = ?", (*changes.values(), citation_id))
            _touch(conn, story_id)
            audit.record(conn, stage="review", action="citation_edited", user=user, target_type="story",
                         target_id=story_id, details={"citation": cit["number"],
                                                      **{k: {"old": cit[k], "new": v} for k, v in changes.items()}})
    return one(conn, "SELECT * FROM story_citations WHERE id = ?", (citation_id,))  # type: ignore[return-value]


def remove_citation(conn: sqlite3.Connection, *, user: dict, story_id: int, citation_id: int) -> None:
    _story_or_error(conn, story_id, user, edit=True)
    cit = one(conn, "SELECT * FROM story_citations WHERE id = ? AND story_id = ?", (citation_id, story_id))
    if cit is None:
        raise LookupError("citation not found")
    with tx(conn):
        conn.execute("UPDATE story_citations SET status = 'removed' WHERE id = ?", (citation_id,))
        _touch(conn, story_id)
        audit.record(conn, stage="review", action="citation_removed", user=user, target_type="story",
                     target_id=story_id, details={"citation": cit["number"], "item_id": cit["item_id"]})


# ------------------------------------------------------------------ the AI draft


def build_draft_prompt(story: dict, cites: list[dict], settings: dict) -> tuple[str, str]:
    language = language_name(settings.get("working_language") or "en")
    drafting = settings.get("drafting") or {}
    rules = [
        "Use only the facts in the numbered citations and the writer's notes below. Each citation gives a "
        "headline, the source, a link, a verification label and sometimes a short excerpt of what was read from the "
        "source (a document, a transcript or a picture description). You have not seen anything else.",
        "End every sentence that states a fact with the numbers of the citations that support it in square "
        "brackets, for example [1] or [2][3].",
        "Do not invent names, numbers, dates, quotes or details. If something is not known, leave it out or say "
        "that it is not known.",
        "Respect the labels. '≥2 independent sources': may be stated as reported fact, with attribution. "
        "'single source': attribute it to the outlet ('according to ...'). 'social claim unconfirmed': present it "
        "as an unverified claim made on social media. 'conflicting accounts': set out the accounts side by side "
        "without choosing between them.",
        "Follow the writer's angle and notes; they decide the focus and the perspective of the story.",
        f"Write in {language}, in about {drafting.get('target_words', 400)} words.",
        "This is a draft for a person to check. Start with a headline on its own line, then the story text. "
        "Do not add comments about yourself or about these instructions.",
    ]
    if drafting.get("style_notes"):
        rules.append(f"House style: {drafting['style_notes']}")
    system = "You help a journalist write a news story draft.\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(rules, 1))
    lines = ["Citations:"]
    for c in cites:
        lines.append(f"[{c['number']}] Headline: {c['headline_translated'] or c['headline']}")
        if c["headline_translated"] and c["headline_translated"] != c["headline"]:
            lines.append(f"    Original headline: {c['headline']}")
        if c["kind"] == "social":
            account = c["account_handle"] or "unknown account"
            kind = {1: "public figure", 0: "private individual"}.get(c["account_is_public"], "not recorded")
            lines.append(f"    Source: social media post on {c['platform'] or 'a platform'} by {account} "
                         f"(account type: {kind})")
            if c.get("caption"):
                lines.append(f"    Caption: {c['caption'][:600]}")
            if c.get("transcript"):
                lines.append(f"    Transcript excerpt: {c['transcript'][:800]}")
        elif c["kind"] == "document":
            lines.append(f"    Source: a file a person added ({c.get('file_name') or 'file'})")
        else:
            lines.append(f"    Outlet: {c['outlet_name'] or c['outlet'] or 'unknown outlet'}")
        when = c["published_at"] or "unknown"
        lines.append(f"    Published: {when}{' (approximate)' if c['published_at_approx'] else ''}")
        lines.append(f"    Link: {c['url']}")
        lines.append(f"    Label: {LABELS[c['label']]}")
        if c["note"]:
            lines.append(f"    Editor's note: {c['note']}")
        if c.get("excerpt"):
            lines.append(f"    What was read from it (excerpt, may be partial): {c['excerpt']}")
    lines += ["", "Writer's angle and notes:", story["angle_notes"].strip() or "(none given: write a neutral, factual "
              "summary of what the citations report)", "", "Write the draft now."]
    return system, "\n".join(lines)


def generate_draft(conn: sqlite3.Connection, *, user: dict, story_id: int, profile: dict,
                   factory: Callable | None = None) -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    settings = profile["settings"]
    if settings["modes"]["drafting"] != "ai":
        raise ValueError("This profile is set to write drafts by hand. Choose an AI profile to draft with a model.")
    spec = settings["models"]["draft"]
    if spec.get("provider") in (None, "", "none"):
        raise ValueError("No drafting model is chosen in this profile.")
    cites = with_readings(conn, story, citations(conn, story_id, include_removed=False))
    if not cites:
        raise ValueError("Approve at least one citation before drafting.")
    system, user_text = build_draft_prompt(story, cites, settings)
    with ModelService(conn, user=user, factory=factory) as service:
        result = service.chat("draft", spec, system=system, user_text=user_text,
                              temperature=settings["drafting"]["temperature"], effort="high")
    body = result.text.strip()
    if not body:
        raise ModelError("The model returned an empty draft.")
    check = citation_check(body, cites, story["angle_notes"], settings.get("working_language"))
    version = _save_version(conn, user=user, story_id=story_id, body=body, method="ai", check=check,
                            model_call_id=result.model_call_id, note="AI draft")
    audit.record(conn, stage="drafting", action="draft_generated", user=user, target_type="story", target_id=story_id,
                 details={"version": version["version_no"], "provider": spec["provider"], "model": result.model,
                          "model_version": result.model_version, "model_call_id": result.model_call_id,
                          "prompt_sha256": hashlib.sha256(f"{system}\n{user_text}".encode()).hexdigest(),
                          "citations": [c["number"] for c in cites], "check_ok": check["ok"]})
    return version


# ------------------------------------------------------------------ versions (M10)


def _save_version(conn: sqlite3.Connection, *, user: dict, story_id: int, body: str, method: str, check: dict,
                  model_call_id: int | None = None, note: str = "") -> dict:
    from .util import dumps
    with tx(conn):
        number = int(scalar(conn, "SELECT COALESCE(MAX(version_no), 0) + 1 FROM story_versions WHERE story_id = ?",
                            (story_id,)))
        version_id = int(conn.execute(
            "INSERT INTO story_versions (story_id, version_no, body, method, model_call_id, citation_check_json, note,"
            " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (story_id, number, body[:MAX_BODY], method, model_call_id, dumps(check), note[:300], user["id"],
             now_iso())).lastrowid)
        conn.execute("UPDATE stories SET current_version_id = ?, checked_by = NULL, checked_at = NULL WHERE id = ?",
                     (version_id, story_id))
        _touch(conn, story_id, "needs_check")
    return one(conn, "SELECT * FROM story_versions WHERE id = ?", (version_id,))  # type: ignore[return-value]


def save_version(conn: sqlite3.Connection, *, user: dict, story_id: int, body: str, note: str = "",
                 working_language: str | None = None) -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    text = (body or "").strip()
    if not text:
        raise ValueError("the draft is empty")
    current = one(conn, "SELECT body, method FROM story_versions WHERE id = ?", (story["current_version_id"],)) \
        if story["current_version_id"] else None
    if current and current["body"] == text:
        raise ValueError("nothing has changed since the last version")
    ai_history = bool(scalar(conn, "SELECT COUNT(*) FROM story_versions WHERE story_id = ? AND method != 'manual'",
                             (story_id,)))
    method = "ai_edited" if ai_history else "manual"
    check = citation_check(text, with_readings(conn, story, citations(conn, story_id, include_removed=False)), story["angle_notes"],
                           working_language)
    version = _save_version(conn, user=user, story_id=story_id, body=text, method=method, check=check, note=note)
    audit.record(conn, stage="drafting", action="draft_saved", user=user, target_type="story", target_id=story_id,
                 details={"version": version["version_no"], "method": method, "characters": len(text),
                          "check_ok": check["ok"]})
    return version


def restore_version(conn: sqlite3.Connection, *, user: dict, story_id: int, version_id: int,
                    working_language: str | None = None) -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    old = one(conn, "SELECT * FROM story_versions WHERE id = ? AND story_id = ?", (version_id, story_id))
    if old is None:
        raise LookupError("version not found")
    check = citation_check(old["body"], with_readings(conn, story, citations(conn, story_id, include_removed=False)),
                           story["angle_notes"],
                           working_language)
    version = _save_version(conn, user=user, story_id=story_id, body=old["body"], method=old["method"], check=check,
                            model_call_id=old["model_call_id"], note=f"Restored from version {old['version_no']}")
    audit.record(conn, stage="drafting", action="draft_restored", user=user, target_type="story", target_id=story_id,
                 details={"from_version": old["version_no"], "new_version": version["version_no"]})
    return version


def compare_versions(conn: sqlite3.Connection, *, user: dict, story_id: int, a: int, b: int) -> dict:
    _story_or_error(conn, story_id, user)
    va = one(conn, "SELECT * FROM story_versions WHERE story_id = ? AND version_no = ?", (story_id, a))
    vb = one(conn, "SELECT * FROM story_versions WHERE story_id = ? AND version_no = ?", (story_id, b))
    if va is None or vb is None:
        raise LookupError("version not found")
    old_words, new_words = re.findall(r"\S+|\s+", va["body"]), re.findall(r"\S+|\s+", vb["body"])
    parts = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False).get_opcodes():
        if op == "equal":
            parts.append({"op": "same", "text": "".join(old_words[i1:i2])})
        if op in ("delete", "replace"):
            parts.append({"op": "removed", "text": "".join(old_words[i1:i2])})
        if op in ("insert", "replace"):
            parts.append({"op": "added", "text": "".join(new_words[j1:j2])})
    return {"a": a, "b": b, "parts": parts}


# ------------------------------------------------------------------ the citation check

_MARKER_RE = re.compile(r"\[(\d+(?:\s*[,;–-]\s*\d+)*)\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…。])\s+|\n+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_QUOTE_RE = re.compile(r"[“\"«„]([^”\"»“]{12,}?)[”\"»“]")
HEDGES_EN = ("unverified", "unconfirmed", "claim", "claimed", "claims", "alleged", "allegedly", "posted", "post",
             "video", "social media", "according to", "appeared to", "appears to")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER_RE.findall(text)}


def _marker_numbers(raw: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*[,;]\s*", raw):
        if re.search(r"[–-]", part):
            lo, hi = (int(x) for x in re.split(r"\s*[–-]\s*", part)[:2])
            out.extend(range(min(lo, hi), min(max(lo, hi), min(lo, hi) + 50) + 1))
        elif part.strip().isdigit():
            out.append(int(part))
    return out


def _sentences(body: str) -> list[str]:
    pieces = [p.strip() for p in _SENTENCE_SPLIT.split(body) if p and p.strip()]
    merged: list[str] = []
    for piece in pieces:
        if merged and _MARKER_RE.sub("", piece).strip(" .") == "":
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    return merged


def citation_check(body: str, cites: list[dict], angle: str = "", working_language: str | None = None) -> dict:
    """Check a draft against its approved citations. Errors block "checked"; warnings need a person's judgement."""
    approved = {c["number"]: c for c in cites if c.get("status", "approved") == "approved"}
    source_text = " ".join(filter(None, [angle] + [
        " ".join(filter(None, [c.get("headline"), c.get("headline_translated"), c.get("caption"), c.get("transcript"),
                               c.get("note"), c.get("read_text")])) for c in approved.values()]))
    source_norm = normalize_text(source_text)
    source_numbers = _numbers(source_text)
    errors, warnings, info = [], [], []
    sentences = _sentences(body)
    used: set[int] = set()
    cited_sentences = 0
    for index, sentence in enumerate(sentences):
        numbers_cited = [n for m in _MARKER_RE.findall(sentence) for n in _marker_numbers(m)]
        bare = _MARKER_RE.sub("", sentence).strip()
        short = bare[:90] + ("…" if len(bare) > 90 else "")
        is_heading = index == 0 and not re.search(r"[.!?。]$", bare) and len(bare.split()) <= 20
        if not numbers_cited:
            if not is_heading and len(bare.split()) >= 4:
                warnings.append({"type": "uncited_sentence", "text": f"No citation: “{short}”"})
            continue
        cited_sentences += 1
        for n in numbers_cited:
            if n not in approved:
                errors.append({"type": "unknown_citation",
                               "text": f"[{n}] is not an approved citation (in “{short}”)."})
            used.add(n)
        for number in _numbers(bare) - source_numbers:
            warnings.append({"type": "unsupported_number",
                             "text": f"The number {number} does not appear in the cited sources (“{short}”)."})
        for quote in _QUOTE_RE.findall(bare):
            if normalize_text(quote) not in source_norm:
                warnings.append({"type": "unsupported_quote",
                                 "text": f"The quoted words “{quote[:60]}” are not in the cited sources."})
        labels = {approved[n]["label"] for n in numbers_cited if n in approved}
        if (working_language or "en") == "en" and labels == {"social_unconfirmed"} \
                and not any(h in bare.lower() for h in HEDGES_EN):
            warnings.append({"type": "unconfirmed_as_fact",
                             "text": f"Relies only on unconfirmed social posts; say it is unverified (“{short}”)."})
    for number, cit in approved.items():
        if number not in used:
            info.append({"type": "unused_citation", "text": f"Citation [{number}] is not used in the text."})
        if cit.get("kind") == "social" and cit.get("account_is_public") == 0:
            warnings.append({"type": "private_person",
                             "text": f"Citation [{number}] is a post by a private person. Consider their privacy (M6)."})
            handle = (cit.get("account_handle") or "").lstrip("@")
            if handle and handle.lower() in body.lower():
                warnings.append({"type": "private_handle",
                                 "text": f"The private person's handle @{handle} appears in the text."})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "info": info, "sentences": len(sentences),
            "cited_sentences": cited_sentences, "used": sorted(used)}


def run_check(conn: sqlite3.Connection, *, user: dict, story_id: int, body: str | None = None,
              working_language: str | None = None) -> dict:
    story = _story_or_error(conn, story_id, user)
    if body is None:
        current = one(conn, "SELECT body FROM story_versions WHERE id = ?", (story["current_version_id"],)) \
            if story["current_version_id"] else None
        body = current["body"] if current else ""
    return citation_check(body, with_readings(conn, story, citations(conn, story_id, include_removed=False)),
                          story["angle_notes"], working_language)


def mark_checked(conn: sqlite3.Connection, *, user: dict, story_id: int, working_language: str | None = None) -> dict:
    story = _story_or_error(conn, story_id, user, edit=True)
    if not story["current_version_id"]:
        raise ValueError("there is no draft to check yet")
    check = run_check(conn, user=user, story_id=story_id, working_language=working_language)
    if not check["ok"]:
        raise ValueError("Fix the citation errors first: " + "; ".join(e["text"] for e in check["errors"][:3]))
    version_no = scalar(conn, "SELECT version_no FROM story_versions WHERE id = ?", (story["current_version_id"],))
    with tx(conn):
        conn.execute("UPDATE stories SET checked_by = ?, checked_at = ? WHERE id = ?", (user["id"], now_iso(), story_id))
        _touch(conn, story_id, "checked")
        audit.record(conn, stage="review", action="draft_checked", user=user, target_type="story", target_id=story_id,
                     details={"version": version_no, "warnings_seen": len(check["warnings"])})
    return get_story(conn, story_id, user)


# ------------------------------------------------------------------ automatic stories (entirely AI mode)


def auto_draft_events(conn: sqlite3.Connection, *, user: dict, profile: dict, factory: Callable | None = None,
                      should_stop: Callable[[], bool] = lambda: False) -> dict:
    """Start and draft stories for the largest events that have none yet. Each result is still a draft (A1)."""
    settings = profile["settings"]
    limit = int(settings["drafting"]["auto_draft_events"])
    stats = {"stories_drafted": 0, "errors": []}
    if settings["modes"]["drafting"] != "ai" or limit <= 0:
        return stats
    events = all_rows(conn, "SELECT e.id, COUNT(ei.item_id) AS n FROM events e JOIN event_items ei ON ei.event_id = e.id"
                            " AND ei.status = 'accepted' WHERE e.status = 'open' AND NOT EXISTS ("
                            " SELECT 1 FROM stories s WHERE s.event_id = e.id) GROUP BY e.id HAVING n >= ?"
                            " ORDER BY n DESC, e.last_updated DESC LIMIT ?",
                      (int(settings["drafting"]["auto_draft_min_items"]), limit))
    for event in events:
        if should_stop():
            break
        story = create_story(conn, user=user, event_id=event["id"], profile=profile, method="auto")
        chosen = _auto_citations(conn, event["id"])
        for item_id in chosen:
            add_citation(conn, user=user, story_id=story["id"], item_id=item_id, method="auto")
        try:
            generate_draft(conn, user=user, story_id=story["id"], profile=profile, factory=factory)
            stats["stories_drafted"] += 1
        except (ModelError, ValueError) as exc:
            stats["errors"].append(f"Story {story['id']}: {exc}")
            if "cap" in str(exc) or "Offline" in str(exc):
                break
    return stats


def _auto_citations(conn: sqlite3.Connection, event_id: int) -> list[int]:
    groups = source_groups(conn, event_id)
    chosen = [min(g["item_ids"]) for g in groups["groups"][:8]]
    posts = all_rows(conn, "SELECT item_id FROM social_candidates WHERE event_id = ? AND status = 'accepted'"
                           " ORDER BY score DESC LIMIT 3", (event_id,))
    available = {s["id"] for s in available_sources(conn, event_id)}
    return [i for i in chosen + [p["item_id"] for p in posts] if i in available]


# ------------------------------------------------------------------ export


def export_story(conn: sqlite3.Connection, *, user: dict, story_id: int, fmt: str = "md") -> tuple[str, str, str]:
    """Returns (filename, media type, content). Every export says it is a draft."""
    story = get_story(conn, story_id, user)
    if not story["current"]:
        raise ValueError("there is no draft to export yet")
    cites = [c for c in story["citations"] if c["status"] == "approved"]
    ai_models = sorted({f"{v['provider']}/{v['model']}" for v in story["versions"] if v["method"] != "manual"
                        and v["provider"]})
    if story["status"] == "checked":
        status = f"Draft, checked by {story['checked_by_name']} on {story['checked_at'][:10]}. Check again before any use."
    else:
        status = "Draft, not yet checked by a person."
    ai_note = (f"Written with the help of an AI model ({', '.join(ai_models)}). Each statement should be "
               "supported by the sources listed below.") if ai_models else ""
    source_lines = []
    for c in cites:
        outlet = (f"File: {c.get('file_name') or 'added file'}" if c["kind"] == "document"
                  else c["outlet_name"] or c["outlet"] or c["platform"] or "source")
        when = (c["published_at"] or "")[:16].replace("T", " ")
        approx = " (approximate)" if c["published_at_approx"] else ""
        title = c["headline_translated"] or c["headline"]
        source_lines.append({"n": c["number"], "label": c["label_name"], "outlet": outlet, "title": title,
                             "original": c["headline"] if c["headline_translated"] else None, "url": c["url"],
                             "when": f"{when} UTC{approx}" if when else "time unknown", "note": c["note"]})
    body = story["current"]["body"]
    slug = re.sub(r"[^a-z0-9]+", "-", story["title"].lower()).strip("-")[:50] or f"story-{story_id}"
    if fmt == "md":
        parts = [f"# {story['title']}", "", f"> **{status}**"]
        if ai_note:
            parts.append(f"> {ai_note}")
        parts += ["", body, "", "## Sources", ""]
        for s in source_lines:
            link = f"[{s['title']}]({s['url']})" if str(s["url"]).startswith("http") else s["title"]
            parts.append(f"{s['n']}. **{s['label']}**: {s['outlet']}, {link}, {s['when']}")
            if s["original"]:
                parts.append(f"   Original headline: {s['original']}")
            if s["note"]:
                parts.append(f"   Note: {s['note']}")
        content, media = "\n".join(parts) + "\n", "text/markdown"
    elif fmt == "txt":
        parts = [story["title"], "", status] + ([ai_note] if ai_note else []) + ["", body, "", "Sources"]
        for s in source_lines:
            parts.append(f"[{s['n']}] {s['label']}: {s['outlet']}, “{s['title']}”, {s['when']}, {s['url']}")
        content, media = "\n".join(parts) + "\n", "text/plain"
    elif fmt == "html":
        e = html.escape
        paragraphs = "".join(f"<p>{e(p)}</p>" for p in body.split("\n") if p.strip())
        items = "".join(
            f"<li value=\"{s['n']}\"><strong>{e(s['label'])}</strong>: {e(s['outlet'])}, "
            f"<a href=\"{e(s['url'])}\" rel=\"noopener noreferrer\">{e(s['title'])}</a>, {e(s['when'])}</li>"
            for s in source_lines)
        content = (f"<!doctype html><html><head><meta charset=\"utf-8\"><title>{e(story['title'])}</title></head><body>"
                   f"<h1>{e(story['title'])}</h1><p><strong>{e(status)}</strong></p>"
                   + (f"<p><em>{e(ai_note)}</em></p>" if ai_note else "")
                   + f"{paragraphs}<h2>Sources</h2><ol>{items}</ol></body></html>\n")
        media = "text/html"
    else:
        raise ValueError("format must be md, txt or html")
    audit.record(conn, stage="drafting", action="draft_exported", user=user, target_type="story", target_id=story_id,
                 details={"format": fmt, "version": story["current"]["version_no"], "status": story["status"]})
    return f"{slug}-draft.{fmt}", media, content
