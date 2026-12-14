"""Unit tests for radar.extraction (Step 3 failure reasons, validator, and parsers)."""

from __future__ import annotations

import json

from radar.extraction import (
    ListingCard,
    extract_source,
    parse_agent_cards,
    parse_devfolio_detail_page,
    parse_devfolio_listing,
    parse_luma_detail_page,
    parse_unstop_detail_page,
    plain_failure_reason,
)
from radar.input_profile import BASE_DIR
from radar.models import SourceConfig
from radar.tinyfish_client import TinyFishClient


def test_plain_failure_reason_exact_mappings() -> None:
    assert plain_failure_reason("bot_blocked") == "blocked by bot protection"
    assert plain_failure_reason("login_required") == "needs a login (not attempted)"
    assert plain_failure_reason("empty_content") == "page loaded but showed no readable text"
    assert plain_failure_reason("page_not_found") == "page not found"
    assert plain_failure_reason("timeout") == "timed out"
    assert plain_failure_reason("target_unreachable") == "site could not be reached"
    assert plain_failure_reason("target_http_error") == "site returned an error"
    assert plain_failure_reason("proxy_error") == "network or proxy error"
    assert plain_failure_reason("429") == "rate limited"
    assert plain_failure_reason("empty_agent_result") == "agent finished but found no events"
    assert plain_failure_reason("no_events_found") == "page loaded but no events were found"
    assert plain_failure_reason("invalid_url") == "invalid URL"
    assert plain_failure_reason("content_too_large") == "page was too large to fetch"


def test_fetch_listing_with_no_events_uses_no_events_found() -> None:
    class _EmptyFetchClient:
        def fetch(self, urls, **kwargs):
            return {"results": [{"url": urls[0], "text": "Plain header with no event links"}], "errors": []}, "2026-12-14T14:00:00+05:30"

    src = SourceConfig(name="plain", url="https://example.com/events", listing="fetch")
    events, failed = extract_source(_EmptyFetchClient(), source=src, settings={"max_cards": 10})
    assert events == []
    assert failed is not None
    assert failed.code == "no_events_found"
    assert failed.reason == "page loaded but no events were found"


def test_agent_result_validator_rejects_failures_and_accepts_named_event() -> None:
    assert TinyFishClient.validate_agent_result("captcha")[0] is False
    assert TinyFishClient.validate_agent_result([{"event_name": "Access Denied"}])[0] is False
    assert TinyFishClient.validate_agent_result({"error": "blocked"})[0] is False
    assert TinyFishClient.validate_agent_result([])[0] is False
    assert TinyFishClient.validate_agent_result({"events": []})[0] is False

    ok, _ = TinyFishClient.validate_agent_result(
        [{"event_name": "Sample Hackathon", "event_url": "https://example.com/h"}]
    )
    assert ok is True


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
    assert event.fee == "not stated"
    assert event.prize_pool == "not stated"
    assert event.eligibility_text == "Approval Required (subject to host approval)"


def test_parse_devfolio_listing_and_detail_page() -> None:
    listing_page = {
        "text": "## Open\n\n### DemoHack\n\nHackathon\n\nTheme\n\nAI\n\nOnline\n\nStarts 20/12/26\n\n## Past\n\n### OldHack\n\nEnded\n",
        "links": [
            "https://demohack.devfolio.co/",
            "https://oldhack.devfolio.co/",
            "https://guide.devfolio.co",
        ],
    }
    cards = parse_devfolio_listing(listing_page)
    assert len(cards) == 1
    assert cards[0].event_name == "DemoHack"
    assert cards[0].event_url == "https://demohack.devfolio.co/"

    detail = {
        "url": "https://demohack.devfolio.co/",
        "final_url": "https://demohack.devfolio.co/overview",
        "text": "# DemoHack\n* Runs from\nDec 20 - 21, 2026\n* Happening\nOnline\n## Hosted by\nTeam Demo\nTeam size\n1 - 4\nRegistration costs?\nNada.\n",
    }
    ev = parse_devfolio_detail_page(
        detail_page=detail,
        card=cards[0],
        retrieved_at="2026-12-14T12:35:00+05:30",
    )
    assert ev.event_name == "DemoHack"
    assert ev.organiser == "Team Demo"
    assert ev.mode == "online"
    assert ev.team_size == "1 - 4"
    assert ev.fee == "Nada."
    assert ev.sources[0].platform == "devfolio"


def test_parse_unstop_detail_page() -> None:
    card = ListingCard(
        event_name="Demo Unstop",
        date_text="5 days left",
        location_text="Offline",
        event_url="https://unstop.com/hackathons/demo-123",
    )
    detail = {
        "url": "https://unstop.com/hackathons/demo-123",
        "final_url": "https://unstop.com/hackathons/demo-123",
        "text": (
            "# Demo Unstop\n"
            "**Location** Vellore, Tamil Nadu, India\n"
            "**Team Size** 2 - 4 Members\n"
            "**Registration Deadline** 25 Dec 26, 11:59 PM IST\n"
            "Prizes worth **₹ 50,000**\n"
            "## Eligibility\nUndergraduate\nEngineering Students\n"
            "## All that you need to know\n"
            "This opportunity has been listed by VIT Vellore.\n"
        ),
    }
    ev = parse_unstop_detail_page(
        detail_page=detail,
        card=card,
        retrieved_at="2026-12-14T12:35:00+05:30",
    )
    assert ev.event_name == "Demo Unstop"
    assert ev.organiser == "VIT Vellore"
    assert ev.team_size == "2 - 4 Members"
    assert ev.prize_pool == "₹ 50,000"
    assert ev.registration_deadline == "25 Dec 26, 11:59 PM IST"
    assert ev.start_date == "not stated"
    assert "Undergraduate" in ev.eligibility_text
    assert ev.sources[0].platform == "unstop"
