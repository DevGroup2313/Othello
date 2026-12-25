"""Stage 3's citations, checks and reference list. Plain functions with no model, so each one can be tested alone.

Citation style: author and date, after APA (chosen on 24 December 2026). While writing, a source is cited by its
number in square brackets, [3]; the "Cite" button beside each source puts the mark in. Previews and exports write
each mark as (Author, Year). When the sentence names the author just before the mark, the citation is part of the
sentence: "BBC News [2] reported" becomes "BBC News (2026) reported". Every cited work is listed once, in an
alphabetical reference list. The reference formats follow APA 7's patterns for news articles and social media posts
as far as Othello knows them: check them against the APA's own guidance before relying on them.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

from ..common.text import norm, numbers, words

LABELS = {
    "two_plus_independent": "Two or more independent sources",
    "single_source": "Single source",
    "conflicting": "Conflicting accounts",
    "social_unconfirmed": "Social media, not confirmed",
}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
# what a post is called in its reference, by platform
DESCRIPTIONS = {"x": "Post", "tiktok": "Video", "youtube": "Video", "instagram": "Post", "facebook": "Post",
                "reddit": "Online forum post"}
SITES = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook",
         "reddit": "Reddit"}
LONG_QUOTE = 25      # words: quotes from other people's work stay short (an admin can change it in Settings)
LONG_SENTENCE = 35   # words: a longer sentence is marked as perhaps easier to read as two (also in Settings)

MARK = re.compile(r"\[(\d+(?:\s*[,;–-]\s*\d+)*)\]")
MARKS = re.compile(r"\[\d+(?:\s*[,;–-]\s*\d+)*\](?:\s*\[\d+(?:\s*[,;–-]\s*\d+)*\])*")
QUOTE = re.compile(r"[“\"«„]([^”\"»“]{12,}?)[”\"»“]")
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


# -------------------------------------------------------------------- marks

def mark_numbers(raw: str) -> list[int]:
    """"1, 3" -> [1, 3]; "2-4" -> [2, 3, 4]."""
    out: list[int] = []
    for part in re.split(r"\s*[,;]\s*", raw):
        if re.fullmatch(r"\d+\s*[–-]\s*\d+", part):
            a, b = (int(x) for x in re.split(r"\s*[–-]\s*", part))
            if 0 < b - a < 50:
                out.extend(range(a, b + 1))
                continue
        if part.strip().isdigit():
            out.append(int(part))
    return out


def cited_numbers(text: str) -> list[int]:
    return [n for raw in MARK.findall(text or "") for n in mark_numbers(raw)]


# -------------------------------------------------------------------- dates and names

def date_parts(value: str | None) -> tuple[int, int | None, int | None] | None:
    s = str(value or "").strip()
    m = re.match(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), m.group(2), m.group(3)
    return y, int(mo) if mo else None, int(d) if d else None


def year(ref: dict) -> str:
    p = date_parts(ref.get("date"))
    return str(p[0]) if p else "n.d."


def full_date(ref: dict) -> str:
    p = date_parts(ref.get("date"))
    if not p:
        return "n.d."
    y, mo, d = p
    if mo and d:
        return f"{y}, {MONTHS[mo - 1]} {d}"
    if mo:
        return f"{y}, {MONTHS[mo - 1]}"
    return str(y)


def long_date(value: str | None) -> str:
    p = date_parts(value)
    if not p or not p[1] or not p[2]:
        return str(value or "")[:10]
    return f"{MONTHS[p[1] - 1]} {p[2]}, {p[0]}"


def first_words(text: str, n: int = 20) -> str:
    ws = str(text or "").split()
    return " ".join(ws[:n]) + ("…" if len(ws) > n else "")


def name(ref: dict) -> str:
    """The name a citation uses: the author (an outlet, a reporter's surname, or a post's author); with no author, the
    first words of the title. A reporter written "Doe, J." is cited as Doe, as APA does."""
    author = str(ref.get("author") or "").strip()
    if author:
        if ref.get("kind") == "article" and re.fullmatch(r"[^,]+,\s*(?:[A-ZÀ-Ý]\.\s*-?)+", author):
            return author.split(",")[0].strip()
        return author
    return "“" + first_words(ref.get("title") or "Untitled", 4).rstrip("…").rstrip(",;:") + "”"


def _end(text: str) -> str:
    """A full stop after a part of a reference, unless it already ends with one (or with ? or !)."""
    text = str(text).rstrip()
    return text if text.endswith((".", "?", "!")) else text + "."


def letters(refs: list[dict]) -> dict[str, str]:
    """2026a, 2026b: works by the same author in the same year are told apart by title, as APA does."""
    groups: dict[tuple, list[dict]] = {}
    for r in refs:
        groups.setdefault((name(r).lower(), year(r)), []).append(r)
    out = {}
    for group in groups.values():
        if len(group) > 1:
            for i, r in enumerate(sorted(group, key=lambda r: str(r.get("title") or "").lower())):
                out[r["key"]] = "abcdefghijklmnopqrstuvwxyz"[i % 26]
    return out


def _sort_key(ref: dict) -> tuple:
    return (re.sub(r"[^0-9a-z]+", "", name(ref).lower()), year(ref), str(ref.get("title") or "").lower())


# -------------------------------------------------------------------- the reference list

def _em_end(text: str, fmt: str) -> str:
    """An italic title followed by a plain full stop (none after a title that ends with ? or !)."""
    t = str(text).rstrip()
    return _em(t, fmt) if t.endswith(("?", "!")) else _em(t.rstrip("."), fmt) + "."


def _em(text: str, fmt: str) -> str:
    if fmt == "md":
        return f"*{text}*"
    if fmt == "html":
        return f"<em>{html.escape(text)}</em>"
    return text


def _esc(text: str, fmt: str) -> str:
    return html.escape(text) if fmt == "html" else text


def reference(ref: dict, fmt: str = "txt", suffix: str = "") -> str:
    """One entry of the reference list."""
    e = lambda t: _esc(t, fmt)
    date = full_date(ref)
    if date != "n.d.":
        date = date.replace(year(ref), year(ref) + suffix, 1)
    else:
        date = "n.d." + (f"-{suffix}" if suffix else "")
    url = str(ref.get("url") or "")
    link = f'<a href="{html.escape(url)}">{html.escape(url)}</a>' if fmt == "html" and url.startswith("http") else e(url)
    if ref.get("kind") == "post":
        words_ = first_words(ref.get("title") or "(no words saved)")
        desc = f"[{ref.get('description') or 'Post'}]"
        site = ref.get("site") or ""
        tail = link if ref.get("date") else f"Retrieved {e(long_date(ref.get('retrieved')))}, from {link}"
        if ref.get("author"):
            return f"{e(_end(ref['author']))} ({date}). {_em(words_, fmt)} {desc}. {e(site)}. {tail}"
        return f"{_em(words_, fmt)} {desc}. ({date}). {e(site)}. {tail}"
    title = ref.get("title") or "Untitled"
    if ref.get("title_en"):                 # as APA does: the work's own title, then its English in square brackets
        title = f"{title} [{ref['title_en']}]"
    author = ref.get("author")
    site = ref.get("site")
    if not author:
        return f"{_em_end(title, fmt)} ({date}). {e(_end(site)) + ' ' if site else ''}{link}"
    site_part = f" {e(_end(site))}" if site and site != author else ""
    return f"{e(_end(author))} ({date}). {_em_end(title, fmt)}{site_part} {link}"


def reference_list(refs: list[dict], fmt: str = "txt") -> list[str]:
    suffix = letters(refs)
    return [reference(r, fmt, suffix.get(r["key"], "")) for r in sorted(refs, key=_sort_key)]


# -------------------------------------------------------------------- marks to (Author, Year)

def render(body: str, sources: dict[int, list[dict]], fmt: str = "txt") -> tuple[str, list[dict]]:
    """Writes every [n] as an author-and-date citation. Returns the text and the works cited, in order of first use.
    sources: {source number: [the works behind it]}. A number that is not a source stays visible as [n?]."""
    cited: list[dict] = []
    seen: set[str] = set()
    for m in MARKS.finditer(body or ""):
        for n in cited_numbers(m.group(0)):
            for r in sources.get(n) or []:
                if r["key"] not in seen:
                    seen.add(r["key"])
                    cited.append(r)
    suffix = letters(cited)
    yr = lambda r: (year(r) + suffix.get(r["key"], "")) if year(r) != "n.d." else ("n.d." + (f"-{suffix[r['key']]}" if r["key"] in suffix else ""))
    out, pos = [], 0
    for m in MARKS.finditer(body or ""):
        nums = cited_numbers(m.group(0))
        refs, unknown, keys = [], [], set()
        for n in nums:
            if n not in sources or not sources[n]:
                unknown.append(n)
            for r in sources.get(n) or []:
                if r["key"] not in keys:
                    keys.add(r["key"])
                    refs.append(r)
        before = (body or "")[pos:m.start()]
        prefix = (body or "")[:m.start()].rstrip().lower()
        integral = next((r for r in refs if name(r).lower() and prefix.endswith(name(r).lower())), None)
        # works by one author are joined, as APA does: (BBC News, 2026a, 2026b)
        mine = [r for r in refs if integral is not None and name(r) == name(integral)]
        others = sorted([r for r in refs if r not in mine], key=_sort_key)
        grouped: dict[str, list[str]] = {}
        for r in others:
            grouped.setdefault(name(r), []).append(yr(r))
        parts = [f"{who}, {', '.join(years)}" for who, years in grouped.items()]
        if integral is not None:
            text = ", ".join(yr(r) for r in sorted(mine, key=_sort_key)) + ("; see also " + "; ".join(parts) if parts else "")
        else:
            text = "; ".join(parts)
        text = f"({text})" if text else ""
        if unknown:
            text = (text + " " if text else "") + " ".join(f"[{n}?]" for n in unknown)
        if text and before and not before[-1].isspace() and before[-1] not in "(":
            text = " " + text
        out.append(_esc(before, fmt))
        out.append(_esc(text, fmt))
        pos = m.end()
    out.append(_esc((body or "")[pos:], fmt))
    return "".join(out), cited


# -------------------------------------------------------------------- the citation check

HEDGES_SOCIAL = ("unverified", "unconfirmed", "not confirmed", "not been confirmed", "claim", "claimed", "claims",
                 "alleged", "allegedly", "posted", "post", "posts", "video", "social media", "according to",
                 "appeared to", "appears to", "wrote", "said on", "users", "people say")
HEDGES_CONFLICT = ("while", "whereas", "but", "however", "differ", "differs", "different", "disputed", "dispute",
                   "vary", "varies", "varied", "range from", "ranged from", "estimates",
                   "conflicting", "versions", "accounts", "others", "other outlets", "another", "according to",
                   "put the figure", "put the number")
ATTRIBUTION = ("according to", "reported", "reports", "reporting", "said", "says", "told", "wrote", "writes",
               "stated", "announced", "confirmed", "quoted")
EXEMPT_SECTIONS = ("open questions", "questions", "what to check", "to check")


def _lines(body: str):
    """(section heading, line) for every line with words, leaving out headings and list marks."""
    section = ""
    for raw in (body or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            section = line.lstrip("#").strip().lower()
            continue
        yield section, re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line)


def sentences(line: str) -> list[str]:
    """Sentences of one line; a mark written after the full stop ("flooded. [1]") stays with its sentence."""
    out: list[str] = []
    for part in SENTENCE_END.split(line):
        if out and MARKS.fullmatch(part.strip().rstrip(".")):
            out[-1] += " " + part
        elif part.strip():
            out.append(part)
    return out


def source_text(src: dict) -> str:
    parts = [src.get("text") or ""]
    d = src.get("detail") or {}
    for k in ("quote", "number", "who", "excerpt", "headline", "outlet_name"):
        if d.get(k):
            parts.append(str(d[k]))
    for v in d.get("versions") or []:
        parts.append(f"{v.get('outlet_name') or v.get('outlet')}: {v.get('says')}")
    for r in src.get("refs") or []:
        parts += [str(r.get("title") or ""), str(r.get("author") or ""), str(r.get("date") or "")[:10]]
        p = date_parts(r.get("date"))
        if p:
            parts.append(" ".join(str(x) for x in p if x))
    return " ".join(parts)


def citation_check(body: str, sources: list[dict], long_quote: int = LONG_QUOTE) -> dict:
    """Checks a draft against the sources chosen for it. Errors must be fixed before the draft can be marked as checked;
    warnings ask for a person's judgement; notes are for information."""
    chosen = {s["n"]: s for s in sources if not s.get("removed")}
    removed = {s["n"] for s in sources if s.get("removed")}
    texts = {n: source_text(s) for n, s in chosen.items()}
    errors, warnings, notes = [], [], []
    used: set[int] = set()
    n_sentences = cited = 0
    first = True
    for section, line in _lines(body):
        exempt = any(section.startswith(x) for x in EXEMPT_SECTIONS)
        # a section whose heading already says so ("On social media (not confirmed)", "Where accounts differ")
        social_said = "social" in section or "not confirmed" in section
        differ_said = "differ" in section or "conflict" in section
        for sentence in sentences(line):
            nums = cited_numbers(sentence)
            bare = MARK.sub("", sentence).strip()
            short = bare[:90] + ("…" if len(bare) > 90 else "")
            headline = first and not re.search(r"[.!?:]$", bare) and len(bare.split()) <= 20
            first = False
            if headline and not nums:
                continue                    # a headline is not counted as a sentence that needs a source
            n_sentences += 1
            for n in nums:
                used.add(n)
                if n in removed:
                    errors.append({"type": "removed_source", "text": f"[{n}] was removed from your sources (in “{short}”)."})
                elif n not in chosen:
                    errors.append({"type": "unknown_source", "text": f"[{n}] is not one of your sources (in “{short}”)."})
            for q in QUOTE.findall(bare):
                if len(q.split()) > long_quote:
                    warnings.append({"type": "long_quote", "text": f"A quote of {len(q.split())} words: quotes from "
                                     f"other people's work should stay short, about {long_quote} words at most (“{q[:50]}…”)."})
            if not nums:
                if exempt or bare.endswith("?"):
                    n_sentences -= 1        # an open question needs no source, so it is not counted
                elif not headline and len(bare.split()) >= 4:
                    warnings.append({"type": "uncited", "text": f"No source given: “{short}”"})
                continue
            cited += 1
            known = [n for n in nums if n in chosen]
            if not known:
                continue
            own = " ".join(texts[n] for n in known)
            for figure in sorted(numbers(bare) - numbers(own, words_too=True)):
                warnings.append({"type": "number", "text": f"The figure {figure} is not in the sources cited (“{short}”)."})
            for q in QUOTE.findall(bare):
                if norm(q).strip() not in norm(own):
                    warnings.append({"type": "quote", "text": f"The quoted words “{q[:60]}” are not in the sources cited."})
            labels = {chosen[n].get("label") for n in known}
            low = " " + norm(bare) + " "
            if labels == {"social_unconfirmed"} and not social_said and not any(h in low for h in HEDGES_SOCIAL):
                warnings.append({"type": "unconfirmed", "text": f"Only social media posts back this; say it is not "
                                 f"confirmed (“{short}”)."})
            if "conflicting" in labels and not differ_said and not any(h in low for h in HEDGES_CONFLICT):
                warnings.append({"type": "conflicting", "text": f"The sources for this disagree; set the accounts side by "
                                 f"side rather than stating one (“{short}”)."})
            if labels == {"single_source"}:
                authors = {norm(r.get("author") or "") for n in known for r in chosen[n].get("refs") or [] if r.get("author")}
                if not any(a and a in low for a in authors) and not any(h in low for h in ATTRIBUTION):
                    warnings.append({"type": "attribution", "text": f"Only one source reports this; name it in the "
                                     f"sentence, e.g. “according to …” (“{short}”)."})
    for n in sorted(chosen):
        if n not in used:
            notes.append({"type": "unused", "text": f"Source [{n}] is not cited in the text."})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "notes": notes, "sentences": n_sentences,
            "cited_sentences": cited, "used": sorted(used)}


