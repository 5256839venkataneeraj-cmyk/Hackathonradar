"""Step 8: CSV, JSON, and RFC 5545 .ics exporters (standard library only)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dateutil import parser as dateutil_parser

from radar.models import Event, EventsOutput
from radar.normalisation import IST


@dataclass
class IcsStats:
    """Counts emitted while generating output/events.ics."""

    dated_events: int
    deadline_events: int
    total_vevents: int
    skipped_no_start: int


def export_json(result: EventsOutput, path: Path) -> Path:
    """Write EventsOutput to JSON in Addendum G shape."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = result.model_dump(mode="json", exclude_none=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def export_csv(events: list[Event], path: Path) -> Path:
    """Write events to UTF-8 BOM CSV with Event field order and '; '-joined lists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(Event.model_fields.keys())
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for ev in events:
            row = ev.model_dump(mode="json")
            row["themes"] = "; ".join(ev.themes)
            row["sources"] = "; ".join(f"{s.platform}: {s.url}" for s in ev.sources)
            writer.writerow(row)
    return path


def _ics_escape(text: str) -> str:
    """Escape backslashes, semicolons, commas, and newlines per RFC 5545."""
    s = str(text or "").replace("\\", "\\\\")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\n", "\\n")
    s = s.replace(";", "\\;").replace(",", "\\,")
    return s


def _ics_fold_line(line: str) -> str:
    """Fold a single RFC 5545 content line at <= 75 UTF-8 octets."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line

    chunks: list[str] = []
    current = ""
    limit = 75
    for ch in line:
        cand = current + ch
        if len(cand.encode("utf-8")) > limit:
            chunks.append(current)
            current = " " + ch
            limit = 75
        else:
            current = cand
    if current:
        chunks.append(current)
    return "\r\n".join(chunks)


def _stable_uid(prefix: str, ev: Event) -> str:
    seed = ev.event_url if ev.event_url != "not stated" else f"{ev.event_name}|{ev.start_date}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}-{digest}@hackathon-radar.local"


def _parse_ics_temporal(raw: str) -> tuple[bool, date | datetime] | None:
    """Return (is_timed, value) for an ISO date or IST datetime, or None if invalid/'not stated'."""
    if not raw or raw == "not stated":
        return None
    text = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return False, date.fromisoformat(text)
        except ValueError:
            return None
    try:
        dt = dateutil_parser.isoparse(text)
        dt_ist = dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
        return True, dt_ist
    except ValueError:
        return None


def _dtstamp_utc(retrieved_at: str) -> str:
    parsed = _parse_ics_temporal(retrieved_at)
    if parsed and isinstance(parsed[1], datetime):
        utc_dt = parsed[1].astimezone(timezone.utc)
    else:
        utc_dt = datetime.now(timezone.utc)
    return utc_dt.strftime("%Y%m%dT%H%M%SZ")


def _build_vevent_lines(
    *,
    uid: str,
    dtstamp: str,
    summary: str,
    start_val: tuple[bool, date | datetime],
    end_val: tuple[bool, date | datetime] | None,
    description: str,
    location: str | None = None,
    url: str | None = None,
    default_hours: int = 2,
) -> list[str]:
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{dtstamp}",
        f"SUMMARY:{_ics_escape(summary)}",
    ]

    is_timed, start_obj = start_val
    if not is_timed:
        assert isinstance(start_obj, date)
        if end_val is not None:
            end_date = end_val[1].date() if isinstance(end_val[1], datetime) else end_val[1]
        else:
            end_date = start_obj
        if end_date < start_obj:
            end_date = start_obj
        lines.append(f"DTSTART;VALUE=DATE:{start_obj.strftime('%Y%m%d')}")
        lines.append(f"DTEND;VALUE=DATE:{(end_date + timedelta(days=1)).strftime('%Y%m%d')}")
    else:
        assert isinstance(start_obj, datetime)
        if end_val is not None and isinstance(end_val[1], datetime):
            end_dt = end_val[1]
        elif end_val is not None and isinstance(end_val[1], date):
            end_dt = datetime(end_val[1].year, end_val[1].month, end_val[1].day, 23, 59, 0, tzinfo=IST)
        else:
            end_dt = start_obj + timedelta(hours=default_hours)
        if end_dt <= start_obj:
            end_dt = start_obj + timedelta(hours=default_hours)
        lines.append(f"DTSTART;TZID=Asia/Kolkata:{start_obj.strftime('%Y%m%dT%H%M%S')}")
        lines.append(f"DTEND;TZID=Asia/Kolkata:{end_dt.strftime('%Y%m%dT%H%M%S')}")

    lines.append(f"DESCRIPTION:{_ics_escape(description)}")
    if location and location != "not stated":
        lines.append(f"LOCATION:{_ics_escape(location)}")
    if url and url != "not stated":
        lines.append(f"URL:{url}")
    lines.append("END:VEVENT")
    return lines


