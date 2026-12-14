"""Step 7: live registration link verification (ttl=0, uncached), days_left, and status."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from dateutil import parser as dateutil_parser

from radar.extraction import plain_failure_reason
from radar.models import Event, EventStatus
from radar.normalisation import IST
from radar.tinyfish_client import TinyFishClient, TinyFishClientError

_CANCELLED_RE = re.compile(
    r"\b(?:this\s+event\s+has\s+been\s+cancell?ed|event\s+(?:is|was|has\s+been)\s+cancell?ed|cancell?ed)\b",
    re.IGNORECASE,
)
_CLOSED_RE = re.compile(
    r"\b(?:registrations?\s+(?:are|is|have\s+been)?\s*closed|applications?\s+(?:are|is)?\s*closed|"
    r"registration\s+(?:has\s+)?ended|sold\s+out|no\s+longer\s+accepting|"
    r"isn['’]t\s+taking\s+new\s+registrations|you\s+just\s+missed|"
    r"(?:this\s+)?event\s+has\s+ended|applications?\s+ended)\b",
    re.IGNORECASE,
)
_POSTPONED_RE = re.compile(r"\b(?:postponed|rescheduled)\b", re.IGNORECASE)


@dataclass
class VerificationRow:
    """Terminal-only verification summary row (never added to Event fields)."""

    event_name: str
    status: EventStatus
    link_verified: bool
    reason: str


def _parse_date_or_dt(raw: str, *, end_of_day: bool = False) -> datetime | None:
    if not raw or raw == "not stated":
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
        d = date.fromisoformat(raw.strip())
        if end_of_day:
            return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=IST)
        return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=IST)
    try:
        dt = dateutil_parser.isoparse(raw.strip())
        return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
    except ValueError:
        return None


def _compute_days_left(event: Event, now_ist: datetime) -> int | str:
    target_raw = (
        event.registration_deadline
        if event.registration_deadline != "not stated"
        else event.start_date
    )
    dt = _parse_date_or_dt(target_raw)
    if dt is None:
        return "not stated"
    return (dt.date() - now_ist.date()).days


def _is_date_passed(event: Event, now_ist: datetime) -> tuple[bool, str | None]:
    """Return (True, reason) if registration_deadline or end/start date is earlier than now."""
    dead_dt = _parse_date_or_dt(event.registration_deadline, end_of_day=True)
    if dead_dt is not None and dead_dt < now_ist:
        return True, f"registration deadline passed ({event.registration_deadline})"

    effective_end_raw = event.end_date if event.end_date != "not stated" else event.start_date
    end_dt = _parse_date_or_dt(effective_end_raw, end_of_day=True)
    if end_dt is not None and end_dt < now_ist:
        return True, f"event date passed ({effective_end_raw})"

    return False, None


def classify_fetched_page(text: str) -> tuple[EventStatus, bool, str]:
    """Inspect freshly fetched page text for cancelled/closed/postponed/open signals."""
    if _CANCELLED_RE.search(text):
        return "cancelled", True, "page states event is cancelled"
    if _CLOSED_RE.search(text):
        return "closed", True, "page states registrations closed / sold out"
    if _POSTPONED_RE.search(text):
        return "unverified", True, "page states event is postponed"
    return "open", True, "live page reachable and accepting registrations"


def verify_events(
    events: list[Event],
    client: TinyFishClient | None,
    *,
    now: datetime | None = None,
) -> tuple[list[Event], list[VerificationRow]]:
    """Freshly verify registration_url in batches of 10 (ttl=0, uncached) and compute days_left."""
    now_ist = (now.astimezone(IST) if now and now.tzinfo else (now.replace(tzinfo=IST) if now else datetime.now(IST)))

    updated: list[Event] = [ev for ev in events]
    rows: list[VerificationRow | None] = [None] * len(events)
    to_fetch_indices: list[int] = []
    to_fetch_urls: list[str] = []

    for idx, ev in enumerate(events):
        days_left = _compute_days_left(ev, now_ist)
        passed, passed_reason = _is_date_passed(ev, now_ist)
        if passed:
            updated[idx] = ev.model_copy(
                update={"status": "closed", "link_verified": False, "days_left": days_left}
            )
            rows[idx] = VerificationRow(
                event_name=ev.event_name,
                status="closed",
                link_verified=False,
                reason=passed_reason or "date passed",
            )
            continue

        url = (ev.registration_url or "").strip()
        if not url or url == "not stated":
            updated[idx] = ev.model_copy(
                update={"status": "unverified", "link_verified": False, "days_left": days_left}
            )
            rows[idx] = VerificationRow(
                event_name=ev.event_name,
                status="unverified",
                link_verified=False,
                reason="missing registration_url",
            )
            continue

        updated[idx] = ev.model_copy(update={"days_left": days_left})
        to_fetch_indices.append(idx)
        to_fetch_urls.append(url)

    if to_fetch_urls and client is not None:
        pages_by_url: dict[str, dict[str, Any]] = {}
        errors_by_url: dict[str, str] = {}
        fetch_ts = now_ist.isoformat()

        try:
            # Official TinyFish SDK option ttl=0 forces a live fetch, plus bypass_cache skips disk cache
            fetch_resp, fetch_ts = client.fetch(
                to_fetch_urls,
                format="markdown",
                links=False,
                ttl=0,
                bypass_cache=True,
            )
            for page in fetch_resp.get("results", []):
                for key in ("url", "final_url"):
                    u = str(page.get(key) or "").strip()
                    if u:
                        pages_by_url[u] = page
            for err in fetch_resp.get("errors", []):
                u = str(err.get("url") or "").strip()
                if u:
                    errors_by_url[u] = str(err.get("error") or "target_http_error")
        except TinyFishClientError as exc:
            for idx, url in zip(to_fetch_indices, to_fetch_urls):
                errors_by_url[url] = exc.code

        for idx, url in zip(to_fetch_indices, to_fetch_urls):
            ev = updated[idx]
            if url in errors_by_url:
                err_code = errors_by_url[url]
                reason = plain_failure_reason(err_code)
                updated[idx] = ev.model_copy(
                    update={"status": "unverified", "link_verified": False, "retrieved_at": fetch_ts}
                )
                rows[idx] = VerificationRow(
                    event_name=ev.event_name,
                    status="unverified",
                    link_verified=False,
                    reason=f"{err_code}: {reason}",
                )
                continue

            page = pages_by_url.get(url)
            text = str((page or {}).get("text") or "").strip()
            if not text:
                reason = plain_failure_reason("empty_content")
                updated[idx] = ev.model_copy(
                    update={"status": "unverified", "link_verified": False, "retrieved_at": fetch_ts}
                )
                rows[idx] = VerificationRow(
                    event_name=ev.event_name,
                    status="unverified",
                    link_verified=False,
                    reason=f"empty_content: {reason}",
                )
                continue

            status, link_ok, reason = classify_fetched_page(text)
            updated[idx] = ev.model_copy(
                update={"status": status, "link_verified": link_ok, "retrieved_at": fetch_ts}
            )
            rows[idx] = VerificationRow(
                event_name=ev.event_name,
                status=status,
                link_verified=link_ok,
                reason=reason,
            )

    final_rows = [r for r in rows if r is not None]
    return updated, final_rows
