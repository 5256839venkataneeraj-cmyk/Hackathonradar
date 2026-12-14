"""Step 3 refactored extraction adapters: listing step + batched detail step per source."""

from __future__ import annotations

import json
import re
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from pydantic import BaseModel

from radar.input_profile import BASE_DIR
from radar.models import Event, EventSource, EventType, FailedSource, SourceConfig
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
    "FinTech",
    "HealthTech",
    "Hardware",
    "Software Development",
)

_FAILURE_MESSAGES: dict[str, str] = {
    "bot_blocked": "blocked by bot protection",
    "login_required": "needs a login (not attempted)",
    "empty_content": "page loaded but showed no readable text",
    "page_not_found": "page not found",
    "timeout": "timed out",
    "target_unreachable": "site could not be reached",
    "target_http_error": "site returned an error",
    "proxy_error": "network or proxy error",
    "429": "rate limited",
    "empty_agent_result": "agent finished but found no events",
    "no_events_found": "page loaded but no events were found",
    "invalid_url": "invalid URL",
    "content_too_large": "page was too large to fetch",
    "INSUFFICIENT_CREDITS": "wallet balance too low",
}


def plain_failure_reason(code: str, detail: str = "") -> str:
    """Turn TinyFish / extraction error codes into exact plain-English reasons."""
    cleaned = (code or "").strip()
    if cleaned in _FAILURE_MESSAGES:
        return _FAILURE_MESSAGES[cleaned]
    if detail and "wallet balance too low" in detail.lower():
        return "wallet balance too low"
    return detail or cleaned or "unknown failure"


class ListingCard(BaseModel):
    """Intermediate event card extracted from a listing page before detail Fetch."""

    event_name: str = "not stated"
    date_text: str = "not stated"
    location_text: str = "not stated"
    organiser: str = "not stated"
    mode_hint: str = "not stated"
    themes_hint: list[str] = []
    event_url: str


def parse_agent_cards(raw_result: Any) -> list[ListingCard]:
    """Parse Agent output (list, JSON string, or wrapped dict) into ListingCard objects."""
    data = raw_result
    if isinstance(data, str):
        cleaned = data.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(
                r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL
            ).strip()
        data = json.loads(cleaned)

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
                event_name=str(entry.get("event_name") or entry.get("name") or "not stated").strip() or "not stated",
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
    pattern = rf"(?:^|\n)\s*{label}\s*(?::\s*|\n+\s*)([^\n]+)"
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    val = match.group(1).strip(" :-*\t")
    if not val or val.lower() in {"follow", "contact the host", "report event", "register to see address"}:
        return None
    return val


def _infer_event_type(text: str, default: EventType = "other") -> EventType:
    low = text.lower()
    if any(w in low for w in ("hackathon", "buildathon", "hack day", "makeathon", "ideathon")):
        return "hackathon"
    if any(w in low for w in ("workshop", "bootcamp", "hands-on")):
        return "workshop"
    if any(w in low for w in ("conference", "summit", "expo", "showcase")):
        return "conference"
    if any(w in low for w in ("competition", "challenge", "contest", "pitch")):
        return "competition"
    return default


def _infer_mode(text: str) -> str:
    low = text.lower()
    has_online = any(k in low for k in ("online", "virtual", "zoom", "google meet", "livestream"))
    has_inperson = any(
        k in low
        for k in (
            "offline",
            "in-person",
            "in person",
            "on-site",
            "onsite",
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
            "campus",
            "register to see address",
        )
    )
    if has_online and has_inperson:
        return "hybrid"
    if has_online:
        return "online"
    if has_inperson:
        return "on-site"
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
        "Goa",
        "India",
    ):
        if re.search(rf"\b{re.escape(city)}\b", text, flags=re.IGNORECASE):
            return "Bengaluru, India" if city.lower() == "bangalore" else city
    return "not stated"


def _extract_themes(text: str, extra: list[str] | None = None) -> list[str]:
    themes: list[str] = []
    for t in extra or []:
        if t and t.lower() not in {"no restrictions", "theme"} and t not in themes:
            themes.append(t)
    for tag in _KNOWN_THEMES:
        if re.search(rf"\b{re.escape(tag)}\b", text, flags=re.IGNORECASE):
            if not any(existing.lower() == tag.lower() for existing in themes):
                themes.append(tag)
    return themes or ["not stated"]


