"""Picture reader: a vision model describes the picture and copies visible text,
or a person writes the description (manual mode). Pictures are shrunk to at
most 1280 pixels on the longest side before they are sent to a model."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

from ..languages import language_name
from ..util import to_iso
from . import ReaderError, ReadResult, first_sentence

MAX_SIDE = 1280
_heif_registered = False

PROMPT = (
    "Describe this picture for a news researcher, in {language}. Start with one short sentence that sums it up. "
    "Then say what is shown: the scene, objects, activity and any damage. Copy any visible text exactly, in its "
    "original language. Note clues to the place or the time. Do not name or identify people, and do not guess "
    "anything that is not visible."
)


def _register_heif() -> None:
    global _heif_registered
    if not _heif_registered:
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except ImportError:  # HEIC pictures then fail with a clear message below
            pass
        _heif_registered = True


def open_picture(path: Path):
    from PIL import Image, UnidentifiedImageError

    _register_heif()
    try:
        img = Image.open(path)
        img.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ReaderError(f"This picture could not be opened: {exc}") from exc
    return img


def taken_at(img) -> str | None:
    """The time the picture was taken, from its EXIF data, if present (treated as UTC)."""
    from PIL import ExifTags

    try:
        value = img.getexif().get_ifd(ExifTags.IFD.Exif).get(ExifTags.Base.DateTimeOriginal.value)
    except Exception:
        return None
    if not value:
        return None
    try:
        return to_iso(datetime.strptime(str(value).strip(), "%Y:%m:%d %H:%M:%S").replace(tzinfo=timezone.utc))
    except ValueError:
        return None


def to_jpeg(img, max_side: int = MAX_SIDE, quality: int = 85) -> bytes:
    copy = img.convert("RGB")
    copy.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    copy.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def describe(service, spec: dict, jpeg: bytes, language: str) -> tuple[str, int | None]:
    result = service.vision(spec, prompt=PROMPT.format(language=language_name(language)), images=[jpeg],
                            max_tokens=1200)
    text = result.text.strip()
    if not text:
        raise ReaderError("The vision model returned no description.")
    return text, result.model_call_id


def read_picture(path: Path, *, service, spec: dict, language: str) -> ReadResult:
    img = open_picture(path)
    details = {"width": img.width, "height": img.height}
    when = taken_at(img)
    text, call_id = describe(service, spec, to_jpeg(img), language)
    return ReadResult(text=text, title=first_sentence(text) or None, language=language,
                      method=f"vision:{spec['provider']}/{spec['model']}", published_at=when, details=details,
                      model_call_ids=[call_id] if call_id else [])


def picture_facts(path: Path) -> dict:
    """Size and date only, for pictures a person describes by hand."""
    img = open_picture(path)
    return {"width": img.width, "height": img.height, "taken_at": taken_at(img)}
