"""Fallback model catalog loader (`providers/models.yaml`) for runtime discovery fallback (C3.1)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_CATALOG_PATH = Path(__file__).resolve().with_name("models.yaml")


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    raw = yaml.safe_load(_CATALOG_PATH.read_text(encoding="utf-8")) or {}
    return raw.get("providers") or {} if isinstance(raw, dict) else {}


def fallback_models(provider_id: str) -> list[str]:
    entry = load_catalog().get(provider_id) or {}
    models = entry.get("fallback_order") or []
    return [str(m) for m in models if isinstance(m, str) and m.strip()]


def first_fallback(provider_id: str) -> str | None:
    models = fallback_models(provider_id)
    return models[0] if models else None


def provider_capabilities(provider_id: str) -> dict[str, Any]:
    entry = load_catalog().get(provider_id) or {}
    caps = entry.get("capabilities") or {}
    return dict(caps) if isinstance(caps, dict) else {}
