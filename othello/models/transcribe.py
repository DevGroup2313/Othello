"""Speech to text for the video reader.

Local (default): faster-whisper, which runs Whisper models on the CTranslate2
engine (written in C++). The chosen model (for example "small") is downloaded
once from Hugging Face into the Othello data folder; after that it works
offline. In offline mode Othello never downloads it.

API (optional): OpenAI's /v1/audio/transcriptions endpoint. Audio is decoded
locally and sent in WAV pieces of at most 10 minutes each.
"""

from __future__ import annotations

import io
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..netguard import OfflineModeError, make_client
from . import ModelBlocked, ModelError

SAMPLE_RATE = 16000
CHUNK_SECONDS = 600
_cache_dir: Path | None = None
_loaded: dict[str, object] = {}
_load_lock = threading.Lock()


def configure(data_dir: Path) -> None:
    global _cache_dir
    _cache_dir = Path(data_dir) / "models" / "whisper"


def cache_dir() -> Path:
    return _cache_dir or (Path.home() / "OthelloData" / "models" / "whisper")


def local_status() -> dict:
    """Is faster-whisper installed, and which model sizes are already downloaded (so work offline)?"""
    import importlib.util

    if importlib.util.find_spec("faster_whisper") is None:
        return {"available": False, "error": "faster-whisper is not installed.", "models": [], "local": True}
    try:
        from faster_whisper.utils import _MODELS  # not public: model size name -> Hugging Face repository
    except ImportError:
        _MODELS = {size: f"Systran/faster-whisper-{size}" for size in ("tiny", "base", "small", "medium", "large-v3")}

    folder = cache_dir()
    downloaded = []
    for size, repo in _MODELS.items():
        snapshots = folder / ("models--" + repo.replace("/", "--")) / "snapshots"
        if any(snapshots.glob("*/model.bin")) and size not in downloaded:
            downloaded.append(size)
    from ..engine import CATALOG, manager

    for model in CATALOG.values():
        if model.whisper_size and model.whisper_size not in downloaded and manager().is_downloaded(model.id):
            downloaded.append(model.whisper_size)
    return {"available": True, "models": downloaded, "local": True, "folder": str(folder)}


@dataclass
class TranscriptResult:
    text: str
    segments: list[dict] = field(default_factory=list)
    language: str | None = None
    duration: float | None = None
    model: str = ""
    model_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_call_id: int | None = None


class Transcriber:
    name = "base"
    label = "speech model"
    is_local = True

    def transcribe(self, path: str, *, language: str | None = None) -> TranscriptResult:
        raise NotImplementedError

    def close(self) -> None:
        return None


class WhisperLocal(Transcriber):
    name = "whisper_local"
    label = "the local speech model"
    is_local = True

    def __init__(self, model_size: str, *, offline: bool):
        self.model_size = (model_size or "small").strip()
        self.offline = offline

    def _model(self):
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ModelError("The local speech model needs the faster-whisper package. Run the start script again "
                             "to install it.") from exc
        from ..engine import manager

        # A copy downloaded with the built-in models (checked against its fingerprints) comes first.
        own = manager().speech_model_dir(self.model_size)
        with _load_lock:
            if self.model_size not in _loaded:
                folder = cache_dir()
                folder.mkdir(parents=True, exist_ok=True)
                try:
                    if own is not None:
                        _loaded[self.model_size] = WhisperModel(str(own), device="auto", compute_type="int8")
                    else:
                        _loaded[self.model_size] = WhisperModel(self.model_size, device="auto", compute_type="int8",
                                                                download_root=str(folder),
                                                                local_files_only=self.offline)
                except Exception as exc:  # download or load failures come from several libraries
                    if self.offline:
                        raise ModelBlocked(f"The speech model '{self.model_size}' is not downloaded yet and offline "
                                           "mode is on. Turn offline mode off once so Othello can download it.") from exc
                    raise ModelError(f"Could not load the speech model '{self.model_size}': {exc}") from exc
            return _loaded[self.model_size]

    def transcribe(self, path, *, language=None):
        model = self._model()  # first, so a model that cannot be loaded offline stops the stage before decoding
        audio = decode_audio(path)
        try:
            segments, info = model.transcribe(audio, language=language or None, vad_filter=True, beam_size=5)
            parts = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]
        except Exception as exc:
            raise ModelError(f"The speech model could not read this file: {exc}") from exc
        return TranscriptResult(text=" ".join(p["text"] for p in parts if p["text"]).strip(), segments=parts,
                                language=info.language, duration=info.duration,
                                model=self.model_size, model_version=f"faster-whisper {self.model_size}")