# ---------------------------------------------------------------------------
# Listing Parsers (Fetch-based listings)
# ---------------------------------------------------------------------------

def parse_devfolio_listing(page: dict[str, Any]) -> list[ListingCard]:
    """Parse Devfolio /hackathons markdown + subdomain links, excluding Past hackathons."""
    text = str(page.get("text") or "")
    links = [str(u).strip() for u in (page.get("links") or [])]
    skip_hosts = {"devfolio.co", "www.devfolio.co", "guide.devfolio.co", "status.devfolio.co", "blog.devfolio.co"}
    event_links = [
        u for u in links
        if urlparse(u).netloc.lower().endswith(".devfolio.co")
        and urlparse(u).netloc.lower() not in skip_hosts
    ]

    # Split at "## Past" so ended hackathons are skipped, while preserving card index alignment
    active_text = re.split(r"\n##\s+Past\b", text, maxsplit=1)[0]
    blocks = re.split(r"(?m)^###\s+", active_text)
    cards: list[ListingCard] = []

    for idx, block in enumerate(blocks[1:]):
        if idx >= len(event_links):
            break
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        name = lines[0]
        body = "\n".join(lines[1:])

        date_match = re.search(r"((?:Starts|Opens)\s+[^\n]+)", body, flags=re.IGNORECASE)
        date_text = date_match.group(1).strip() if date_match else "not stated"
        mode = "online" if re.search(r"\bonline\b", body, re.I) else ("on-site" if re.search(r"\boffline\b", body, re.I) else "not stated")

        # Extract theme tags between "Theme" and "+N participating" / Online / Offline
        themes: list[str] = []
        if "Theme" in lines:
            t_idx = lines.index("Theme")
            for t_line in lines[t_idx + 1 :]:
                if t_line.startswith("+") or t_line.lower() in {"online", "offline", "open", "upcoming", "ended"} or t_line.lower().startswith(("starts ", "opens ")):
                    break
                if t_line.lower() != "no restrictions":
                    themes.append(t_line)

        cards.append(
            ListingCard(
                event_name=name,
                date_text=date_text,
                location_text="Online" if mode == "online" else "not stated",
                mode_hint=mode,
                themes_hint=themes,
                event_url=event_links[idx],
            )
        )
    return cards


def parse_generic_fetch_listing(page: dict[str, Any], base_url: str) -> list[ListingCard]:
    """Generic Fetch listing extractor for future config-only Fetch sources."""
    text = str(page.get("text") or "")
    cards: list[ListingCard] = []
    seen: set[str] = set()
    # Match markdown links [Title](url)
    for match in re.finditer(r"\[([^\]]{4,120})\]\((https?://[^\s)]+)\)", text):
        title, raw_url = match.group(1).strip(), match.group(2).strip()
        cleaned = _clean_url(raw_url, base_url)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        cards.append(ListingCard(event_name=title, event_url=cleaned))
    return cards


# ---------------------------------------------------------------------------
# Detail Parsers (one plain-rule parser per platform + generic fallback)
# ---------------------------------------------------------------------------

