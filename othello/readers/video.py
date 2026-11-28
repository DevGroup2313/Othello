"""Video reader: a speech model turns what is said into a timed transcript, and
the vision model describes a few frames spread through the video. Audio files
(mp3, m4a, wav, ogg, flac) get the transcript only. Decoding uses PyAV, which
includes FFmpeg, so nothing else needs installing."""

from __future__ import annotations

from pathlib import Path

from ..util import parse_any_datetime, to_iso
from . import ReaderError, ReadResult, clip, first_sentence
from .picture import PROMPT as PICTURE_PROMPT
from .picture import to_jpeg

FRAME_PROMPT = PICTURE_PROMPT + " This is a still frame from a video."


def stamp(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def probe(path: Path) -> dict:
    import av

    try:
        with av.open(str(path)) as container:
            duration = (container.duration / av.time_base) if container.duration else None
            created = container.metadata.get("creation_time") if container.metadata else None
            return {"duration": duration, "has_video": bool(container.streams.video),
                    "has_audio": bool(container.streams.audio),
                    "created_at": to_iso(parse_any_datetime(created)) if created else None}
    except Exception as exc:
        raise ReaderError(f"This video or audio file could not be opened: {exc}") from exc


def frames(path: Path, count: int, duration: float | None) -> list[tuple[float, bytes]]:
    """Up to `count` JPEG frames spread evenly through the video (skipping the very start and end)."""
    import av

    if count <= 0:
        return []
    out: list[tuple[float, bytes]] = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        total = duration or 0.0
        targets = [total * (i + 1) / (count + 1) for i in range(count)] if total else [0.0]
        for target in targets:
            try:
                container.seek(int(target / stream.time_base), stream=stream)
                for frame in container.decode(stream):
                    out.append((float(frame.time or target), to_jpeg(frame.to_image())))
                    break
            except Exception:  # a frame that cannot be decoded is skipped
                continue
    return out


def read_video(path: Path, *, service, settings: dict, language: str) -> ReadResult:
    info = probe(path)
    limit = int(settings["readers"]["video"]["max_minutes"])
    if info["duration"] and info["duration"] > limit * 60:
        raise ReaderError(f"The file is {info['duration'] / 60:.0f} minutes long, more than the profile's limit of "
                          f"{limit} minutes.")
    models = settings["models"]
    details: dict = {"duration_seconds": round(info["duration"], 1) if info["duration"] else None}
    calls: list[int] = []
    sections: list[str] = []
    transcript_text, spoken_language = "", None
    if info["has_audio"] and models["transcribe"].get("provider") not in (None, "", "none"):
        result = service.transcribe(models["transcribe"], str(path))
        transcript_text, spoken_language = result.text, result.language
        if result.model_call_id:
            calls.append(result.model_call_id)
        lines = [f"[{stamp(s['start'])}] {s['text']}" for s in result.segments if s.get("text")]
        if lines or transcript_text:
            sections.append("Transcript:\n" + ("\n".join(lines) if lines else transcript_text))
        details["transcript_language"] = spoken_language
        details["segments"] = len(result.segments)
        details["transcript_plain"] = transcript_text[:20000]
    described = []
    wanted = int(settings["readers"]["video"]["frames"])
    if info["has_video"] and wanted and models["vision"].get("provider") not in (None, "", "none"):
        from ..languages import language_name

        prompt = FRAME_PROMPT.format(language=language_name(language))
        for when, jpeg in frames(path, wanted, info["duration"]):
            answer = service.vision(models["vision"], prompt=prompt, images=[jpeg], max_tokens=600)
            if answer.model_call_id:
                calls.append(answer.model_call_id)
            described.append(f"[{stamp(when)}] {answer.text.strip()}")
        if described:
            sections.append("What the video shows:\n" + "\n".join(described))
        details["frames_described"] = len(described)
    if not sections:
        raise ReaderError("Nothing could be read: the file has no speech the model recognised and no frames were "
                          "described.")
    title = first_sentence(transcript_text) or (first_sentence(described[0].split("] ", 1)[-1]) if described else "")
    method = []
    if transcript_text:
        method.append(f"speech:{models['transcribe']['provider']}/{models['transcribe']['model']}")
    if described:
        method.append(f"vision:{models['vision']['provider']}/{models['vision']['model']}")
    return ReadResult(text=clip("\n\n".join(sections)), title=title or None, language=spoken_language,
                      method=" + ".join(method), published_at=info["created_at"], details=details,
                      model_call_ids=calls)


def video_facts(path: Path) -> dict:
    info = probe(path)
    return {"duration_seconds": round(info["duration"], 1) if info["duration"] else None,
            "created_at": info["created_at"], "has_audio": info["has_audio"], "has_video": info["has_video"]}
