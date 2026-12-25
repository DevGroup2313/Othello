"""Each stage's own settings: what they are, the tested values they start at, and the range an admin may choose.

The host keeps the values (Settings, admins only) and a stage asks the host's gateway for its own when it starts a
piece of work, so a change applies from the next piece of work without a restart. If the gateway cannot be reached,
the stage uses the tested values below, and its record says which values it used.
"""

from __future__ import annotations

PLATFORM_NAMES = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook",
                  "reddit": "Reddit"}
EXPORT_NAMES = {"md": "Markdown", "txt": "Plain text", "html": "Web page"}

STAGE_SETTINGS: dict[str, dict[str, dict]] = {
    "stage1": {
        # the values Stage 1 was tested with (v2/eval/RESULTS.md and the Stage 1 tests)
        "extra_sources": {"kind": "int", "default": 4, "min": 0, "max": 12, "label": "Extra sources read per event",
                          "note": "Each one costs a model call. Every source found is still listed."},
        "found_per_query": {"kind": "int", "default": 50, "min": 10, "max": 100, "label": "Reports asked per search",
                            "note": "How many reports Clavis's news search is asked for, for each search."},
        "overlap_hours": {"kind": "int", "default": 72, "min": 12, "max": 168, "label": "Match reports within",
                          "unit": "hours", "note": "Two headlines further apart in time than this are never joined."},
        "overlap_percent": {"kind": "int", "default": 30, "min": 10, "max": 90, "label": "How alike two headlines must be",
                            "unit": "%", "note": "Lower joins more reports into one event; higher splits them."},
    },
    "stage2": {
        "platforms": {"kind": "list", "default": list(PLATFORM_NAMES), "choices": PLATFORM_NAMES,
                      "label": "Platforms switched on",
                      "note": "X, TikTok and YouTube open in Social Sources; the others open in their own research window. "
                              "A post from any site can still be added by hand with its link."},
        "embed": {"kind": "bool", "default": True, "label": "Ask the free embed address when a post is saved",
                  "note": "One request to X, TikTok or YouTube for each saved post, without a key or a charge. It fills in the author and title "
                          "on YouTube, and the date and words on X. Turned off, the person types what is missing."},
    },
    "stage3": {
        "writers_pick": {"kind": "bool", "default": True, "label": "Writers may pick another model in step 3",
                         "note": "Turned off, step 3 always uses the model chosen here."},
        "long_sentence": {"kind": "int", "default": 35, "min": 15, "max": 80, "label": "Mark sentences longer than",
                          "unit": "words"},
        "long_quote": {"kind": "int", "default": 25, "min": 10, "max": 60, "label": "Warn about quotes longer than",
                       "unit": "words", "note": "Quotes from other people's work stay short."},
        "export_format": {"kind": "choice", "default": "md", "choices": EXPORT_NAMES, "label": "First export format",
                          "note": "Shown first in step 5. The other formats stay available."},
    },
}


def defaults(stage: str) -> dict:
    return {k: (list(v["default"]) if isinstance(v["default"], list) else v["default"])
            for k, v in STAGE_SETTINGS.get(stage, {}).items()}


def merged(stage: str, saved: dict | None) -> dict:
    """The tested values, with any saved value that is still allowed put in their place."""
    out = defaults(stage)
    for key, value in (saved or {}).items():
        if key in out:
            try:
                out[key] = clean_one(stage, key, value)
            except ValueError:
                pass   # a value from an older Othello that is no longer allowed: the tested value stays
    return out


def clean_one(stage: str, key: str, value):
    spec = STAGE_SETTINGS[stage][key]
    kind, label = spec["kind"], spec["label"]
    if kind == "int":
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"“{label}” must be a whole number.") from None
        if not spec["min"] <= n <= spec["max"]:
            unit = " " + spec["unit"] if spec.get("unit") and spec["unit"] != "%" else spec.get("unit", "")
            raise ValueError(f"“{label}” must be from {spec['min']} to {spec['max']}{unit}.")
        return n
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"“{label}” must be on or off.")
        return value
    if kind == "choice":
        if value not in spec["choices"]:
            raise ValueError(f"“{label}” must be one of: {', '.join(spec['choices'].values())}.")
        return value
    if kind == "list":
        if not isinstance(value, list) or any(v not in spec["choices"] for v in value):
            raise ValueError(f"“{label}”: choose from {', '.join(spec['choices'].values())}.")
        if not value:
            raise ValueError(f"“{label}”: choose at least one.")
        return [k for k in spec["choices"] if k in value]   # always in the same order
    raise ValueError(f"unknown setting {key}")


def clean(stage: str, values: dict) -> dict:
    """An admin's values for one stage, checked. Unknown names are refused, so a typing mistake is not lost quietly."""
    if stage not in STAGE_SETTINGS:
        raise ValueError(f"There is no stage “{stage}”.")
    unknown = [k for k in values if k not in STAGE_SETTINGS[stage]]
    if unknown:
        raise ValueError(f"{stage} has no setting {', '.join(unknown)}.")
    return {k: clean_one(stage, k, v) for k, v in values.items()}


def read(models, stage: str) -> dict:
    """A stage's own settings, from the host's gateway; the tested values if the gateway cannot be asked."""
    try:
        got = models.settings()
    except Exception:
        got = None
    out = merged(stage, got if isinstance(got, dict) else None)
    out["_from"] = "Settings" if isinstance(got, dict) else "the tested values (Settings could not be read)"
    return out