# -------------------------------------------------------------------- the writing check (rules; a model adds more)

ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "approx.", "mr.", "mrs.", "ms.", "dr.", "st.", "no.", "u.s.", "u.k.")
KEEP_DOUBLED = {"had", "that"}


def writing_rules(body: str, long_sentence: int = LONG_SENTENCE) -> list[dict]:
    """Quick checks that need no model: doubled words, stray spaces, a missing capital, very long sentences.
    Each suggestion carries the exact words and where they start, so the page can put the change in."""
    text = body or ""
    out = []

    def add(kind, start, original, replacement, why):
        out.append({"kind": kind, "offset": start, "original": original, "replacement": replacement, "why": why,
                    "by": "rules"})

    for m in re.finditer(r"\b([A-Za-z']+)(\s+)(\1)\b", text, flags=re.I):
        if m.group(1).lower() not in KEEP_DOUBLED:
            add("repeated word", m.start(), m.group(0), m.group(1), f"“{m.group(1)}” is written twice.")
    for m in re.finditer(r"(?<=\S)( {2,})(?=\S)", text):
        add("spacing", m.start(), m.group(1), " ", "Two or more spaces between words.")
    for m in re.finditer(r"(?<=[A-Za-z0-9\]”\"')])( +)([,.;:!?])(?![\d.])", text):
        add("punctuation", m.start(), m.group(0), m.group(2), "A space before a punctuation mark.")
    for m in re.finditer(r"(?<=[a-z])([,;])(?=[A-Za-z])", text):
        add("punctuation", m.start(), m.group(1), m.group(1) + " ", "No space after the comma or semicolon.")
    for m in re.finditer(r"([.!?])(\s+)([a-z])", text):
        before = text[:m.start() + 1].split()[-1].lower() if text[:m.start() + 1].split() else ""
        if before in ABBREVIATIONS or re.search(r"\d\.$", before):
            continue
        add("capital letter", m.start(3), m.group(3), m.group(3).upper(), "A sentence starts with a small letter.")
    pos = 0
    for line in text.split("\n"):
        for s in sentences(line):
            n = len(MARK.sub("", s).split())
            if n > long_sentence:
                add("long sentence", text.find(s, pos), s[:60], None, f"A long sentence ({n} words): it may read more "
                    "easily as two.")
        pos += len(line) + 1
    return sorted(out, key=lambda s: s["offset"])


