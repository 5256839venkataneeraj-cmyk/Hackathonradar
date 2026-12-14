"""Unit tests for radar.input_profile and radar.models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from radar.input_profile import build_request, normalize_mode, resolve_requested_sources
from radar.models import Event


def test_build_request_defaults_match_addendum_f() -> None:
    req = build_request()
    assert req.model_dump(mode="json") == {
        "time_window_days": 60,
        "interests": [],
        "mode": "any",
        "region": None,
        "profile": {"institution": "VIT", "year_of_study": 1, "team_size": 1},
        "sources": None,
    }


def test_normalize_mode_variants() -> None:
    assert normalize_mode("Online") == "online"
    assert normalize_mode("In-person") == "on-site"
    assert normalize_mode("Hybrid") == "hybrid"


def test_negative_days_rejected() -> None:
    with pytest.raises(ValidationError):
        build_request(time_window_days=-5)


def test_resolve_requested_sources_defaults_to_all_configured() -> None:
    req = build_request()
    resolved = resolve_requested_sources(req)
    assert {"luma", "devfolio", "unstop"}.issubset(set(resolved.keys()))
    assert resolved["devfolio"].listing == "fetch"
    assert resolved["unstop"].listing == "agent"


def test_event_coerces_blank_strings_to_not_stated() -> None:
    ev = Event(event_name="Demo", fee="", themes=[])
    assert ev.fee == "not stated"
    assert ev.prize_pool == "not stated"
    assert ev.themes == ["not stated"]
