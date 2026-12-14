"""Unit tests for radar.pipeline filtering (--days and --mode)."""

from __future__ import annotations

from datetime import date

from radar.input_profile import build_request
from radar.models import Event
from radar.pipeline import filter_events


def test_filter_events_time_window_and_mode() -> None:
    today = date(2026, 12, 14)
    events = [
        Event(event_name="On Cutoff", start_date="2026-12-21", mode="online"),
        Event(event_name="Past Cutoff", start_date="2026-12-22", mode="online"),
        Event(
            event_name="Ongoing",
            start_date="2026-12-10",
            end_date="2026-12-16",
            mode="online",
        ),
        Event(event_name="Ended", end_date="2026-12-13", mode="online"),
        Event(event_name="Undated", start_date="not stated", end_date="not stated", mode="online"),
        Event(event_name="Hybrid Event", start_date="2026-12-18", mode="hybrid"),
        Event(event_name="Unknown Mode Event", start_date="2026-12-18", mode="not stated"),
    ]

    req_any = build_request(time_window_days=7, mode="any")
    names_any = [e.event_name for e in filter_events(events, req_any, today=today)]
    assert "On Cutoff" in names_any
    assert "Past Cutoff" not in names_any
    assert "Ongoing" in names_any
    assert "Ended" not in names_any
    assert "Undated" in names_any
    assert "Hybrid Event" in names_any
    assert "Unknown Mode Event" in names_any

    req_online = build_request(time_window_days=7, mode="online")
    names_online = [e.event_name for e in filter_events(events, req_online, today=today)]
    assert names_online == ["On Cutoff", "Ongoing", "Undated"]


def test_filter_events_region() -> None:
    today = date(2026, 12, 14)
    events = [
        Event(event_name="BLR Event", start_date="2026-12-18", mode="on-site", venue="Halasuru", region="Bengaluru"),
        Event(event_name="Chennai Event", start_date="2026-12-18", mode="on-site", venue="VIT Chennai", region="not stated"),
        Event(event_name="Online Only", start_date="2026-12-18", mode="online", venue="Online", region="not stated"),
    ]

    blr = [e.event_name for e in filter_events(events, build_request(region="Bangalore"), today=today)]
    assert blr == ["BLR Event"]

    chennai = [e.event_name for e in filter_events(events, build_request(region="Chennai"), today=today)]
    assert chennai == ["Chennai Event"]

