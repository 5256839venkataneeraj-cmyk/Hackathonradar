"""Unit tests for radar.normalisation (Step 5 exact test cases + idempotence + no lost links)."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from radar.input_profile import BASE_DIR
from radar.models import Event, EventSource
from radar.normalisation import (
    normalise_and_dedup,
    normalise_date_to_ist,
    normalise_mode,
)

IST = ZoneInfo("Asia/Kolkata")


def test_normalise_dates_to_ist() -> None:
    assert normalise_date_to_ist("2026-12-20T10:00:00Z") == "2026-12-20T15:30:00+05:30"
    assert normalise_date_to_ist("2026-12-20T20:00:00-08:00") == "2026-12-21T09:30:00+05:30"
    assert normalise_date_to_ist("20 Dec 2026") == "2026-12-20"
    assert normalise_date_to_ist("Coming soon") == "not stated"
    assert normalise_date_to_ist("TBA") == "not stated"


def test_normalise_relative_dates_from_reference_dt() -> None:
    ref = datetime(2026, 12, 14, 12, 0, 0, tzinfo=IST)
    assert normalise_date_to_ist("Tomorrow, Tuesday 6:30 PM", reference_dt=ref) == "2026-12-15T18:30:00+05:30"
    assert normalise_date_to_ist("6 days left", reference_dt=ref) == "2026-12-20"
    assert normalise_date_to_ist("16/12/26", reference_dt=ref) == "2026-12-16"


def test_normalise_mode_values() -> None:
    assert normalise_mode("Virtual") == "online"
    assert normalise_mode("Online") == "online"
    assert normalise_mode("In-person") == "on-site"
    assert normalise_mode("Offline") == "on-site"
    assert normalise_mode("Hybrid") == "hybrid"


def test_edition_mismatch_not_merged() -> None:
    e1 = Event(
        event_name="Hack The Future 2.0",
        organiser="VIT Tech Club",
        start_date="2026-12-20",
        event_url="https://devfolio.co/htf-2",
        registration_url="https://devfolio.co/htf-2",
        sources=[EventSource(platform="devfolio", url="https://devfolio.co/htf-2")],
    )
    e2 = Event(
        event_name="Hack The Future 3.0",
        organiser="VIT Tech Club",
        start_date="2026-12-20",
        event_url="https://unstop.com/htf-3",
        registration_url="https://unstop.com/htf-3",
        sources=[EventSource(platform="unstop", url="https://unstop.com/htf-3")],
    )
    report = normalise_and_dedup([e1, e2])
    assert report.merged_pairs == 0
    assert report.events_after == 2
    assert report.lost_links == 0
    assert len(report.near_misses) == 1


def test_matching_event_merged_and_keeps_all_links_and_authoritative_url() -> None:
    e1 = Event(
        event_name="HackTheFuture 2026",
        organiser="GDG Vellore",
        start_date="2026-12-20",
        event_url="https://luma.com/htf26",
        registration_url="https://luma.com/htf26",
        sources=[EventSource(platform="luma", url="https://luma.com/htf26")],
    )
    e2 = Event(
        event_name="Hack the Future 2026",
        organiser="GDG Vellore",
        start_date="2026-12-21",
        event_url="https://gdgvellore.org/htf26",
        registration_url="https://gdgvellore.org/htf26",
        sources=[EventSource(platform="unstop", url="https://unstop.com/htf26")],
    )
    report = normalise_and_dedup([e1, e2])
    assert report.events_before == 2
    assert report.merged_pairs == 1
    assert report.events_after == 1
    assert report.lost_links == 0
    merged = report.events[0]
    assert merged.event_url == "https://gdgvellore.org/htf26"
    assert len(merged.sources) == 2


def test_normalisation_is_idempotent_on_real_saved_output() -> None:
    events_file = BASE_DIR / "output" / "events.json"
    if not events_file.exists():
        return
    raw = json.loads(events_file.read_text(encoding="utf-8"))
    events = [Event.model_validate(item) for item in raw.get("events", [])]
    first = normalise_and_dedup(events)
    second = normalise_and_dedup(first.events)
    assert second.merged_pairs == 0
    assert [e.model_dump(mode="json") for e in first.events] == [
        e.model_dump(mode="json") for e in second.events
    ]
    assert first.lost_links == 0
