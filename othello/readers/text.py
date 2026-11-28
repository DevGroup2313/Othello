"""Text reader: PDF, Word (.docx), plain text and saved web pages, and article
pages fetched on request. No model is needed."""

from __future__ import annotations

import html as html_lib
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import httpx

from ..util import parse_any_datetime, to_iso
from . import ReaderError, ReadResult, clip, first_sentence

MAX_PAGE_BYTES = 5_000_000


def _date(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_iso(value)
    return to_iso(parse_any_datetime(value))


def read_pdf(path: Path) -> ReadResult:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:
        raise ReaderError(f"This PDF could not be read: {exc}") from exc
    text = "\n\n".join(p for p in pages if p)
    meta = reader.metadata
    title = (meta.title if meta else None) or None
    created = None
    if meta:
        try:
            created = _date(meta.creation_date)
        except Exception:  # some PDFs carry malformed dates
            created = None
    details = {"pages": len(pages)}
    if not text:
        details["note"] = ("No text layer was found; this may be a scanned document. Add its pages as pictures "
                           "to have them described.")
    return ReadResult(text=clip(text), title=(title or first_sentence(text)) or None, method="pdf text",
                      published_at=created, details=details)


def read_docx(path: Path) -> ReadResult:
    import docx

    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise ReaderError(f"This Word document could not be read: {exc}") from exc
    parts = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    text = "\n".join(parts)
    props = document.core_properties
    return ReadResult(text=clip(text), title=(props.title or first_sentence(text)) or None, method="docx text",
                      published_at=_date(props.created), details={"paragraphs": len(document.paragraphs)})


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def read_plain(path: Path) -> ReadResult:
    text = _decode(path.read_bytes())
    first = next((line.strip().lstrip("#").strip() for line in text.splitlines() if line.strip()), "")
    return ReadResult(text=clip(text), title=first[:200] or None, method="plain text")


class _TextOnly(HTMLParser):
    """Fallback extractor: visible text, skipping scripts, styles and page furniture."""

    SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.depth = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        if tag == "title":
            self._in_title = False
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.depth:
            self.parts.append(data)


def read_html(content: bytes | str, url: str | None = None) -> ReadResult:
    import trafilatura

    raw = content if isinstance(content, str) else _decode(content)
    text = None
    title = date = None
    try:
        text = trafilatura.extract(raw, url=url, include_comments=False, include_tables=True, output_format="txt",
                                   favor_precision=True)
        meta = trafilatura.extract_metadata(raw)
        if meta is not None:
            title, date = meta.title, meta.date
    except Exception:  # fall back to the simple extractor below
        text = None
    method = "web page (trafilatura)"
    if not text:
        parser = _TextOnly()
        parser.feed(raw)
        text = re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts))
        title = title or html_lib.unescape(parser.title.strip()) or None
        method = "web page (simple)"
    text = (text or "").strip()
    return ReadResult(text=clip(text), title=title or first_sentence(text) or None, method=method,
                      published_at=_date(date), details={"url": url} if url else {})


def fetch_article(url: str, client: httpx.Client) -> ReadResult:
    """Fetch one article page (only when a person asks) and keep only its main text."""
    try:
        response = client.get(url, headers={"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"})
    except httpx.HTTPError as exc:
        raise ReaderError(f"The page could not be fetched: {exc}") from exc
    if response.status_code >= 400:
        raise ReaderError(f"The site answered with HTTP {response.status_code}.")
    kind = response.headers.get("content-type", "")
    if "html" not in kind and "xml" not in kind:
        raise ReaderError(f"The link is not a web page ({kind or 'unknown type'}).")
    if len(response.content) > MAX_PAGE_BYTES:
        raise ReaderError("The page is larger than 5 MB, so it was not read.")
    result = read_html(response.content, url=str(response.url))
    if len(result.text) < 200:
        result.details["note"] = ("Very little text was found. The page may need a subscription or may build its "
                                  "text with scripts.")
    return result


def read_text_file(path: Path) -> ReadResult:
    ext = path.suffix.lower().lstrip(".")
    if ext == "pdf":
        return read_pdf(path)
    if ext == "docx":
        return read_docx(path)
    if ext in ("html", "htm"):
        return read_html(path.read_bytes())
    return read_plain(path)
