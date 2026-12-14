"""Pipeline orchestration for Step 2 (Luma end to end) writing output/events.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from radar.discovery import discover_luma_listing
from radar.extraction import extract_luma
from radar.input_profile import BASE_DIR, load_settings, resolve_requested_sources
from radar.models import CostSummary, Event, EventsOutput, FailedSource, RadarRequest
from radar.tinyfish_client import TinyFishClient, TinyFishClientError


def run_pipeline(
    request: RadarRequest,
    *,
    fresh: bool = False,
    output_path: Path | None = None,
) -> tuple[EventsOutput, CostSummary, list[str]]:
    """Run discovery -> extraction for requested sources and write output/events.json."""
    settings = load_settings()
    target_sources = resolve_requested_sources(request)
    notes: list[str] = []

    try:
        client = TinyFishClient(use_cache=True, fresh=fresh, settings=settings)
        client.check_wallet()
    except TinyFishClientError as exc:
        failed = [FailedSource(name=src, reason=str(exc), code=exc.code) for src in target_sources]
        result = EventsOutput(
            retrieved_at=TinyFishClient.now_ist_iso(),
            request=request.model_dump(mode="json"),
            total_events=0,
            sources_used=[],
            failed_sources=failed,
            events=[],
            explanation=f"Run aborted before extraction: {exc}",
        )
        _write_output_file(result, output_path)
        return result, CostSummary(), notes

    all_events: list[Event] = []
    sources_used: list[str] = []
    failed_sources: list[FailedSource] = []
    latest_retrieved_at: str | None = None

    for source_name, source_url in target_sources.items():
        if source_name == "luma":
            luma_timeout = (settings.get("source_timeouts") or {}).get("luma")
            try:
                disc = discover_luma_listing(
                    client,
                    configured_url=source_url,
                    timeout_seconds=luma_timeout,
                )
            except TinyFishClientError as exc:
                failed_sources.append(FailedSource(name="luma", reason=str(exc), code=exc.code))
                continue

            if disc.get("differs_from_config"):
                notes.append(
                    f"Discovery note: TinySearch top Luma URL ({disc['discovered_candidates'][0]}) "
                    f"differs from config/sources.json ({disc['configured_url']}); kept config URL."
                )

            events, luma_failures = extract_luma(
                client,
                listing_url=disc["confirmed_url"],
                settings=settings,
            )
            if events:
                all_events.extend(events)
                sources_used.append("luma")
                latest_retrieved_at = events[0].retrieved_at
            failed_sources.extend(luma_failures)
        else:
            failed_sources.append(
                FailedSource(
                    name=source_name,
                    reason=f"Source '{source_name}' adapter is not implemented yet.",
                    code="not_implemented",
                )
            )

    explanation: str | None = None
    if len(all_events) == 0:
        explanation = "0 events collected. Check failed_sources for details."
    elif len(all_events) < 15:
        explanation = (
            f"Only {len(all_events)} events returned because Step 2 currently queries Luma only "
            f"(max_cards={settings.get('max_cards', 10)})."
        )

    result = EventsOutput(
        retrieved_at=latest_retrieved_at or client.now_ist_iso(),
        request=request.model_dump(mode="json"),
        total_events=len(all_events),
        sources_used=sources_used,
        failed_sources=failed_sources,
        events=all_events,
        explanation=explanation,
    )
    _write_output_file(result, output_path)
    return result, client.cost, notes


def _write_output_file(result: EventsOutput, output_path: Path | None) -> Path:
    dest = output_path or (BASE_DIR / "output" / "events.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = result.model_dump(mode="json", exclude_none=True)
    dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return dest
