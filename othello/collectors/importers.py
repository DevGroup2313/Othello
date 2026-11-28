"""Manual imports: articles and social media posts, from a CSV file or a form.

Imports work offline. Social posts are entered by hand (plan, Stage 4: manual
import) with platform, post link, account handle, time posted, caption and an
optional transcript. Only links and text are stored; videos and images are
never copied.
"""

from __future__ import annotations

import csv
import io

from ..languages import normalize_language
from ..text import clean_headline, is_http_url
from ..util import parse_any_datetime, to_iso

ARTICLE_COLUMNS = {
    "url": ("url", "link", "article_url"),
    "headline": ("headline", "title"),
    "published_at": ("published_at", "published", "date", "pub_date", "publication_time", "time"),
    "outlet": ("outlet", "source", "site", "publisher"),
    "language": ("language", "lang"),
    "author": ("author", "byline"),
    "country": ("country", "region"),
}
SOCIAL_COLUMNS = {
    "platform": ("platform", "network", "site"),
    "post_url": ("post_url", "url", "link"),
    "account_handle": ("account_handle", "handle", "account", "username", "user"),
    "posted_at": ("posted_at", "time_posted", "date", "time", "timestamp", "published_at"),
    "caption": ("caption", "caption_text", "text", "description"),
    "transcript": ("transcript",),
    "language": ("language", "lang"),
    "public_figure": ("public_figure", "is_public_figure", "public"),
}
PLATFORMS = {"tiktok": "tiktok", "x": "x", "twitter": "x", "instagram": "instagram",
             "facebook": "facebook", "youtube": "youtube", "threads": "threads",
             "bluesky": "bluesky", "telegram": "telegram", "other": "other"}
MAX_IMPORT_ROWS = 5000


def _norm_header(name: str) -> str:
    return name.strip().lower().replace(" ", "_").replace("-", "_").lstrip("﻿")


def read_csv(text: str) -> list[dict]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = []
    for row in reader:
        rows.append({_norm_header(k): (v or "").strip() for k, v in row.items() if k})
        if len(rows) > MAX_IMPORT_ROWS:
            raise ValueError(f"A single import is limited to {MAX_IMPORT_ROWS} rows.")
    return rows


def _pick(row: dict, names: tuple[str, ...]) -> str:
    for name in names:
        if row.get(name):
            return row[name]
    return ""


def _yes(value: str) -> bool | None:
    text = (value or "").strip().lower()
    if text in ("yes", "y", "true", "1", "public"):
        return True
    if text in ("no", "n", "false", "0", "private"):
        return False
    return None


def article_record(row: dict) -> dict:
    """Map one form or CSV row to an article record. Raises ValueError with a readable reason."""
    url = _pick(row, ARTICLE_COLUMNS["url"])
    headline = clean_headline(_pick(row, ARTICLE_COLUMNS["headline"]))
    if not is_http_url(url):
        raise ValueError("a web link starting with http:// or https:// is required")
    if not headline:
        raise ValueError("a headline is required")
    published_raw = _pick(row, ARTICLE_COLUMNS["published_at"])
    published = parse_any_datetime(published_raw) if published_raw else None
    if published_raw and published is None:
        raise ValueError(f"could not read the date '{published_raw}'")
    return {
        "url": url,
        "headline": headline,
        "published_at": to_iso(published),
        "time_source": "import" if published else "fetch",
        "language": normalize_language(_pick(row, ARTICLE_COLUMNS["language"])),
        "author": _pick(row, ARTICLE_COLUMNS["author"]) or None,
        "outlet_name": _pick(row, ARTICLE_COLUMNS["outlet"]) or None,
        "country": _pick(row, ARTICLE_COLUMNS["country"]) or None,
    }


def social_record(row: dict) -> dict:
    platform_raw = _pick(row, SOCIAL_COLUMNS["platform"]).strip().lower()
    platform = PLATFORMS.get(platform_raw)
    if platform is None:
        raise ValueError("platform must be one of: " + ", ".join(sorted(set(PLATFORMS.values()))))
    url = _pick(row, SOCIAL_COLUMNS["post_url"])
    if not is_http_url(url):
        raise ValueError("the post link must start with http:// or https://")
    caption = (_pick(row, SOCIAL_COLUMNS["caption"]) or "").strip()
    transcript = (_pick(row, SOCIAL_COLUMNS["transcript"]) or "").strip()
    handle = _pick(row, SOCIAL_COLUMNS["account_handle"]).strip()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    if not caption and not transcript:
        raise ValueError("a caption or a transcript is needed so the post can be matched to events")
    posted_raw = _pick(row, SOCIAL_COLUMNS["posted_at"])
    posted = parse_any_datetime(posted_raw) if posted_raw else None
    if posted_raw and posted is None:
        raise ValueError(f"could not read the time posted '{posted_raw}'")
    text_for_headline = clean_headline(caption or transcript)
    headline = text_for_headline if len(text_for_headline) <= 200 else text_for_headline[:197].rstrip() + "..."
    return {
        "url": url,
        "headline": headline,
        "published_at": to_iso(posted),
        "time_source": "import" if posted else "fetch",
        "language": normalize_language(_pick(row, SOCIAL_COLUMNS["language"])),
        "platform": platform,
        "account_handle": handle or None,
        "caption": caption or None,
        "transcript": transcript or None,
        "account_is_public": _yes(_pick(row, SOCIAL_COLUMNS["public_figure"])),
    }


def parse_rows(rows: list[dict], kind: str) -> tuple[list[dict], list[dict]]:
    """Convert rows to records. Returns (records, errors), with 1-based row numbers in errors."""
    maker = article_record if kind == "article" else social_record
    records, errors = [], []
    for number, row in enumerate(rows, start=1):
        clean = {_norm_header(k): (str(v).strip() if v is not None else "") for k, v in row.items()}
        try:
            records.append(maker(clean))
        except ValueError as exc:
            errors.append({"row": number, "error": str(exc)})
    return records, errors
