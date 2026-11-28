"""App-wide settings and per-user profiles (answer C2).

App settings apply to everyone: offline mode, backups, and where the local
model servers are. Profiles are saved pipeline settings. Othello ships
read-only presets (from entirely manual to entirely AI); each user copies a
preset into their own profile and adjusts it.

Every stage has a mode. "auto" means the system does the work; "manual" means
a person does it in the interface. Checkpoints pause an automatic run after a
stage so a person can review and edit before the next stage starts.
"""

from __future__ import annotations

import copy
import sqlite3
from typing import Any

from . import audit
from .db import all_rows, one, tx
from .util import dumps, loads, now_iso


def deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


# ------------------------------------------------------------------ app settings

DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "offline_mode": False,
    "backup": {"enabled": True, "interval_hours": 24, "keep": 14},
    "connections": {
        "ollama_url": "http://127.0.0.1:11434",
        "openai_compat_url": "http://127.0.0.1:8080/v1",
    },
    "rss_feed_limit": 10,
    # Plan item M8 (answer: track and cap). The cap starts at $10 a month; 0 means no cap.
    "spending": {"monthly_cap_usd": 10.0, "block_at_cap": True, "prices": {}},
}


def get_app_setting(conn: sqlite3.Connection, key: str) -> Any:
    if key not in DEFAULT_APP_SETTINGS:
        raise KeyError(key)
    row = one(conn, "SELECT value_json FROM app_settings WHERE key = ?", (key,))
    default = copy.deepcopy(DEFAULT_APP_SETTINGS[key])
    if row is None:
        return default
    value = loads(row["value_json"], default)
    if isinstance(default, dict) and isinstance(value, dict):
        return deep_merge(default, value)
    return value


def all_app_settings(conn: sqlite3.Connection) -> dict:
    return {key: get_app_setting(conn, key) for key in DEFAULT_APP_SETTINGS}


def set_app_setting(conn: sqlite3.Connection, key: str, value: Any, user: dict | None) -> Any:
    clean = _validate_app_setting(key, value)
    with tx(conn):
        old = get_app_setting(conn, key)
        conn.execute(
            "INSERT INTO app_settings (key, value_json, updated_at, updated_by) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,"
            " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
            (key, dumps(clean), now_iso(), user["id"] if user else None),
        )
        audit.record(conn, stage="settings", action="app_setting_changed", user=user,
                     target_type="app_setting", target_id=key, details={"old": old, "new": clean})
    return clean


def is_offline(conn: sqlite3.Connection) -> bool:
    return bool(get_app_setting(conn, "offline_mode"))


def _validate_app_setting(key: str, value: Any) -> Any:
    if key == "offline_mode":
        return bool(value)
    if key == "rss_feed_limit":
        return max(1, min(int(value), 500))
    if key == "backup":
        v = deep_merge(DEFAULT_APP_SETTINGS["backup"], value or {})
        return {
            "enabled": bool(v["enabled"]),
            "interval_hours": max(1, min(int(v["interval_hours"]), 24 * 30)),
            "keep": max(1, min(int(v["keep"]), 365)),
        }
    if key == "connections":
        v = deep_merge(DEFAULT_APP_SETTINGS["connections"], value or {})
        out = {}
        for name in ("ollama_url", "openai_compat_url"):
            url = str(v.get(name) or "").strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                raise ValueError(f"{name} must start with http:// or https://")
            out[name] = url
        return out
    if key == "spending":
        v = deep_merge(DEFAULT_APP_SETTINGS["spending"], value or {})
        prices = {}
        for model_key, pair in (v.get("prices") or {}).items():
            if "/" not in str(model_key) or not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("prices must look like {'provider/model': [input, output]} in $ per 1M tokens")
            prices[str(model_key)] = [max(0.0, float(pair[0])), max(0.0, float(pair[1]))]
        return {"monthly_cap_usd": max(0.0, float(v.get("monthly_cap_usd") if v.get("monthly_cap_usd") is not None else 10.0)),
                "block_at_cap": bool(v.get("block_at_cap", True)), "prices": prices}
    raise KeyError(key)


# ------------------------------------------------------------------ profiles

