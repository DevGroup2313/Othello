"""Packaging facts that must stay consistent as the code changes."""

import json
import re
from pathlib import Path

from othello.engine import CATALOG, DEFAULT_MODELS

ROOT = Path(__file__).parent.parent


def pins(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, _, version = line.partition("==")
            out[name.lower()] = version
    return out


def test_intel_requirements_follow_the_main_list():
    main, intel = pins(ROOT / "requirements.txt"), pins(ROOT / "packaging" / "requirements-macos-intel.txt")
    allowed = {"cryptography", "onnxruntime", "sentencepiece"}
    assert {k: v for k, v in intel.items() if k not in allowed} == {k: v for k, v in main.items() if k not in allowed}


def test_engine_pins_cover_every_build():
    data = json.loads((ROOT / "packaging" / "engine.json").read_text())
    assert set(data["platforms"]) >= {"macos-arm64", "macos-x64", "windows-x64"}
    for pin in data["platforms"].values():
        assert pin["asset"].startswith(f"llama-{data['tag']}-") and re.fullmatch(r"[0-9a-f]{64}", pin["sha256"])


def test_model_downloads_are_pinned_and_checked():
    assert set(DEFAULT_MODELS) == {"qwen3-vl-4b", "qwen3-embedding-0.6b", "whisper-small"}
    for model in CATALOG.values():
        for f in model.files:
            assert re.fullmatch(r"https://huggingface\.co/[\w.-]+/[\w.-]+/resolve/[0-9a-f]{40}/[\w.-]+", f.url), f.url
            assert re.fullmatch(r"[0-9a-f]{64}", f.sha256) and f.size > 0
        if model.projector:
            assert model.projector in {f.name for f in model.files}


def test_engine_keeps_only_the_server_and_its_libraries():
    import sys
    sys.path.insert(0, str(ROOT / "packaging"))
    from get_engine import keep
    assert keep("llama-b1/llama-server") and keep("llama-server.exe") and keep("llama-b1/libllama.1.dylib")
    assert keep("ggml-vulkan.dll") and keep("llama-b1/libllama-server-impl.dylib") and keep("LICENSE")
    assert not keep("llama-b1/llama-cli") and not keep("llama-b1/libllama-cli-impl.dylib") and not keep("llama-bench.exe")