def _capitalised(text: str) -> list[str]:
    ws = re.findall(r"[A-Za-zÀ-ÿ'’-]+", text)
    return [w for i, w in enumerate(ws) if i > 0 and w[:1].isupper()]


def keep_suggestion(body: str, s: dict) -> tuple[bool, str]:
    """A model's suggestion is offered only if it changes wording and nothing else: the same citation marks, figures,
    quoted words and names. Returns (keep, reason)."""
    original = str(s.get("original") or "")
    replacement = s.get("replacement")
    if not original or original not in (body or ""):
        return False, "the words were not found in the text"
    if not isinstance(replacement, str) or replacement == original:
        return False, "no change"
    if len(original) > 300 or len(replacement) > 2 * len(original) + 40:
        return False, "too long a change"
    if MARK.findall(original) != MARK.findall(replacement):
        return False, "it would change a citation mark"
    if numbers(original) != numbers(replacement):
        return False, "it would change a figure"
    if any(q not in replacement for q in QUOTE.findall(original)):
        return False, "it would change quoted words"
    if not set(_capitalised(original)) <= set(re.findall(r"[A-Za-zÀ-ÿ'’-]+", replacement)):
        return False, "it would change a name"
    return True, ""


# words people use to talk about their plans, which say nothing about the event itself
PLAN_WORDS = set("""want wants like focus need needs look find give gives think angle story write writing article articles
source sources outlet outlets report reports reported reporting figure figures know question questions point points
thing things way ways make use""".split())


