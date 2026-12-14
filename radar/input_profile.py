"""Input validation, config loading, and request normalisation (Addendum F & K)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from radar.models import Profile, RadarRequest, RequestMode, SourceConfig

BASE_DIR = Path(__file__).resolve().parent.parent


def load_settings() -> dict[str, Any]:
    """Load runtime limits and timeouts from config/settings.json."""
    path = BASE_DIR / "config" / "settings.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_sources() -> dict[str, SourceConfig]:
    """Load configured sources from config/sources.json (name, url, listing, optional goal)."""
    path = BASE_DIR / "config" / "sources.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        configs = [SourceConfig.model_validate(item) for item in raw]
        return {cfg.name: cfg for cfg in configs if cfg.url}
    if isinstance(raw, dict):
        # Fallback if a dict mapping is passed
        out: dict[str, SourceConfig] = {}
        for name, val in raw.items():
            if isinstance(val, dict):
                cfg = SourceConfig.model_validate({"name": name, **val})
            else:
                cfg = SourceConfig(name=str(name), url=str(val), listing="agent", goal=f"{name}.txt")
            if cfg.url:
                out[cfg.name] = cfg
        return out
    raise ValueError("config/sources.json must be a JSON array of source objects.")


def normalize_mode(raw_mode: str | None) -> RequestMode:
    """Normalize user mode input into one of any/online/hybrid/on-site."""
    if not raw_mode:
        return "any"
    cleaned = raw_mode.strip().lower()
    if cleaned in {"in-person", "in person", "offline", "onsite", "on-site"}:
        return "on-site"
    if cleaned in {"online", "virtual", "remote"}:
        return "online"
    if cleaned == "hybrid":
        return "hybrid"
    return "any"


def build_request(
    *,
    time_window_days: int = 60,
    interests: list[str] | str | None = None,
    mode: str | None = "any",
    region: str | None = None,
    institution: str = "VIT",
    year_of_study: int = 1,
    team_size: int = 1,
    sources: list[str] | str | None = None,
) -> RadarRequest:
    """Validate and normalize CLI or API inputs into a RadarRequest."""
    if isinstance(interests, str):
        parsed_interests = [tag.strip() for tag in interests.split(",") if tag.strip()]
    elif isinstance(interests, list):
        parsed_interests = [str(tag).strip() for tag in interests if str(tag).strip()]
    else:
        parsed_interests = []

    if isinstance(sources, str):
        parsed_sources: list[str] | None = [s.strip().lower() for s in sources.split(",") if s.strip()]
    elif isinstance(sources, list):
        parsed_sources = [str(s).strip().lower() for s in sources if str(s).strip()]
    else:
        parsed_sources = None

    if parsed_sources is not None and len(parsed_sources) == 0:
        parsed_sources = None

    cleaned_region = region.strip() if isinstance(region, str) and region.strip() else None
    cleaned_inst = institution.strip() if isinstance(institution, str) and institution.strip() else "VIT"

    return RadarRequest(
        time_window_days=time_window_days,
        interests=parsed_interests,
        mode=normalize_mode(mode),
        region=cleaned_region,
        profile=Profile(
            institution=cleaned_inst,
            year_of_study=year_of_study,
            team_size=team_size,
        ),
        sources=parsed_sources,
    )


def resolve_requested_sources(request: RadarRequest) -> dict[str, SourceConfig]:
    """Return {source_name: SourceConfig} for the requested sources (all configured if None)."""
    all_sources = load_sources()
    if request.sources is None:
        return all_sources
    resolved: dict[str, SourceConfig] = {}
    for name in request.sources:
        if name not in all_sources:
            raise ValueError(
                f"Unknown source '{name}'. Configured sources: {', '.join(all_sources.keys())}"
            )
        resolved[name] = all_sources[name]
    return resolved
