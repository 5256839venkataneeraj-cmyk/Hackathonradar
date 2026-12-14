"""Unit tests for radar.verification (Step 7 exact cases + clock test)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from radar.models import Event
from radar.verification import verify_events

IST = ZoneInfo("Asia/Kolkata")


class _StubFetchClient:
    def __init__(self, *, text: str = "", error_code: str | None = None) -> None:
        self.text = text
        self.error_code = error_code
        self.calls: list[dict] = []

    def fetch(self, urls, **kwargs):
        self.calls.append({"urls": urls, **kwargs})
        if self.error_code:
            return (
                {"results": [], "errors": [{"url": u, "error": self.error_code} for u in urls]},
                "2026-12-14T15:00:00+05:30",
            )
        return (
            {"results": [{"url": u, "final_url": u, "text": self.text} for u in urls], "errors": []},
            "2026-12-14T15:00:00+05:30",
        )


def test_fetch_error_codes_map_to_unverified_and_false() -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=IST)
    codes = [
        "page_not_found",
        "bot_blocked",
        "login_required",
        "timeout",
        "target_unreachable",
        "proxy_error",
        "target_http_error",
        "empty_content",
    ]
    for code in codes:
        client = _StubFetchClient(error_code=code)
        ev = Event(
            event_name="Demo",
            start_date="2026-12-20",
            registration_url="https://example.com/reg",
        )
        out, rows = verify_events([ev], client, now=now)
        assert out[0].status == "unverified"
        assert out[0].link_verified is False
        assert code in rows[0].reason
        assert client.calls[0]["ttl"] == 0
        assert client.calls[0]["bypass_cache"] is True


def test_page_text_signals_and_passed_deadline() -> None:
    now = datetime(2026, 12, 14, 12, 0, tzinfo=IST)

    for text, expected_status in [
        ("Registrations are closed for this event.", "closed"),
        ("Sorry, Sold out!", "closed"),
        ("This event has been cancelled.", "cancelled"),
        ("This hackathon has been postponed to next month.", "unverified"),
        ("Welcome! Register below to join the hackathon.", "open"),
    ]:
        ev = Event(
            event_name="Signal Event",
            start_date="2026-12-20",
            registration_url="https://example.com/reg",
        )
        out, _ = verify_events([ev], _StubFetchClient(text=text), now=now)
        assert out[0].status == expected_status
        assert out[0].link_verified is True
        assert out[0].days_left == 6

    # Deadline one day before `now` -> closed, no fetch needed
    client = _StubFetchClient(text="Open")
    past_ev = Event(
        event_name="Past Deadline",
        registration_deadline="2026-12-13",
        start_date="2026-12-20",
        registration_url="https://example.com/reg",
    )
    out_past, _ = verify_events([past_ev], client, now=now)
    assert out_past[0].status == "closed"
    assert out_past[0].link_verified is False
    assert out_past[0].days_left == -1
    assert client.calls == []


def test_clock_test_2099_closes_all_dated_events() -> None:
    future_now = datetime(2099, 1, 1, 0, 0, tzinfo=IST)
    client = _StubFetchClient(text="Open")
    events = [
        Event(event_name="E1", start_date="2026-12-20", registration_url="https://example.com/1"),
        Event(event_name="E2", end_date="2027-01-10", registration_url="https://example.com/2"),
        Event(event_name="E3", registration_deadline="2026-12-25", registration_url="https://example.com/3"),
    ]
    out, _ = verify_events(events, client, now=future_now)
    assert all(ev.status == "closed" for ev in out)
    assert client.calls == []