def parse_luma_detail_page(*, detail_page: dict[str, Any], card: ListingCard, retrieved_at: str) -> Event:
    """Parse fetched Luma detail markdown into Event without inventing fields."""
    page_url = str(detail_page.get("final_url") or detail_page.get("url") or card.event_url).strip()
    raw_title = str(detail_page.get("title") or "").strip()
    clean_title = re.sub(r"\s*[·|]\s*Luma\s*$", "", raw_title, flags=re.IGNORECASE).strip()
    text = str(detail_page.get("text") or "").strip()
    description = str(detail_page.get("description") or "").strip()
    combined = "\n".join(part for part in (clean_title, description, text) if part)

    organiser = _match_next_line("Presented by", text) or _match_next_line("Hosted By", text) or card.organiser
    venue = _match_next_line("Venue Partners?", text) or card.location_text
    reg_deadline = _match_next_line(r"(?:Registration closes|Deadline|Apply by|Last date)", text) or "not stated"
    team_size = _match_next_line(r"(?:Team size|Teams of)", text) or "not stated"
    prize_pool = _match_next_line(r"(?:Prize pool|Prizes?|Total prize)", text) or "not stated"

    elig = _match_next_line(r"(?:Eligibility|Who can join|Open to)", text)
    if not elig:
        elig = "Approval Required (subject to host approval)" if "approval required" in text.lower() else "not stated"

    fee = _match_next_line(r"(?:Ticket|Fee|Price|Entry fee|Registration fee)", text) or (
        "Free" if re.search(r"\bfree\s+(?:entry|event|registration|ticket|pass)\b", text, re.I) else "not stated"
    )

    return Event(
        event_name=clean_title or card.event_name,
        organiser=organiser,
        type=_infer_event_type(combined),
        start_date=card.date_text,
        end_date="not stated",
        registration_deadline=reg_deadline,
        mode=_infer_mode(f"{venue}\n{card.location_text}\n{combined}"),
        venue=venue,
        region=_infer_region(f"{venue}\n{card.location_text}\n{combined}"),
        eligibility_text=elig,
        team_size=team_size,
        fee=fee,
        prize_pool=prize_pool,
        themes=_extract_themes(combined, card.themes_hint),
        event_url=page_url,
        registration_url=page_url,
        sources=[EventSource(platform="luma", url=page_url)],
        retrieved_at=retrieved_at,
    )


def parse_devfolio_detail_page(*, detail_page: dict[str, Any], card: ListingCard, retrieved_at: str) -> Event:
    """Parse fetched Devfolio /overview markdown based on observed Devfolio detail output."""
    page_url = str(detail_page.get("final_url") or detail_page.get("url") or card.event_url).strip()
    text = str(detail_page.get("text") or "").strip()
    title_match = re.search(r"(?m)^#\s+(.+)$", text)
    event_name = title_match.group(1).strip() if title_match else card.event_name

    runs_from = _match_next_line(r"\*?\s*Runs from", text)
    start_date = runs_from or card.date_text
    end_date = runs_from or "not stated"

    happening = _match_next_line(r"\*?\s*Happening", text) or card.mode_hint
    mode = _infer_mode(f"{happening}\n{card.mode_hint}")

    closes_raw = _match_next_line(r"Applications close (?:in|on)", text)
    closes_in = (
        closes_raw
        if closes_raw and len(closes_raw) <= 40 and re.search(r"\d", closes_raw)
        else "not stated"
    )

    # Organisers appear after "## Hosted by" as "<Name>\n\nOrganizer"
    organiser = card.organiser
    hosted_section = re.search(r"##\s*Hosted by\s*\n+([^\n]+)", text, flags=re.IGNORECASE)
    if hosted_section:
        organiser = hosted_section.group(1).strip()

    team_size = _match_next_line("Team size", text) or "not stated"
    fee_raw = _match_next_line(r"Registration costs\??", text)
    fee = fee_raw if fee_raw else "not stated"
    prize_pool = _match_next_line(r"(?:Prize pool|Total prizes?|Prizes?)", text) or "not stated"
    elig = _match_next_line(r"(?:Eligibility|Who can participate|Open to)", text) or "not stated"
    venue = happening if mode != "online" and happening != "not stated" else ("Online" if mode == "online" else "not stated")

    return Event(
        event_name=event_name,
        organiser=organiser,
        type="hackathon",
        start_date=start_date,
        end_date=end_date,
        registration_deadline=closes_in,
        mode=mode,
        venue=venue,
        region=_infer_region(f"{venue}\n{text}"),
        eligibility_text=elig,
        team_size=team_size,
        fee=fee,
        prize_pool=prize_pool,
        themes=_extract_themes(f"{event_name}\n{text}", card.themes_hint),
        event_url=page_url,
        registration_url=page_url,
        sources=[EventSource(platform="devfolio", url=page_url)],
        retrieved_at=retrieved_at,
    )


