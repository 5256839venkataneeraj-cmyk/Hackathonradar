"""Unit tests for radar.export (Step 8 CSV, JSON, and RFC 5545 .ics)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from radar.export import export_all, export_csv, export_ics
from radar.models import Event, EventSource, EventsOutput


def test_export_csv_bom_quoting_and_semicolon_lists(tmp_path: Path) -> None:
    events = [
        Event(
            event_name='Hack, "Quotes" & More',
            organiser="VIT\nClub",
            prize_pool="₹ 1,50,000",
            themes=["AI", "Web"],
            sources=[
                EventSource(platform="devfolio", url="https://a.devfolio.co/"),
                EventSource(platform="unstop", url="https://unstop.com/a"),
            ],
            event_url="https://a.devfolio.co/",
            registration_url="https://a.devfolio.co/",
        )
    ]
    csv_path = tmp_path / "events.csv"
    export_csv(events, csv_path)

    raw_bytes = csv_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    assert len(rows) == 1
    assert list(rows[0].keys()) == list(Event.model_fields.keys())
    assert rows[0]["event_name"] == 'Hack, "Quotes" & More'
    assert rows[0]["prize_pool"] == "₹ 1,50,000"
    assert rows[0]["themes"] == "AI; Web"
    assert rows[0]["sources"] == "devfolio: https://a.devfolio.co/; unstop: https://unstop.com/a"


def test_export_ics_vtimezone_all_day_timed_folding_and_stable_uids(tmp_path: Path) -> None:
    events = [
        Event(
            event_name="AllDay Hack, Semicolon; Test",
            start_date="2026-12-20",
            end_date="2026-12-22",
            registration_deadline="2026-12-18",
            venue="Vellore, India",
            event_url="https://example.com/allday",
            registration_url="https://example.com/allday",
            retrieved_at="2026-12-14T15:00:00+05:30",
        ),
        Event(
            event_name="Timed Meetup " + ("X" * 80),
            start_date="2026-12-21T18:30:00+05:30",
            registration_deadline="not stated",
            event_url="https://example.com/timed",
            registration_url="https://example.com/timed",
            retrieved_at="2026-12-14T15:00:00+05:30",
        ),
        Event(
            event_name="Undated Hackathon",
            start_date="not stated",
            registration_deadline="2026-12-25",
            event_url="https://example.com/undated",
            registration_url="https://example.com/undated",
            retrieved_at="2026-12-14T15:00:00+05:30",
        ),
    ]

    ics_a = tmp_path / "a.ics"
    ics_b = tmp_path / "b.ics"
    _, stats = export_ics(events, ics_a, retrieved_at="2026-12-14T15:00:00+05:30")
    export_ics(events, ics_b, retrieved_at="2026-12-14T15:00:00+05:30")

    assert stats.dated_events == 2
    assert stats.deadline_events == 2
    assert stats.total_vevents == 4
    assert stats.skipped_no_start == 1

    raw = ics_a.read_bytes().decode("utf-8")
    assert "BEGIN:VTIMEZONE" in raw
    assert "TZID:Asia/Kolkata" in raw
    assert "DTSTART;VALUE=DATE:20261220" in raw
    # Last day Dec 22 -> all-day DTEND is Dec 23
    assert "DTEND;VALUE=DATE:20261223" in raw
    assert "DTSTART;TZID=Asia/Kolkata:20261221T183000" in raw
    assert "SUMMARY:AllDay Hack\\, Semicolon\\; Test" in raw
    assert raw.count("BEGIN:VEVENT") == 4

    # Every line must be <= 75 UTF-8 octets
    for line in raw.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75

    # UIDs are identical across exports
    uids_a = [ln for ln in raw.splitlines() if ln.startswith("UID:")]
    uids_b = [ln for ln in ics_b.read_text(encoding="utf-8").splitlines() if ln.startswith("UID:")]
    assert uids_a == uids_b


def test_export_all_writes_three_files(tmp_path: Path) -> None:
    out = EventsOutput(
        retrieved_at="2026-12-14T15:00:00+05:30",
        request={"time_window_days": 60},
        total_events=1,
        sources_used=["devfolio"],
        events=[Event(event_name="Demo", start_date="2026-12-20", event_url="https://d.devfolio.co/")],
    )
    res = export_all(out, tmp_path)
    assert res["json"].exists()
    assert res["csv"].exists()
    assert res["ics"].exists()
    assert json.loads(res["json"].read_text(encoding="utf-8"))["total_events"] == 1