MODE_CHOICES = {
    "collection": ("auto", "manual"),
    "reading": ("auto", "manual"),
    "dedup": ("auto", "manual"),
    "translation": ("auto", "manual", "off"),
    "entities": ("manual", "auto"),
    "clustering": ("auto", "manual"),
    "social": ("auto", "manual"),
    "drafting": ("ai", "manual"),
}
CHECKPOINT_STAGES = ("collection", "reading", "dedup", "translation", "entities", "clustering", "social")
MODEL_TASKS = ("translate", "entities", "embed", "draft", "vision", "transcribe")
PROVIDERS = ("builtin", "ollama", "openai_compat", "anthropic", "gemini", "openai", "whisper_local", "none")
CHAT_PROVIDERS = ("builtin", "ollama", "openai_compat", "anthropic", "gemini", "openai", "none")
TASK_PROVIDERS = {
    "translate": CHAT_PROVIDERS,
    "entities": CHAT_PROVIDERS,
    "draft": CHAT_PROVIDERS,
    "vision": CHAT_PROVIDERS,
    "embed": ("builtin", "ollama", "openai_compat", "gemini", "openai", "none"),
    "transcribe": ("whisper_local", "openai", "none"),
}
# File types each reader can read. A profile chooses which of them are analysed.
READER_TYPES = {
    "text": ("pdf", "docx", "txt", "md", "html", "htm"),
    "picture": ("jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "bmp", "tif", "tiff"),
    "video": ("mp4", "mov", "m4v", "webm", "mkv", "avi", "mp3", "m4a", "wav", "ogg", "flac"),
}
ARTICLE_PAGE_CHOICES = ("off", "on_request")

DEFAULT_PROFILE_SETTINGS: dict[str, Any] = {
    "working_language": "en",
    "sources": {"use_all": True, "source_ids": []},
    "modes": {
        "collection": "auto",
        "reading": "auto",
        "dedup": "auto",
        "translation": "auto",
        "entities": "manual",
        "clustering": "auto",
        "social": "auto",
        "drafting": "ai",
    },
    "checkpoints": {
        "collection": False,
        "reading": True,
        "dedup": False,
        "translation": False,
        "entities": True,
        "clustering": True,
        "social": True,
    },
    "auto_accept": {"clustering": False, "social": False},
    "models": {
        "translate": {"provider": "builtin", "model": "qwen3-vl-4b"},
        "entities": {"provider": "builtin", "model": "qwen3-vl-4b"},
        "embed": {"provider": "builtin", "model": "qwen3-embedding-0.6b"},
        "draft": {"provider": "builtin", "model": "qwen3-vl-4b"},
        "vision": {"provider": "builtin", "model": "qwen3-vl-4b"},
        "transcribe": {"provider": "whisper_local", "model": "small"},
    },
    "readers": {
        "text": {"enabled": True, "types": ["pdf", "docx", "txt", "md", "html", "htm"], "article_pages": "off"},
        "picture": {"enabled": True, "types": ["jpg", "jpeg", "png", "webp", "heic", "heif"]},
        "video": {"enabled": True, "types": ["mp4", "mov", "m4v", "webm"], "frames": 3, "max_minutes": 60},
    },
    "thresholds": {
        "near_dup_jaccard": 0.6,
        "near_dup_window_days": 7,
        "cluster_window_hours": 48,
        "cluster_min_shared_entities": 1,
        "cluster_min_shared_keywords": 2,
        "cluster_embed_threshold": 0.72,
        "cluster_tfidf_threshold": 0.3,
        "cluster_keyword_df_max": 0.05,
        "social_window_hours": 72,
        "social_top_n": 30,
        "social_min_score": 0.15,
        "social_weight_entities": 0.5,
        "social_weight_words": 0.3,
        "social_weight_time": 0.2,
    },
    "drafting": {
        "target_words": 400,
        "temperature": 0.3,
        "style_notes": "",
        "auto_draft_events": 0,
        "auto_draft_min_items": 3,
    },
}

NUMERIC_LIMITS = {
    "near_dup_jaccard": (0.3, 1.0, float),
    "near_dup_window_days": (1, 60, int),
    "cluster_window_hours": (1, 24 * 30, int),
    "cluster_min_shared_entities": (1, 10, int),
    "cluster_min_shared_keywords": (1, 10, int),
    "cluster_embed_threshold": (0.1, 1.0, float),
    "cluster_tfidf_threshold": (0.05, 1.0, float),
    "cluster_keyword_df_max": (0.005, 1.0, float),
    "social_window_hours": (1, 24 * 30, int),
    "social_top_n": (1, 200, int),
    "social_min_score": (0.0, 1.0, float),
    "social_weight_entities": (0.0, 1.0, float),
    "social_weight_words": (0.0, 1.0, float),
    "social_weight_time": (0.0, 1.0, float),
    "target_words": (50, 3000, int),
    "temperature": (0.0, 1.5, float),
    "auto_draft_events": (0, 50, int),
    "auto_draft_min_items": (1, 50, int),
}


def _preset(changes: dict) -> dict:
    return deep_merge(DEFAULT_PROFILE_SETTINGS, changes)


PRESETS: list[dict] = [
    {
        "key": "assisted_local",
        "name": "Local AI with review checkpoints",
        "description": "Recommended start. The built-in engine's models do the routine work on this "
                       "computer; the run pauses after reading files, entities, clustering and social "
                       "ranking so you can review. Entities are tagged by a person (answer A5). No internet "
                       "needed except to fetch sources and to download the models once.",
        "settings": _preset({}),
    },
    {
        "key": "assisted_ollama",
        "name": "Local AI with Ollama",
        "description": "Like the recommended preset, but the models run in Ollama, which you install and "
                       "fill with models yourself.",
        "settings": _preset({
            "models": {"translate": {"provider": "ollama", "model": "qwen3:8b"},
                       "entities": {"provider": "ollama", "model": "qwen3:4b"},
                       "embed": {"provider": "ollama", "model": "bge-m3"},
                       "draft": {"provider": "ollama", "model": "qwen3:8b"},
                       "vision": {"provider": "ollama", "model": "qwen3-vl:8b"},
                       "transcribe": {"provider": "whisper_local", "model": "small"}},
        }),
    },
    {
        "key": "manual",
        "name": "Entirely manual",
        "description": "A person does every step in the interface: translating, tagging entities, "
                       "grouping events, attaching posts and writing. No model is used.",
        "settings": _preset({
            "modes": {"collection": "manual", "reading": "manual", "dedup": "manual", "translation": "manual",
                      "entities": "manual", "clustering": "manual", "social": "manual",
                      "drafting": "manual"},
            "checkpoints": {k: False for k in CHECKPOINT_STAGES},
            "models": {"translate": {"provider": "none", "model": ""},
                       "entities": {"provider": "none", "model": ""},
                       "embed": {"provider": "none", "model": ""},
                       "draft": {"provider": "none", "model": ""},
                       "vision": {"provider": "none", "model": ""},
                       "transcribe": {"provider": "none", "model": ""}},
        }),
    },
    {
        "key": "full_ai_local",
        "name": "Entirely AI (local models)",
        "description": "Every stage runs automatically with the built-in engine's models, without pauses, and drafts "
                       "the five largest events. The result is still a draft that a person must check "
                       "(answer A1).",
        "settings": _preset({
            "modes": {"entities": "auto"},
            "checkpoints": {k: False for k in CHECKPOINT_STAGES},
            "auto_accept": {"clustering": True, "social": True},
            "drafting": {"auto_draft_events": 5},
        }),
    },
    {
        "key": "frontier_api",
        "name": "AI with frontier model APIs",
        "description": "Like the recommended preset, but translation and drafting use a frontier "
                       "model API and embeddings use an API model. Needs the internet and API keys. "
                       "Check model names against the provider's current documentation.",
        "settings": _preset({
            "models": {"translate": {"provider": "anthropic", "model": "claude-opus-5-5"},
                       "entities": {"provider": "anthropic", "model": "claude-opus-5-5"},
                       "embed": {"provider": "openai", "model": "text-embedding-3-small"},
                       "draft": {"provider": "anthropic", "model": "claude-opus-5-5"},
                       "vision": {"provider": "anthropic", "model": "claude-opus-5-5"},
                       "transcribe": {"provider": "openai", "model": "gpt-4o-transcribe"}},
        }),
    },
]
DEFAULT_PRESET_KEY = "assisted_local"


def validate_profile_settings(raw: dict) -> dict:
    """Keep only known keys, with values inside their allowed ranges."""
    merged = deep_merge(DEFAULT_PROFILE_SETTINGS, raw or {})
    out: dict[str, Any] = {}
    lang = str(merged.get("working_language") or "en").strip().lower()[:12]
    out["working_language"] = lang or "en"
    src = merged.get("sources") or {}
    ids = src.get("source_ids") or []
    out["sources"] = {"use_all": bool(src.get("use_all", True)),
                      "source_ids": sorted({int(i) for i in ids if str(i).isdigit()})}
    out["modes"] = {}
    for stage, choices in MODE_CHOICES.items():
        value = merged["modes"].get(stage)
        if value not in choices:
            raise ValueError(f"mode for {stage} must be one of {', '.join(choices)}")
        out["modes"][stage] = value
    out["checkpoints"] = {stage: bool(merged["checkpoints"].get(stage)) for stage in CHECKPOINT_STAGES}
    out["auto_accept"] = {k: bool(merged["auto_accept"].get(k)) for k in ("clustering", "social")}
    out["models"] = {}
    for task in MODEL_TASKS:
        spec = merged["models"].get(task) or {}
        provider = spec.get("provider") or "none"
        if provider not in TASK_PROVIDERS[task]:
            if task == "embed" and provider == "anthropic":
                raise ValueError("Anthropic does not offer an embeddings API; choose another provider for embeddings")
            raise ValueError(f"{provider} cannot be used for {task}")
        model = str(spec.get("model") or "").strip()[:200]
        if provider != "none" and not model:
            raise ValueError(f"choose a model name for {task}")
        out["models"][task] = {"provider": provider, "model": model}
    out["readers"] = _validate_readers(merged.get("readers") or {})
    out["thresholds"] = {}
    for key in DEFAULT_PROFILE_SETTINGS["thresholds"]:
        out["thresholds"][key] = _number(key, merged["thresholds"].get(key))
    drafting = merged.get("drafting") or {}
    out["drafting"] = {
        "target_words": _number("target_words", drafting.get("target_words")),
        "temperature": _number("temperature", drafting.get("temperature")),
        "style_notes": str(drafting.get("style_notes") or "")[:2000],
        "auto_draft_events": _number("auto_draft_events", drafting.get("auto_draft_events")),
        "auto_draft_min_items": _number("auto_draft_min_items", drafting.get("auto_draft_min_items")),
    }
    return out


def _validate_readers(raw: dict) -> dict:
    out: dict[str, Any] = {}
    for reader, allowed in READER_TYPES.items():
        spec = raw.get(reader) or {}
        wanted = {str(t).strip().lower().lstrip(".") for t in (spec.get("types") or [])}
        unknown = wanted - set(allowed)
        if unknown:
            raise ValueError(f"the {reader} reader cannot read: {', '.join(sorted(unknown))}")
        out[reader] = {"enabled": bool(spec.get("enabled", True)), "types": [t for t in allowed if t in wanted]}
    pages = (raw.get("text") or {}).get("article_pages", "off")
    if pages not in ARTICLE_PAGE_CHOICES:
        raise ValueError("article pages must be off or on_request")
    out["text"]["article_pages"] = pages
    video = raw.get("video") or {}
    try:
        out["video"]["frames"] = max(0, min(8, int(video.get("frames", 3))))
        out["video"]["max_minutes"] = max(1, min(600, int(video.get("max_minutes", 60))))
    except (TypeError, ValueError):
        raise ValueError("video frames and length must be numbers") from None
    return out


def _number(key: str, value: Any):
    low, high, kind = NUMERIC_LIMITS[key]
    try:
        num = kind(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number") from None
    return kind(max(low, min(high, num)))


def ensure_presets(conn: sqlite3.Connection) -> None:
    """Create or refresh the built-in presets so they always match this version of the code."""
    now = now_iso()
    with tx(conn):
        for preset in PRESETS:
            settings_json = dumps(validate_profile_settings(preset["settings"]))
            conn.execute(
                "INSERT INTO profiles (owner_user_id, preset_key, name, description, is_builtin,"
                " settings_json, created_at, updated_at) VALUES (NULL, ?, ?, ?, 1, ?, ?, ?)"
                " ON CONFLICT(preset_key) DO UPDATE SET name = excluded.name,"
                " description = excluded.description, settings_json = excluded.settings_json,"
                " updated_at = excluded.updated_at",
                (preset["key"], preset["name"], preset["description"], settings_json, now, now),
            )


def _profile_out(row: dict | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    data["settings"] = deep_merge(DEFAULT_PROFILE_SETTINGS, loads(data.pop("settings_json"), {}))
    data["is_builtin"] = bool(data["is_builtin"])
    return data


def get_profile(conn: sqlite3.Connection, profile_id: int) -> dict | None:
    return _profile_out(one(conn, "SELECT * FROM profiles WHERE id = ?", (profile_id,)))


def default_profile(conn: sqlite3.Connection) -> dict:
    row = one(conn, "SELECT * FROM profiles WHERE preset_key = ?", (DEFAULT_PRESET_KEY,))
    if row is None:
        ensure_presets(conn)
        row = one(conn, "SELECT * FROM profiles WHERE preset_key = ?", (DEFAULT_PRESET_KEY,))
    return _profile_out(row)  # type: ignore[return-value]


def list_profiles(conn: sqlite3.Connection, user: dict) -> list[dict]:
    rows = all_rows(
        conn,
        "SELECT * FROM profiles WHERE is_builtin = 1 OR owner_user_id = ? ORDER BY is_builtin DESC, name",
        (user["id"],),
    )
    return [_profile_out(r) for r in rows]  # type: ignore[misc]


def active_profile(conn: sqlite3.Connection, user: dict | None) -> dict:
    if user and user.get("active_profile_id"):
        prof = get_profile(conn, user["active_profile_id"])
        if prof and (prof["is_builtin"] or prof["owner_user_id"] == user["id"]):
            return prof
    return default_profile(conn)


def can_use_profile(profile: dict, user: dict) -> bool:
    return profile["is_builtin"] or profile["owner_user_id"] == user["id"]


def create_profile(conn: sqlite3.Connection, user: dict, name: str, base_profile_id: int | None = None,
                   description: str = "") -> dict:
    name = (name or "").strip()[:120]
    if not name:
        raise ValueError("give the profile a name")
    base = get_profile(conn, base_profile_id) if base_profile_id else default_profile(conn)
    if base is None or not can_use_profile(base, user):
        raise ValueError("the profile to copy from was not found")
    settings = validate_profile_settings(base["settings"])
    now = now_iso()
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO profiles (owner_user_id, name, description, is_builtin, settings_json,"
            " created_at, updated_at) VALUES (?, ?, ?, 0, ?, ?, ?)",
            (user["id"], name, description[:500], dumps(settings), now, now),
        )
        pid = int(cur.lastrowid)
        audit.record(conn, stage="settings", action="profile_created", user=user, target_type="profile",
                     target_id=pid, details={"name": name, "copied_from": base["id"]})
    return get_profile(conn, pid)  # type: ignore[return-value]


def update_profile(conn: sqlite3.Connection, user: dict, profile_id: int, *, name: str | None = None,
                   description: str | None = None, settings: dict | None = None) -> dict:
    prof = get_profile(conn, profile_id)
    if prof is None or prof["owner_user_id"] != user["id"]:
        raise PermissionError("you can only edit your own profiles; copy a preset to change it")
    new_settings = validate_profile_settings(settings) if settings is not None else prof["settings"]
    new_name = (name if name is not None else prof["name"]).strip()[:120] or prof["name"]
    new_desc = (description if description is not None else prof["description"])[:500]
    with tx(conn):
        conn.execute(
            "UPDATE profiles SET name = ?, description = ?, settings_json = ?, updated_at = ? WHERE id = ?",
            (new_name, new_desc, dumps(new_settings), now_iso(), profile_id),
        )
        audit.record(conn, stage="settings", action="profile_updated", user=user, target_type="profile",
                     target_id=profile_id,
                     details={"name": new_name, "changes": _diff(prof["settings"], new_settings)})
    return get_profile(conn, profile_id)  # type: ignore[return-value]


def delete_profile(conn: sqlite3.Connection, user: dict, profile_id: int) -> None:
    prof = get_profile(conn, profile_id)
    if prof is None or prof["owner_user_id"] != user["id"]:
        raise PermissionError("you can only delete your own profiles")
    with tx(conn):
        conn.execute("UPDATE users SET active_profile_id = NULL WHERE active_profile_id = ?", (profile_id,))
        conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        audit.record(conn, stage="settings", action="profile_deleted", user=user, target_type="profile",
                     target_id=profile_id, details={"name": prof["name"]})


def set_active_profile(conn: sqlite3.Connection, user: dict, profile_id: int) -> dict:
    prof = get_profile(conn, profile_id)
    if prof is None or not can_use_profile(prof, user):
        raise PermissionError("profile not found")
    with tx(conn):
        conn.execute("UPDATE users SET active_profile_id = ? WHERE id = ?", (profile_id, user["id"]))
        audit.record(conn, stage="settings", action="profile_activated", user=user, target_type="profile",
                     target_id=profile_id, details={"name": prof["name"]})
    return prof


def _diff(old: dict, new: dict, prefix: str = "") -> dict:
    changes = {}
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        path = f"{prefix}{key}"
        if isinstance(a, dict) and isinstance(b, dict):
            changes.update(_diff(a, b, path + "."))
        elif a != b:
            changes[path] = {"old": a, "new": b}
    return changes