def parse_unstop_detail_page(*, detail_page: dict[str, Any], card: ListingCard, retrieved_at: str) -> Event:
    """Parse fetched Unstop hackathon detail markdown based on observed Unstop detail output."""
    page_url = str(detail_page.get("final_url") or detail_page.get("url") or card.event_url).strip()
    text = str(detail_page.get("text") or "").strip()

    title_match = re.search(r"(?m)^#\s+(.+)$", text)
    event_name = title_match.group(1).strip() if title_match else card.event_name

    loc_match = re.search(r"\*\*Location\*\*\s*([^\n]+)", text, flags=re.IGNORECASE)
    venue = loc_match.group(1).strip() if loc_match else card.location_text

    team_match = re.search(r"\*\*Team Size\*\*\s*([^\n]+)", text, flags=re.IGNORECASE)
    team_size = team_match.group(1).strip() if team_match else "not stated"

    dead_match = re.search(r"\*\*Registration Deadline\*\*\s*([^\n]+)", text, flags=re.IGNORECASE)
    reg_deadline = dead_match.group(1).strip() if dead_match else "not stated"
    if reg_deadline == "not stated" and re.search(r"\bdays?\s+left\b", card.date_text, re.IGNORECASE):
        reg_deadline = card.date_text

    # Active Unstop events often list stage dates under "## Stages and Timelines" with "-->"
    start_date = card.date_text
    end_date = "not stated"
    timeline_match = re.search(
        r"##\s*Stages and Timelines[\s\S]{0,120}?(\d{1,2}\s+[A-Za-z]{3}\s+\d{2,4}[^\n]*)\s*\n+-->\s*([^\n]+)",
        text,
        flags=re.IGNORECASE,
    )
    if timeline_match:
        start_date = timeline_match.group(1).strip()
        end_date = timeline_match.group(2).strip()
    elif re.search(r"\bdays?\s+left\b", start_date, re.IGNORECASE):
        # "6 days left" is a registration countdown, not the event start date
        start_date = "not stated"

    prize_match = re.search(r"(?:Prizes?\s*worth|Prize\s*Pool\s*Worth)\s*\**\s*([^\n*]+)", text, flags=re.IGNORECASE)
    prize_pool = prize_match.group(1).strip() if prize_match else "not stated"

    org_match = re.search(r"listed by\s+([^\n.]+)", text, flags=re.IGNORECASE)
    organiser = org_match.group(1).strip() if org_match else card.organiser

    # Unstop renders "## Eligibility" followed by short bullet/line tags before "## All that you need"
    elig_block = re.search(r"##\s*Eligibility\s*\n+([\s\S]*?)(?:\n##|\Z)", text, flags=re.IGNORECASE)
    elig_text = "not stated"
    if elig_block:
        elig_lines = [ln.strip(" -*\t") for ln in elig_block.group(1).splitlines() if ln.strip()]
        if elig_lines:
            elig_text = ", ".join(elig_lines[:10])

    fee = _match_next_line(r"(?:Registration Fee|Entry Fee|Fee)", text) or (
        "Free" if re.search(r"\bfree\s+registration\b", text, re.I) else "not stated"
    )
    mode = _infer_mode(f"{text[:500]}\n{venue}\n{card.location_text}")

    return Event(
        event_name=event_name,
        organiser=organiser,
        type=_infer_event_type(f"{event_name}\n{text[:400]}", default="hackathon"),
        start_date=start_date,
        end_date=end_date,
        registration_deadline=reg_deadline,
        mode=mode,
        venue=venue,
        region=_infer_region(f"{venue}\n{organiser}\n{text}"),
        eligibility_text=elig_text,
        team_size=team_size,
        fee=fee,
        prize_pool=prize_pool,
        themes=_extract_themes(f"{event_name}\n{text}", card.themes_hint),
        event_url=page_url,
        registration_url=page_url,
        sources=[EventSource(platform="unstop", url=page_url)],
        retrieved_at=retrieved_at,
    )