def decode_audio(path, sampling_rate: int = SAMPLE_RATE):
    """The sound of a file as mono samples between -1 and 1 (float32), decoded with PyAV.

    faster-whisper has its own decoder, but version 1.2.1 passes PyAV an argument
    (metadata_errors) that PyAV 19 no longer accepts. Othello therefore decodes the
    sound itself and gives faster-whisper the samples, which it accepts directly.
    """
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=sampling_rate)
    chunks = []
    try:
        with av.open(str(path), mode="r") as container:
            if not container.streams.audio:
                raise ModelError("This file has no sound to transcribe.")
            frames = container.decode(container.streams.audio[0])
            while True:
                try:
                    frame = next(frames)
                except StopIteration:
                    break
                except av.error.InvalidDataError:  # a damaged frame is skipped, as faster-whisper does
                    continue
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
            for out in resampler.resample(None):  # flush what the resampler still holds
                chunks.append(out.to_ndarray().reshape(-1))
    except av.error.FFmpegError as exc:
        raise ModelError(f"Could not read the sound in this file: {exc}") from exc
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def _wav_bytes(samples) -> bytes:
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm)
    return buffer.getvalue()


class OpenAITranscriber(Transcriber):
    name = "openai"
    label = "OpenAI speech to text"
    is_local = False
    URL = "https://api.openai.com/v1/audio/transcriptions"

    def __init__(self, model: str, *, api_key: str | None, offline: bool, client: httpx.Client | None = None):
        if not api_key:
            raise ModelBlocked("No OpenAI API key is set. An admin can add one in Settings.")
        self.model = model or "gpt-4o-transcribe"
        self.api_key = api_key
        self.offline = offline
        self._client = client or make_client(offline=offline, timeout=600.0)

    def close(self) -> None:
        self._client.close()

    def transcribe(self, path, *, language=None):
        audio = decode_audio(path)
        texts, segments, tokens_in, tokens_out = [], [], 0, 0
        step = SAMPLE_RATE * CHUNK_SECONDS
        for start in range(0, max(len(audio), 1), step):
            data = {"model": self.model, "response_format": "verbose_json" if self.model == "whisper-1" else "json"}
            if language:
                data["language"] = language
            files = {"file": ("audio.wav", _wav_bytes(audio[start:start + step]), "audio/wav")}
            try:
                response = self._client.post(self.URL, data=data, files=files,
                                             headers={"Authorization": f"Bearer {self.api_key}"})
            except OfflineModeError as exc:
                raise ModelBlocked(str(exc)) from exc
            except httpx.HTTPError as exc:
                raise ModelError(f"Could not reach OpenAI: {exc}") from exc
            if response.status_code >= 400:
                raise ModelError(f"OpenAI answered with HTTP {response.status_code}: {response.text[:300]}")
            payload = response.json()
            texts.append((payload.get("text") or "").strip())
            offset = start / SAMPLE_RATE
            for seg in payload.get("segments") or []:
                segments.append({"start": round(offset + float(seg.get("start", 0)), 2),
                                 "end": round(offset + float(seg.get("end", 0)), 2),
                                 "text": (seg.get("text") or "").strip()})
            usage = payload.get("usage") or {}
            tokens_in += int(usage.get("input_tokens") or 0)
            tokens_out += int(usage.get("output_tokens") or 0)
        return TranscriptResult(text=" ".join(t for t in texts if t), segments=segments, language=language,
                                duration=len(audio) / SAMPLE_RATE, model=self.model, model_version=self.model,
                                input_tokens=tokens_in or None, output_tokens=tokens_out or None)
