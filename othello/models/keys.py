"""API keys for the frontier model providers (plan item M2).

Keys never live in the code or the database. They are read from environment
variables, which can be set in a `.env` file inside the Othello data folder
(see README). Only whether a key is present is ever shown in the interface.
"""

from __future__ import annotations

import os

KEY_VARIABLES = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "openai_compat": ("OTHELLO_OPENAI_COMPAT_API_KEY",),
}


def get_api_key(provider: str) -> str | None:
    for name in KEY_VARIABLES.get(provider, ()):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def key_status() -> dict:
    return {provider: {"configured": get_api_key(provider) is not None, "variables": list(names)}
            for provider, names in KEY_VARIABLES.items()}
