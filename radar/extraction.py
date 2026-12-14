"""Step 2 extraction module: Luma listing Agent + batched Fetch + plain-rule parser."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from pydantic import BaseModel

from radar.input_profile import BASE_DIR
from radar.models import Event, EventSource, EventType, FailedSource
from radar.tinyfish_client import TinyFishClient, TinyFishClientError

_KNOWN_THEMES = (
    "AI",
    "ML",
    "GenAI",
    "Robotics",
    "Web3",
    "Blockchain",
    "Cloud",
    "Open Source",
    "Cybersecurity",
    "Design",
    "Fintech",
    "Hardware",
)


class ListingCard(BaseModel):
    """Intermediate event card extracted from a listing page before detail Fetch."""

    event_name: str = "not stated"
    date_text: str = "not stated"
    location_text: str = "not stated"
    organiser: str = "not stated"
    event_url: str


def parse_agent_cards(raw_result: Any) -> list[ListingCard]:
    """Parse Agent output (list, JSON string, or wrapped dict like {'result': [...]}) into cards."""
    data = raw_result
    if isinstance(data, str):
        cleaned = data.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(
                r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL
            ).strip()
        data = json.loads(cleaned)

    # TinyFish Agent commonly wraps JSON arrays inside {"result": [...]} or {"events": [...]}
    for _ in range(3):
        if isinstance(data, dict):
            if data.get("error"):
                raise ValueError(f"Agent returned error payload: {data.get('error')}")
            unwrapped = None
            for key in ("result", "events", "items", "results", "data"):
                if key in data and isinstance(data[key], (list, dict)):
                    unwrapped = data[key]
                    break
            if unwrapped is not None:
                data = unwrapped
                continue
        break

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON array of event cards, got {type(data).__name__}.")

    cards: list[ListingCard] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("event_url") or entry.get("url") or "").strip()
        if not url:
            continue
        cards.append(
            ListingCard(
                event_name=str(entry.get("event_name") or "not stated").strip() or "not stated",
                date_text=str(entry.get("date_text") or "not stated").strip() or "not stated",
                location_text=str(entry.get("location_text") or "not stated").strip() or "not stated",
                organiser=str(entry.get("organiser") or "not stated").strip() or "not stated",
                event_url=url,
            )
        )
    return cards


def _clean_url(url: str, base_url: str) -> str | None:
    resolved = urljoin(base_url, url.strip())
    parsed = urlparse(resolved)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return resolved


def _match_next_line(label: str, text: str) -> str | None:
    """Match 'Label\\nValue' or 'Label: Value' layouts as seen in fetched Luma markdown."""
    pattern = rf"(?:^|\n)\s*{label}\s*(?::\s*|\n+\s*)([^\n]+)"
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    val = match.group(1).strip(" :-*\t")
    if not val or val.lower() in {"follow", "contact the host", "report event", "register to see address"}:
        return None
    return val


def _infer_event_type(text: str) -> EventType:
    low = text.lower()
    if any(w in low for w in ("hackathon", "buildathon", "hack day")):
        return "hackathon"
    if any(w in low for w in ("workshop", "bootcamp", "hands-on")):
        return "workshop"
    if any(w in low for w in ("conference", "summit", "expo", "showcase")):
        return "conference"
    if any(w in low for w in ("competition", "challenge", "contest", "pitch")):
        return "competition"
    return "other"


def _infer_mode(text: str) -> str:
    low = text.lower()
    has_online = any(k in low for k in ("online", "virtual", "zoom", "google meet", "livestream"))
    has_inperson = any(
        k in low
        for k in (
            "bengaluru",
            "bangalore",
            "delhi",
            "noida",
            "mumbai",
            "hyderabad",
            "chennai",
            "vellore",
            "pune",
            "nagpur",
            "venue",
            "register to see address",
        )
    )
    if has_online and has_inperson:
        return "hybrid"
    if has_online:
        return "online"
    if has_inperson:
        return "in-person"
    return "not stated"


def _infer_region(text: str) -> str:
    for city in (
        "Bengaluru",
        "Bangalore",
        "Vellore",
        "Chennai",
        "Hyderabad",
        "Mumbai",
        "New Delhi",
        "Greater Noida",
        "Delhi",
        "Noida",
        "Gurugram",
        "Pune",
        "Nagpur",
        "Kolkata",
        "Kochi",
        "India",
    ):
        if re.search(rf"\b{re.escape(city)}\b", text, flags=re.IGNORECASE):
            return "Bengaluru, India" if city.lower() == "bangalore" else city
    return "not stated"


def _extract_eligibility_text(text: str) -> str:
    explicit = _match_next_line(r"(?:Eligibility|Who can join|Open to)", text)
    if explicit:
        return explicit
    if "approval required" in text.lower():
        return "Approval Required (subject to host approval)"
    return "not stated"


def _extract_fee(text: str) -> str:
    # Only report fee if explicitly stated on the fetched page; never invent "Free".
    fee_line = _match_next_line(r"(?:Ticket|Fee|Price|Entry fee|Registration fee)", text)
    if fee_line:
        return fee_line
    if re.search(r"\bfree\s+(?:entry|event|registration|ticket|pass)\b", text, flags=re.IGNORECASE):
        return "Free"
    return "not stated"


def parse_luma_detail_page(
    *,
    detail_page: dict[str, Any],
    card: ListingCard,
    retrieved_at: str,
) -> Event:
    """Parse fetched Luma detail markdown into the Addendum H Event schema without inventing fields."""
    page_url = str(detail_page.get("final_url") or detail_page.get("url") or card.event_url).strip()
    raw_title = str(detail_page.get("title") or "").strip()
    clean_title = re.sub(r"\s*[·|]\s*Luma\s*$", "", raw_title, flags=re.IGNORECASE).strip()
    text = str(detail_page.get("text") or "").strip()
    description = str(detail_page.get("description") or "").strip()
    combined = "\n".join(part for part in (clean_title, description, text) if part)

    organiser = (
        _match_next_line("Presented by", text)
        or _match_next_line("Hosted By", text)
        or card.organiser
        or "not stated"
    )

    venue_partner = _match_next_line("Venue Partners?", text)
    venue = venue_partner or card.location_text or "not stated"

    reg_deadline = (
        _match_next_line(r"(?:Registration closes|Deadline|Apply by|Last date)", text)
        or "not stated"
    )
    team_size = _match_next_line(r"(?:Team size|Teams of)", text) or "not stated"
    prize_pool = _match_next_line(r"(?:Prize pool|Prizes?|Total prize)", text) or "not stated"

    themes = [
        tag
        for tag in _KNOWN_THEMES
        if re.search(rf"\b{re.escape(tag)}\b", combined, flags=re.IGNORECASE)
    ]

    return Event(
        event_name=clean_title or card.event_name or "not stated",
        organiser=organiser,
        type=_infer_event_type(combined),
        start_date=card.date_text or "not stated",
        end_date="not stated",
        registration_deadline=reg_deadline,
        mode=_infer_mode(f"{venue}\n{card.location_text}\n{combined}"),
        venue=venue,
        region=_infer_region(f"{venue}\n{card.location_text}\n{combined}"),
        eligibility_text=_extract_eligibility_text(text),
        eligibility_label="unclear",
        eligibility_reason="Eligibility rules have not been evaluated yet.",
        team_size=team_size,
        fee=_extract_fee(text),
        prize_pool=prize_pool,
        themes=themes or ["not stated"],
        event_url=page_url,
        registration_url=page_url,
        sources=[EventSource(platform="luma", url=page_url)],
        retrieved_at=retrieved_at,
        status="unverified",
        link_verified=False,
        days_left="not stated",
        match_score=0,
        rank_reason="Ranking not evaluated yet.",
    )


def _fallback_agent_for_empty_page(
    client: TinyFishClient,
    card: ListingCard,
    timeout_seconds: float | None,
) -> Event | None:
    """Fallback Agent extraction only when Fetch returned empty_content."""
    goal = (
        "1. Wait for this Luma event page to load.\n"
        "2. Never click Register, Request to Join, or Sign In.\n"
        "3. If blocked or CAPTCHA, return {\"error\": \"blocked\"}.\n"
        "4. Return JSON with keys: event_name, organiser, date_text, location_text, eligibility_text, fee, prize_pool."
    )
    try:
        agent_resp, retrieved_at = client.run_agent(
            url=card.event_url,
            goal=goal,
            timeout_seconds=timeout_seconds,
            cache_tag="luma_detail_fallback",
        )
        raw = agent_resp.get("result")
        if isinstance(raw, dict) and isinstance(raw.get("result"), dict):
            raw = raw["result"]
        if not isinstance(raw, dict):
            return None
        return Event(
            event_name=str(raw.get("event_name") or card.event_name or "not stated"),
            organiser=str(raw.get("organiser") or card.organiser or "not stated"),
            type=_infer_event_type(str(raw.get("event_name") or card.event_name)),
            start_date=str(raw.get("date_text") or card.date_text or "not stated"),
            mode=_infer_mode(str(raw.get("location_text") or card.location_text)),
            venue=str(raw.get("location_text") or card.location_text or "not stated"),
            region=_infer_region(str(raw.get("location_text") or card.location_text)),
            eligibility_text=str(raw.get("eligibility_text") or "not stated"),
            fee=str(raw.get("fee") or "not stated"),
            prize_pool=str(raw.get("prize_pool") or "not stated"),
            event_url=card.event_url,
            registration_url=card.event_url,
            sources=[EventSource(platform="luma", url=card.event_url)],
            retrieved_at=retrieved_at,
        )
    except TinyFishClientError:
        return None


def extract_luma(
    client: TinyFishClient,
    *,
    listing_url: str,
    settings: dict[str, Any],
) -> tuple[list[Event], list[FailedSource]]:
    """Run Luma listing Agent + batched detail Fetch, returning (events, failed_sources)."""
    goal = (BASE_DIR / "goals" / "luma.txt").read_text(encoding="utf-8")
    max_cards = int(settings.get("max_cards", 10))
    fallback_cap = int(settings.get("agent_fallback_cap", 2))
    luma_timeout = (settings.get("source_timeouts") or {}).get("luma")

    try:
        agent_resp, listing_ts = client.run_agent(
            url=listing_url,
            goal=goal,
            timeout_seconds=luma_timeout,
            cache_tag="luma_listing",
        )
        cards = parse_agent_cards(agent_resp.get("result"))
    except (TinyFishClientError, ValueError, json.JSONDecodeError) as exc:
        code = getattr(exc, "code", None) or "extraction_error"
        return [], [FailedSource(name="luma", reason=str(exc), code=code)]

    dedup_cards: list[ListingCard] = []
    seen_urls: set[str] = set()
    for card in cards:
        cleaned = _clean_url(card.event_url, listing_url)
        if not cleaned or cleaned in seen_urls:
            continue
        seen_urls.add(cleaned)
        card.event_url = cleaned
        dedup_cards.append(card)
        if len(dedup_cards) >= max_cards:
            break

    if not dedup_cards:
        return [], [FailedSource(name="luma", reason="Luma Agent returned 0 usable event URLs.", code="empty_result")]

    detail_urls = [c.event_url for c in dedup_cards]
    try:
        fetch_resp, fetch_ts = client.fetch(
            detail_urls,
            format="markdown",
            links=True,
            timeout_seconds=luma_timeout,
        )
    except TinyFishClientError as exc:
        return [], [FailedSource(name="luma", reason=str(exc), code=exc.code)]

    pages_by_url: dict[str, dict[str, Any]] = {}
    for page in fetch_resp.get("results", []):
        for key in ("url", "final_url"):
            val = str(page.get(key) or "").strip()
            if val:
                pages_by_url[val] = page

    errors_by_url = {
        str(err.get("url") or "").strip(): str(err.get("error") or "fetch_error")
        for err in fetch_resp.get("errors", [])
    }

    events: list[Event] = []
    fallback_used = 0
    for card in dedup_cards:
        page = pages_by_url.get(card.event_url)
        if page is not None and (page.get("text") or "").strip():
            events.append(
                parse_luma_detail_page(detail_page=page, card=card, retrieved_at=fetch_ts)
            )
            continue

        err_code = errors_by_url.get(card.event_url, "empty_content")
        if err_code == "empty_content" and fallback_used < fallback_cap:
            fallback_used += 1
            fb_event = _fallback_agent_for_empty_page(client, card, luma_timeout)
            if fb_event is not None:
                events.append(fb_event)
                continue

        # Fall back to listing card facts without inventing missing details
        events.append(
            Event(
                event_name=card.event_name,
                organiser=card.organiser,
                type=_infer_event_type(card.event_name),
                start_date=card.date_text,
                mode=_infer_mode(card.location_text),
                venue=card.location_text,
                region=_infer_region(card.location_text),
                event_url=card.event_url,
                registration_url=card.event_url,
                sources=[EventSource(platform="luma", url=card.event_url)],
                retrieved_at=listing_ts,
            )
        )

    return events, []