def parse_generic_detail_page(
    *, platform: str, detail_page: dict[str, Any], card: ListingCard, retrieved_at: str
) -> Event:
    """Generic plain-rule detail parser for config-only future sources."""
    page_url = str(detail_page.get("final_url") or detail_page.get("url") or card.event_url).strip()
    title = str(detail_page.get("title") or "").strip() or card.event_name
    text = str(detail_page.get("text") or "").strip()
    return Event(
        event_name=title,
        organiser=_match_next_line(r"(?:Hosted by|Organised by|Organized by|Organiser)", text) or card.organiser,
        type=_infer_event_type(f"{title}\n{text[:400]}"),
        start_date=card.date_text,
        registration_deadline=_match_next_line(r"(?:Deadline|Apply by|Registration closes)", text) or "not stated",
        mode=_infer_mode(f"{card.location_text}\n{text[:600]}"),
        venue=_match_next_line(r"(?:Location|Venue|Address)", text) or card.location_text,
        region=_infer_region(f"{card.location_text}\n{text[:800]}"),
        eligibility_text=_match_next_line(r"(?:Eligibility|Open to|Who can apply)", text) or "not stated",
        team_size=_match_next_line(r"(?:Team size|Teams of)", text) or "not stated",
        fee=_match_next_line(r"(?:Fee|Entry fee|Registration fee|Ticket)", text) or "not stated",
        prize_pool=_match_next_line(r"(?:Prize pool|Prizes?|Total prize)", text) or "not stated",
        themes=_extract_themes(f"{title}\n{text[:1000]}", card.themes_hint),
        event_url=page_url,
        registration_url=page_url,
        sources=[EventSource(platform=platform, url=page_url)],
        retrieved_at=retrieved_at,
    )


DetailParser = Callable[..., Event]
DETAIL_PARSERS: dict[str, DetailParser] = {
    "luma": parse_luma_detail_page,
    "devfolio": parse_devfolio_detail_page,
    "unstop": parse_unstop_detail_page,
}


# ---------------------------------------------------------------------------
# Unified Source Adapter
# ---------------------------------------------------------------------------

def _fallback_agent_for_empty_page(
    client: TinyFishClient,
    platform: str,
    card: ListingCard,
    timeout_seconds: float | None,
) -> Event | None:
    goal = (
        f"1. Wait for this {platform} event page to load.\n"
        "2. Never click Register, Apply, Request to Join, or Sign In.\n"
        "3. If blocked or CAPTCHA, return {\"error\": \"blocked\"}.\n"
        "4. Return JSON with keys: event_name, organiser, date_text, location_text, eligibility_text, fee, prize_pool."
    )
    try:
        agent_resp, retrieved_at = client.run_agent(
            url=card.event_url,
            goal=goal,
            timeout_seconds=timeout_seconds,
            cache_tag=f"{platform}_detail_fallback",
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
            sources=[EventSource(platform=platform, url=card.event_url)],
            retrieved_at=retrieved_at,
        )
    except TinyFishClientError:
        return None


