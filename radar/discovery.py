"""Step 2 discovery: use TinySearch + TinyFetch to confirm Luma India tech listing URL."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from radar.input_profile import load_sources
from radar.tinyfish_client import TinyFishClient, TinyFishClientError

LUMA_HOSTS = {"lu.ma", "www.lu.ma", "luma.com", "www.luma.com"}
LUMA_SEARCH_QUERY = "luma.com/discover bengaluru OR new-delhi OR mumbai OR india tech events"
_SHORT_EVENT_SLUG_RE = re.compile(r"^[a-z0-9]{6,10}$")


def is_luma_listing_url(url: str) -> bool:
    """Return True for Luma discover/tag/calendar listing URLs; reject single-event slugs."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() not in LUMA_HOSTS:
        return False
    path = parsed.path.strip("/").lower()
    if not path or path.startswith(("signin", "login", "signup", "create", "pricing")):
        return False
    if path.startswith(("discover", "tag/", "calendar/")):
        return True
    if "/" not in path and _SHORT_EVENT_SLUG_RE.match(path) and any(ch.isdigit() for ch in path):
        return False
    return False


def discover_luma_listing(
    client: TinyFishClient,
    *,
    configured_url: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Confirm Luma listing URL via Search + Fetch without silently modifying config/sources.json."""
    config_url = configured_url or load_sources()["luma"]
    search_data, search_ts = client.search(
        LUMA_SEARCH_QUERY,
        location="IN",
        language="en",
        timeout_seconds=timeout_seconds,
    )

    discovered_candidates: list[str] = []
    for item in search_data.get("results", []):
        candidate = str(item.get("url") or "").strip()
        if is_luma_listing_url(candidate) and candidate not in discovered_candidates:
            discovered_candidates.append(candidate)

    differs_from_config = bool(
        discovered_candidates and discovered_candidates[0].rstrip("/") != config_url.rstrip("/")
    )

    # Always keep configured URL; verify it loads via free Fetch (without overwriting config)
    check_urls = [config_url] + [u for u in discovered_candidates if u != config_url][:2]
    confirmed_url = config_url
    fetch_ts = search_ts
    try:
        fetch_data, fetch_ts = client.fetch(
            check_urls,
            format="markdown",
            links=False,
            timeout_seconds=timeout_seconds,
        )
        for page in fetch_data.get("results", []):
            final_url = str(page.get("final_url") or page.get("url") or "").strip()
            if final_url and final_url.rstrip("/") == config_url.rstrip("/"):
                confirmed_url = final_url
                break
    except TinyFishClientError:
        # Let extraction report source failure if configured listing fails under timeout/block
        pass

    return {
        "configured_url": config_url,
        "confirmed_url": confirmed_url,
        "discovered_candidates": discovered_candidates,
        "differs_from_config": differs_from_config,
        "retrieved_at": fetch_ts,
    }