def stem(word: str) -> str:
    """A rough base form, so "offices" meets "office", "damaged" meets "damage" and "casualties" meets "casualty"."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    for end in ("ed", "s"):          # not "ing": "crossing" is not about a cross, nor "timing" about time
        if len(word) > len(end) + 2 and word.endswith(end) and not word.endswith("ss"):
            word = word[: -len(end)]
            break
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


# words in your thoughts that point to a whole group rather than to a topic
CUES = {"conflict": set("""differ differs differed different difference differences conflict conflicting conflicts disagree
disagreement contradict contradicts contradiction discrepancy vary varies""".split()),
        "post": set("""resident residents witness witnesses eyewitness eyewitnesses locals social posts post video videos
footage tiktok youtube instagram facebook reddit""".split())}


def note_words(text: str, leave_out: set[str] = frozenset()) -> set[str]:
    return {stem(w) for w in words(text) if w not in PLAN_WORDS} - leave_out


def matches_notes(notes: str, visible: str, headline: str = "", kind: str = "") -> bool:
    """True when the visible text of something you can cite shares a word with your thoughts. Words in the event's
    headline are left out, because nearly everything about the event shares them; so are words about writing itself
    ("source", "outlet"). A few cue words mark a whole group: "differ" marks the points where outlets differ, and
    "residents" or "witnesses" marks posts. It matches words, not meaning: "death toll" does not meet "people killed"."""
    if kind in CUES and CUES[kind] & set(words(notes)):
        return True
    common = note_words(headline)
    shared = note_words(notes, common) & note_words(visible, common)
    # one short word on its own ("red" without "cross") is too weak
    return len(shared) >= 2 or any(len(w) >= 4 for w in shared)


def today_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")
