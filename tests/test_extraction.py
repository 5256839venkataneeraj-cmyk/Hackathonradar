"""Unit tests for radar.extraction using short literal snippets and real saved TinyFish output."""

from __future__ import annotations

import json
from pathlib import Path

from radar.extraction import ListingCard, parse_agent_cards, parse_luma_detail_page
from radar.input_profile import BASE_DIR


def test_parse_agent_cards_unwraps_tinyfish_dict_and_fenced_json() -> None:
    fenced = '```json\n[{"event_name": "Sample", "event_url": "https://luma.com/abc"}]\n```'
    assert len(parse_agent_cards(fenced)) == 1

    wrapped = {"result": [{"event_name": "Sample", "event_url": "https://luma.com/abc"}]}
    cards = parse_agent_cards(wrapped)
    assert len(cards) == 1
    assert cards[0].event_name == "Sample"


def test_parse_agent_cards_replays_saved_live_luma_response() -> None:
    recorded = BASE_DIR / "tests" / "recorded" / "luma_live_latest.json"
    if not recorded.exists():
        return
    payload = json.loads(recorded.read_text(encoding="utf-8"))
    runs = payload.get("agent_raw_runs") or []
    if not runs:
        return
    cards = parse_agent_cards(runs[0].get("result"))
    assert len(cards) > 0
    assert all(c.event_url.startswith("http") for c in cards)


def test_parse_luma_detail_page_handles_missing_fields_without_inventing() -> None:
    card = ListingCard(
        event_name="Example Workshop",
        date_text="Dec 20, 10:00 AM GMT+5:30",
        location_text="Bengaluru, India",
        organiser="Host Org",
        event_url="https://luma.com/demo1234",
    )
    page = {
        "url": "https://luma.com/demo1234",
        "final_url": "https://luma.com/demo1234",
        "title": "Example Workshop · Luma",
        "description": "Short AI talk.",
        "text": "Presented by\nHost Org\nApproval Required\nBengaluru, India\n",
    }
    event = parse_luma_detail_page(
        detail_page=page,
        card=card,
        retrieved_at="2026-12-14T12:25:00+05:30",
    )
    assert event.event_name == "Example Workshop"
    assert event.organiser == "Host Org"
    assert event.fee == "not stated"
    assert event.prize_pool == "not stated"
    assert event.team_size == "not stated"
    assert event.eligibility_text == "Approval Required (subject to host approval)"
    assert event.days_left == "not stated"