def export_ics(events: list[Event], path: Path, *, retrieved_at: str = "") -> tuple[Path, IcsStats]:
    """Write valid RFC 5545 iCalendar (.ics) with Asia/Kolkata VTIMEZONE and stable UIDs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    dtstamp = _dtstamp_utc(retrieved_at)

    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Hackathon Radar//VIT//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Hackathon Radar (IST)",
        "X-WR-TIMEZONE:Asia/Kolkata",
        "BEGIN:VTIMEZONE",
        "TZID:Asia/Kolkata",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:+0530",
        "TZOFFSETTO:+0530",
        "TZNAME:IST",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    dated_events = 0
    deadline_events = 0
    skipped_no_start = 0

    for ev in events:
        desc = (
            f"Type: {ev.type} | Mode: {ev.mode} | Organiser: {ev.organiser}\n"
            f"Eligibility ({ev.eligibility_label}): {ev.eligibility_reason}\n"
            f"Prize: {ev.prize_pool} | Fee: {ev.fee}\n"
            f"Link: {ev.registration_url}"
        )
        location = ev.venue if ev.venue != "not stated" else ev.region

        start_parsed = _parse_ics_temporal(ev.start_date)
        if start_parsed is not None:
            end_parsed = _parse_ics_temporal(ev.end_date)
            lines.extend(
                _build_vevent_lines(
                    uid=_stable_uid("event", ev),
                    dtstamp=dtstamp,
                    summary=ev.event_name,
                    start_val=start_parsed,
                    end_val=end_parsed,
                    description=desc,
                    location=location,
                    url=ev.event_url,
                    default_hours=2,
                )
            )
            dated_events += 1
        else:
            skipped_no_start += 1

        deadline_parsed = _parse_ics_temporal(ev.registration_deadline)
        if deadline_parsed is not None:
            lines.extend(
                _build_vevent_lines(
                    uid=_stable_uid("deadline", ev),
                    dtstamp=dtstamp,
                    summary=f"[Deadline] {ev.event_name}",
                    start_val=deadline_parsed,
                    end_val=None,
                    description=f"Registration deadline for {ev.event_name}\nRegister: {ev.registration_url}",
                    url=ev.registration_url,
                    default_hours=1,
                )
            )
            deadline_events += 1

    lines.append("END:VCALENDAR")
    folded = [_ics_fold_line(ln) for ln in lines]
    path.write_bytes(("\r\n".join(folded) + "\r\n").encode("utf-8"))

    stats = IcsStats(
        dated_events=dated_events,
        deadline_events=deadline_events,
        total_vevents=dated_events + deadline_events,
        skipped_no_start=skipped_no_start,
    )
    return path, stats


def export_all(result: EventsOutput, output_dir: Path) -> dict[str, Any]:
    """Write events.json, events.csv, and events.ics into output_dir."""
    json_path = export_json(result, output_dir / "events.json")
    csv_path = export_csv(result.events, output_dir / "events.csv")
    ics_path, ics_stats = export_ics(
        result.events,
        output_dir / "events.ics",
        retrieved_at=result.retrieved_at,
    )
    return {
        "json": json_path,
        "csv": csv_path,
        "ics": ics_path,
        "ics_stats": ics_stats,
    }
