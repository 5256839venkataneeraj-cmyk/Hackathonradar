"""Step 5: IST date normalisation, mode/type cleaning, and rapidfuzz de-duplication."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from dateutil import parser as dateutil_parser
from rapidfuzz import fuzz

from radar.models import Event, EventSource, EventType

IST = ZoneInfo("Asia/Kolkata")

_TZINFOS = {
    "IST": 5 * 3600 + 1800,
    "UTC": 0,
    "GMT": 0,
    "EST": -5 * 3600,
    "EDT": -4 * 3600,
    "CST": -6 * 3600,
    "CDT": -5 * 3600,
    "MST": -7 * 3600,
    "MDT": -6 * 3600,
    "PST": -8 * 3600,
    "PDT": -7 * 3600,
}

_AGGREGATOR_HOSTS = ("luma.com", "lu.ma", "devfolio.co", "unstop.com")
_NOT_STATED_VALUES = {"", "not stated", "tba", "tbd", "coming soon", "n/a", "na", "none", "null", "unknown"}
_TIME_TOKEN_RE = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*(?:am|pm)\b|T\d{2}:\d{2}", re.IGNORECASE)
_HAS_YEAR_RE = re.compile(r"\b20\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2}\b")


@dataclass
class MergeRecord:
    kept_name: str
    dropped_name: str
    score: float
    before_a: dict[str, Any]
    before_b: dict[str, Any]
    after: dict[str, Any]


@dataclass
class NearMiss:
    event_a: str
    event_b: str
    score: float
    reason: str


@dataclass
class NormalisationReport:
    events: list[Event]
    events_before: int
    merged_pairs: int
    events_after: int
    lost_links: int
    merges: list[MergeRecord]
    near_misses: list[NearMiss]


def _parse_reference_dt(retrieved_at: str | None) -> datetime:
    if retrieved_at and retrieved_at != "not stated":
        try:
            dt = dateutil_parser.isoparse(retrieved_at)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=IST)
            return dt.astimezone(IST)
        except ValueError:
            pass
    return datetime.now(IST)


def _split_date_range(raw: str) -> tuple[str, str | None]:
    """Split ranges like 'Dec 16 - 19, 2026' or 'Jan 30 - Feb 1, 2027' into (start, end)."""
    # Same-month range: "Dec 16 - 19, 2026"
    same_month = re.match(
        r"^\s*([A-Za-z]{3,9})\s+(\d{1,2})\s*[-–]\s*(\d{1,2}),?\s*(\d{4})\s*$",
        raw,
    )
    if same_month:
        mon, d1, d2, yr = same_month.groups()
        return f"{d1} {mon} {yr}", f"{d2} {mon} {yr}"

    # Cross-month range: "Jan 30 - Feb 1, 2027"
    cross_month = re.match(
        r"^\s*([A-Za-z]{3,9}\s+\d{1,2})\s*[-–]\s*([A-Za-z]{3,9}\s+\d{1,2}),?\s*(\d{4})\s*$",
        raw,
    )
    if cross_month:
        p1, p2, yr = cross_month.groups()
        return f"{p1} {yr}", f"{p2} {yr}"

    return raw, None


def normalise_date_to_ist(raw: str | None, *, reference_dt: datetime | None = None, pick_end: bool = False) -> str:
    """Convert raw date/time string into ISO-8601 IST (preserving date-only when no time exists)."""
    if raw is None:
        return "not stated"
    text = str(raw).strip()
    if text.lower() in _NOT_STATED_VALUES:
        return "not stated"

    ref = reference_dt or datetime.now(IST)

    # Already an ISO date-only string
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text

    # Relative countdown: Devfolio "0d:11h:23m"
    hms = re.fullmatch(r"(\d+)d:(\d+)h:(\d+)m", text, flags=re.IGNORECASE)
    if hms:
        d, h, m = map(int, hms.groups())
        target = (ref + timedelta(days=d, hours=h, minutes=m)).astimezone(IST).replace(microsecond=0)
        return target.isoformat()

    # Relative days left: Unstop "6 days left"
    days_left = re.fullmatch(r"(\d+)\s+days?\s+left", text, flags=re.IGNORECASE)
    if days_left:
        target_date = ref.date() + timedelta(days=int(days_left.group(1)))
        return target_date.isoformat()

    # Split range if present (e.g. "Dec 16 - 19, 2026")
    start_part, end_part = _split_date_range(text)
    if pick_end and end_part:
        text = end_part
    else:
        text = start_part

    # Clean prefixes like "Starts ", "Opens ", "Tomorrow, Tuesday ", "Today, Monday "
    cleaned = re.sub(r"^(?:Starts|Opens)\s+", "", text, flags=re.IGNORECASE).strip()

    day_offset: int | None = None
    if re.match(r"^Today\b", cleaned, flags=re.IGNORECASE):
        day_offset = 0
        cleaned = re.sub(r"^Today\b[\s,·]*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)?[\s,·]*", "", cleaned, flags=re.IGNORECASE).strip()
    elif re.match(r"^Tomorrow\b", cleaned, flags=re.IGNORECASE):
        day_offset = 1
        cleaned = re.sub(r"^Tomorrow\b[\s,·]*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)?[\s,·]*", "", cleaned, flags=re.IGNORECASE).strip()

    if day_offset is not None:
        base_day = ref.date() + timedelta(days=day_offset)
        if not cleaned:
            return base_day.isoformat()
        cleaned = f"{base_day.isoformat()} {cleaned}"

    # Strip weekday names and middle dots ("Dec 16, Wednesday 2:30 PM" -> "Dec 16, 2:30 PM")
    cleaned = re.sub(
        r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.replace("·", " ").strip(" ,")

    # Day-first DD/MM/YY (used by Devfolio listings like "16/12/26")
    dmy = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", cleaned)
    if dmy:
        dd, mm, yy = dmy.groups()
        year = int(yy) + 2000 if len(yy) == 2 else int(yy)
        try:
            return date(year, int(mm), int(dd)).isoformat()
        except ValueError:
            return "not stated"

    has_time = bool(_TIME_TOKEN_RE.search(cleaned))
    default_dt = datetime(ref.year, ref.month, ref.day, 0, 0, 0)
    try:
        parsed = dateutil_parser.parse(cleaned, default=default_dt, tzinfos=_TZINFOS)
    except (ValueError, OverflowError):
        return "not stated"

    # If the raw string had no year and parsed date is >30 days before ref, bump to next year
    if not _HAS_YEAR_RE.search(cleaned) and parsed.date() < (ref.date() - timedelta(days=30)):
        try:
            parsed = parsed.replace(year=ref.year + 1)
        except ValueError:
            pass

    if not has_time:
        return parsed.date().isoformat()

    if parsed.tzinfo is None:
        # Local Indian platforms (Luma Bengaluru / etc.) without explicit TZ default to IST
        parsed = parsed.replace(tzinfo=IST)
    else:
        parsed = parsed.astimezone(IST)
    return parsed.replace(microsecond=0).isoformat()


def normalise_mode(raw: str | None) -> str:
    """Normalise mode into online / hybrid / on-site / not stated."""
    if not raw:
        return "not stated"
    low = str(raw).strip().lower()
    if low in _NOT_STATED_VALUES:
        return "not stated"
    if "hybrid" in low:
        return "hybrid"
    if any(k in low for k in ("online", "virtual", "remote")):
        return "online"
    if any(k in low for k in ("in-person", "in person", "offline", "on-site", "onsite")):
        return "on-site"
    return "not stated"


def classify_event_type(event: Event) -> EventType:
    """Classify event type conservatively using event_name and themes."""
    title_low = event.event_name.lower()
    themes_low = " ".join(event.themes).lower()
    if any(w in title_low for w in ("hackathon", "buildathon", "hack day", "makeathon", "ideathon", "codenite", "winter of code")) or "devfolio" in [s.platform for s in event.sources]:
        return "hackathon"
    if any(w in title_low for w in ("workshop", "bootcamp", "hands-on", "tutorial")):
        return "workshop"
    if any(w in title_low for w in ("conference", "summit", "expo", "showcase")):
        return "conference"
    if any(w in title_low for w in ("competition", "challenge", "contest", "pitch")):
        return "competition"
    if "hackathon" in themes_low:
        return "hackathon"
    return event.type


def _extract_editions(name: str) -> tuple[set[str], set[str]]:
    """Extract version/edition tokens (2.0, #3, S4) and year tokens (2026, 2027) separately."""
    low = name.lower()
    versions: set[str] = set()
    years: set[str] = set()

    for m in re.finditer(r"\b(20\d{2})\b", low):
        years.add(m.group(1))
    for m in re.finditer(r"\b2k(\d{2})\b", low):
        years.add("20" + m.group(1))
    for m in re.finditer(r"'(2\d)\b", low):
        years.add("20" + m.group(1))

    # Version numbers like 2.0, 3.0, #3, S4, Season 4, Part 2
    for m in re.finditer(r"\b(\d+\.\d+)\b", low):
        versions.add(m.group(1))
    for m in re.finditer(r"#(\d+)\b", low):
        versions.add(m.group(1))
    for m in re.finditer(r"\b(?:season|s|edition|v|part)\s*[-:]?\s*(\d+)\b", low):
        versions.add(m.group(1))
    # Trailing standalone small edition number (e.g. "Hack 6", not "2026")
    for m in re.finditer(r"\b([1-9]\d?)\b", low):
        tok = m.group(1)
        if tok not in {"24", "48"}:  # avoid 24-hour / 48-hour false positives
            versions.add(tok)

    return versions, years


def _has_conflicting_edition_or_year(name_a: str, name_b: str) -> bool:
    va, ya = _extract_editions(name_a)
    vb, yb = _extract_editions(name_b)
    if ya and yb and ya != yb:
        return True
    if va and vb and va != vb:
        return True
    # If one explicitly carries a version like "2.0" and the other does not, refuse merge
    if bool(va) != bool(vb) and any("." in v for v in (va | vb)):
        return True
    return False


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", s.lower())).strip()


def _name_similarity(a: str, b: str) -> float:
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return 0.0
    token_score = fuzz.token_sort_ratio(na, nb)
    compact_score = fuzz.ratio(na.replace(" ", ""), nb.replace(" ", ""))
    return float(max(token_score, compact_score))


def _extract_date_only(iso_val: str) -> date | None:
    if not iso_val or iso_val == "not stated":
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", iso_val)
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _url_authority_rank(url: str) -> int:
    """Lower rank is more authoritative: organiser's own domain (0) > devfolio (1) > unstop (2) > luma (3)."""
    host = urlparse(url).netloc.lower()
    if not host:
        return 99
    if any(agg in host for agg in ("devfolio.co",)):
        return 1
    if "unstop.com" in host:
        return 2
    if "luma.com" in host or "lu.ma" in host:
        return 3
    return 0


def _choose_authoritative_url(urls: list[str]) -> str:
    valid = [u for u in urls if u and u != "not stated"]
    if not valid:
        return "not stated"
    return min(valid, key=_url_authority_rank)


def _merge_two_events(a: Event, b: Event) -> Event:
    """Merge duplicate Event b into Event a while keeping all source links and authoritative URL."""
    combined_sources: list[EventSource] = []
    seen_src: set[tuple[str, str]] = set()
    for src in [*a.sources, *b.sources]:
        key = (src.platform.lower(), src.url.strip())
        if key not in seen_src:
            seen_src.add(key)
            combined_sources.append(src)

    candidate_urls = [a.event_url, b.event_url, a.registration_url, b.registration_url, *(s.url for s in combined_sources)]
    best_url = _choose_authoritative_url(candidate_urls)

    def pick(va: str, vb: str) -> str:
        return va if va != "not stated" else vb

    themes = [t for t in [*a.themes, *b.themes] if t != "not stated"]
    dedup_themes = list(dict.fromkeys(themes)) or ["not stated"]

    return a.model_copy(
        update={
            "organiser": pick(a.organiser, b.organiser),
            "type": a.type if a.type != "other" else b.type,
            "start_date": pick(a.start_date, b.start_date),
            "end_date": pick(a.end_date, b.end_date),
            "registration_deadline": pick(a.registration_deadline, b.registration_deadline),
            "mode": pick(a.mode, b.mode),
            "venue": pick(a.venue, b.venue),
            "region": pick(a.region, b.region),
            "eligibility_text": pick(a.eligibility_text, b.eligibility_text),
            "team_size": pick(a.team_size, b.team_size),
            "fee": pick(a.fee, b.fee),
            "prize_pool": pick(a.prize_pool, b.prize_pool),
            "themes": dedup_themes,
            "event_url": best_url,
            "registration_url": best_url,
            "sources": combined_sources,
        }
    )


def normalise_event(event: Event) -> Event:
    """Normalise a single Event's dates (IST), mode, type, fee, and prize."""
    ref_dt = _parse_reference_dt(event.retrieved_at)
    raw_start = event.start_date
    raw_end = event.end_date

    norm_start = normalise_date_to_ist(raw_start, reference_dt=ref_dt, pick_end=False)
    norm_end = normalise_date_to_ist(
        raw_end if raw_end != "not stated" else raw_start,
        reference_dt=ref_dt,
        pick_end=True,
    )
    # If raw_end was not stated and raw_start was not a range, keep end_date as "not stated"
    if raw_end == "not stated" and _split_date_range(raw_start)[1] is None:
        norm_end = "not stated"

    norm_deadline = normalise_date_to_ist(event.registration_deadline, reference_dt=ref_dt, pick_end=False)

    fee = event.fee.strip() if event.fee and event.fee.strip().lower() not in _NOT_STATED_VALUES else "not stated"
    prize = event.prize_pool.strip() if event.prize_pool and event.prize_pool.strip().lower() not in _NOT_STATED_VALUES else "not stated"
    organiser = event.organiser.replace("\\_", "_").strip()

    # Keep authoritative link if multiple sources already exist
    all_urls = [event.event_url, event.registration_url, *(s.url for s in event.sources)]
    best_url = _choose_authoritative_url(all_urls)

    return event.model_copy(
        update={
            "organiser": organiser or "not stated",
            "type": classify_event_type(event),
            "start_date": norm_start,
            "end_date": norm_end,
            "registration_deadline": norm_deadline,
            "mode": normalise_mode(event.mode),
            "fee": fee,
            "prize_pool": prize,
            "event_url": best_url,
            "registration_url": best_url,
        }
    )


def _evaluate_pair(a: Event, b: Event) -> tuple[bool, float, str | None]:
    """Decide whether two normalised events are duplicates or a near-miss."""
    score = _name_similarity(a.event_name, b.event_name)
    if score < 65.0:
        return False, score, None

    if _has_conflicting_edition_or_year(a.event_name, b.event_name):
        return False, score, "different edition number or year"

    da, db = _extract_date_only(a.start_date), _extract_date_only(b.start_date)
    if da and db:
        diff = abs((da - db).days)
        if diff > 2:
            return False, score, f"start dates {diff} days apart (>2)"

    org_a_known = a.organiser != "not stated"
    org_b_known = b.organiser != "not stated"
    if org_a_known and org_b_known:
        org_score = _name_similarity(a.organiser, b.organiser)
        if org_score < 60.0:
            return False, score, f"organisers differ ({a.organiser} vs {b.organiser})"
        threshold = 82.0
    else:
        # Require tighter name + date match when organiser is missing on one side
        threshold = 90.0 if (da and db) else 94.0

    if score >= threshold:
        return True, score, None
    return False, score, f"name similarity {score:.1f} below merge threshold ({threshold:.0f})"


def normalise_and_dedup(events: list[Event]) -> NormalisationReport:
    """Normalise all events, de-duplicate with rapidfuzz, and verify zero lost links."""
    events_before = len(events)
    normalised = [normalise_event(ev) for ev in events]

    input_links = {
        src.url.strip()
        for ev in normalised
        for src in ev.sources
        if src.url and src.url != "not stated"
    }

    kept: list[Event] = []
    merges: list[MergeRecord] = []
    near_misses: list[NearMiss] = []
    seen_near_miss: set[tuple[str, str]] = set()

    for candidate in normalised:
        merged_into = False
        for idx, existing in enumerate(kept):
            should_merge, score, refusal_reason = _evaluate_pair(existing, candidate)
            if should_merge:
                before_a = existing.model_dump(mode="json")
                before_b = candidate.model_dump(mode="json")
                merged_event = _merge_two_events(existing, candidate)
                kept[idx] = merged_event
                merges.append(
                    MergeRecord(
                        kept_name=existing.event_name,
                        dropped_name=candidate.event_name,
                        score=round(score, 1),
                        before_a=before_a,
                        before_b=before_b,
                        after=merged_event.model_dump(mode="json"),
                    )
                )
                merged_into = True
                break
            elif refusal_reason:
                pair_key = tuple(sorted((existing.event_name, candidate.event_name)))
                if pair_key not in seen_near_miss:
                    seen_near_miss.add(pair_key)
                    near_misses.append(
                        NearMiss(
                            event_a=existing.event_name,
                            event_b=candidate.event_name,
                            score=round(score, 1),
                            reason=refusal_reason,
                        )
                    )
        if not merged_into:
            kept.append(candidate)

    output_links = {
        src.url.strip()
        for ev in kept
        for src in ev.sources
        if src.url and src.url != "not stated"
    }
    lost_links = len(input_links - output_links)

    return NormalisationReport(
        events=kept,
        events_before=events_before,
        merged_pairs=len(merges),
        events_after=len(kept),
        lost_links=lost_links,
        merges=merges,
        near_misses=near_misses,
    )