def extract_source(
    client: TinyFishClient,
    *,
    source: SourceConfig,
    listing_url: str | None = None,
    settings: dict[str, Any],
) -> tuple[list[Event], FailedSource | None]:
    """Unified adapter: runs listing step (fetch or agent) then batched detail Fetch step."""
    target_url = listing_url or source.url
    max_cards = int(settings.get("max_cards", 10))
    source_timeout = (settings.get("source_timeouts") or {}).get(source.name)

    # 1. Listing Step
    try:
        if source.listing == "fetch":
            fetch_data, listing_ts = client.fetch(
                [target_url],
                format="markdown",
                links=True,
                timeout_seconds=source_timeout,
            )
            if fetch_data.get("errors"):
                err_code = str(fetch_data["errors"][0].get("error") or "target_http_error")
                if err_code == "bot_blocked" and source.goal:
                    goal_text = (BASE_DIR / "goals" / source.goal).read_text(encoding="utf-8")
                    agent_resp, listing_ts = client.run_agent(
                        url=target_url,
                        goal=goal_text,
                        browser_profile="stealth",
                        timeout_seconds=source_timeout,
                        cache_tag=f"{source.name}_stealth",
                    )
                    cards = parse_agent_cards(agent_resp.get("result"))
                else:
                    return [], FailedSource(
                        name=source.name,
                        reason=plain_failure_reason(err_code),
                        code=err_code,
                    )
            else:
                page = (fetch_data.get("results") or [None])[0]
                if not page or not (page.get("text") or "").strip():
                    return [], FailedSource(
                        name=source.name,
                        reason=plain_failure_reason("empty_content"),
                        code="empty_content",
                    )
                if source.name == "devfolio":
                    cards = parse_devfolio_listing(page)
                else:
                    cards = parse_generic_fetch_listing(page, target_url)
        else:
            goal_path = BASE_DIR / "goals" / str(source.goal)
            goal_text = goal_path.read_text(encoding="utf-8")
            agent_resp, listing_ts = client.run_agent(
                url=target_url,
                goal=goal_text,
                timeout_seconds=source_timeout,
                cache_tag=f"{source.name}_agent",
            )
            cards = parse_agent_cards(agent_resp.get("result"))
    except TinyFishClientError as exc:
        return [], FailedSource(
            name=source.name,
            reason=plain_failure_reason(exc.code, str(exc)),
            code=exc.code,
        )
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        code = "no_events_found" if source.listing == "fetch" else "empty_agent_result"
        return [], FailedSource(
            name=source.name,
            reason=plain_failure_reason(code, str(exc)),
            code=code,
        )

    dedup_cards: list[ListingCard] = []
    seen_urls: set[str] = set()
    for card in cards:
        cleaned = _clean_url(card.event_url, target_url)
        if not cleaned or cleaned in seen_urls:
            continue
        seen_urls.add(cleaned)
        card.event_url = cleaned
        dedup_cards.append(card)
        if len(dedup_cards) >= max_cards:
            break

    if not dedup_cards:
        code = "no_events_found" if source.listing == "fetch" else "empty_agent_result"
        return [], FailedSource(
            name=source.name,
            reason=plain_failure_reason(code),
            code=code,
        )

    # 2. Detail Step (batched Fetch up to 10 URLs/call)
    detail_urls = [c.event_url for c in dedup_cards]
    try:
        fetch_resp, fetch_ts = client.fetch(
            detail_urls,
            format="markdown",
            links=True,
            timeout_seconds=source_timeout,
        )
    except TinyFishClientError as exc:
        return [], FailedSource(
            name=source.name,
            reason=plain_failure_reason(exc.code, str(exc)),
            code=exc.code,
        )

    pages_by_url: dict[str, dict[str, Any]] = {}
    for page in fetch_resp.get("results", []):
        for key in ("url", "final_url"):
            val = str(page.get(key) or "").strip()
            if val:
                pages_by_url[val] = page

    errors_by_url = {
        str(err.get("url") or "").strip(): str(err.get("error") or "empty_content")
        for err in fetch_resp.get("errors", [])
    }

    parser = DETAIL_PARSERS.get(source.name)
    events: list[Event] = []
    for card in dedup_cards:
        page = pages_by_url.get(card.event_url)
        if page is not None and (page.get("text") or "").strip():
            if parser is not None:
                events.append(parser(detail_page=page, card=card, retrieved_at=fetch_ts))
            else:
                events.append(
                    parse_generic_detail_page(
                        platform=source.name,
                        detail_page=page,
                        card=card,
                        retrieved_at=fetch_ts,
                    )
                )
            continue

        err_code = errors_by_url.get(card.event_url, "empty_content")
        if err_code == "empty_content" and client.reserve_fallback_slot():
            fb_event = _fallback_agent_for_empty_page(client, source.name, card, source_timeout)
            if fb_event is not None:
                events.append(fb_event)
                continue

        # Preserve listing card facts without inventing missing details
        events.append(
            Event(
                event_name=card.event_name,
                organiser=card.organiser,
                type=_infer_event_type(card.event_name),
                start_date=card.date_text,
                mode=card.mode_hint if card.mode_hint != "not stated" else _infer_mode(card.location_text),
                venue=card.location_text,
                region=_infer_region(card.location_text),
                themes=card.themes_hint or ["not stated"],
                event_url=card.event_url,
                registration_url=card.event_url,
                sources=[EventSource(platform=source.name, url=card.event_url)],
                retrieved_at=listing_ts,
            )
        )

    return events, None
