"""Tests for scripts/check_acceptance.py using real saved TinyFish responses (no synthetic event lists)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from radar.eligibility_ranking import evaluate_and_rank
from radar.extraction import parse_agent_cards, parse_luma_detail_page
from radar.input_profile import BASE_DIR, build_request
from radar.models import Event, EventsOutput
from radar.normalisation import IST, normalise_and_dedup
from scripts.check_acceptance import (
    check_eligibility_and_no_expired_open,
    check_event_volume_and_sources,
    check_no_hardcoded_events,
    check_sample_links_consistent,
    check_two_profiles,
)


def _load_recorded_luma_events() -> list[Event]:
    recorded = BASE_DIR / "tests" / "recorded" / "luma_live_latest.json"
    payload = json.loads(recorded.read_text(encoding="utf-8"))
    runs = payload.get("agent_raw_runs") or []
    cards = parse_agent_cards(runs[0]["result"])
    raw_events = [
        parse_luma_detail_page(
            detail_page={"url": card.event_url, "text": ""},
            card=card,
            retrieved_at="2026-12-14T12:00:00+05:30",
        )
        for card in cards
    ]
    norm = normalise_and_dedup(raw_events)
    req = build_request(interests=["ai/ml"])
    ranked, _ = evaluate_and_rank(norm.events, req)
    return ranked


def test_acceptance_helpers_on_recorded_tinyfish_events() -> None:
    events = _load_recorded_luma_events()
    assert len(events) >= 2

    out_with_explanation = EventsOutput(
        retrieved_at="2026-12-14T12:00:00+05:30",
        request={},
        total_events=len(events),
        sources_used=["luma"],
        events=events,
        explanation="Only 1 source recorded in fixture.",
    )
    assert check_event_volume_and_sources(out_with_explanation).passed is True

    link_res, _ = check_sample_links_consistent(events, live=False)
    assert link_res.passed is True

    two_prof = check_two_profiles(events)
    assert two_prof.passed is True

    elig_res = check_eligibility_and_no_expired_open(
        events, now_ist=datetime(2026, 12, 14, 12, 0, tzinfo=IST)
    )
    assert elig_res.passed is True

    assert check_no_hardcoded_events(BASE_DIR).passed is True
