"""Concurrent pipeline orchestration with staggered starts and per-source failure isolation."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any

from radar.discovery import discover_luma_listing
from radar.extraction import extract_source, plain_failure_reason
from radar.input_profile import BASE_DIR, load_settings, resolve_requested_sources
from radar.models import CostSummary, Event, EventsOutput, FailedSource, RadarRequest, SourceConfig
from radar.tinyfish_client import TinyFishClient, TinyFishClientError


def _run_one_source(
    client: TinyFishClient,
    source: SourceConfig,
    stagger_index: int,
    settings: dict[str, Any],
) -> tuple[str, list[Event], FailedSource | None, str | None]:
    """Run discovery (if applicable) and extraction for a single source with staggered start."""
    stagger = float(settings.get("stagger_seconds", 1.5))
    if stagger_index > 0 and stagger > 0:
        time.sleep(stagger_index * stagger)

    listing_url = source.url
    note: str | None = None
    source_timeout = (settings.get("source_timeouts") or {}).get(source.name)

    if source.name == "luma":
        try:
            disc = discover_luma_listing(
                client,
                configured_url=source.url,
                timeout_seconds=source_timeout,
            )
            listing_url = disc["confirmed_url"]
            if disc.get("differs_from_config"):
                note = (
                    f"Discovery note: TinySearch top Luma URL ({disc['discovered_candidates'][0]}) "
                    f"differs from config/sources.json ({disc['configured_url']}); kept config URL."
                )
        except TinyFishClientError as exc:
            return source.name, [], FailedSource(
                name=source.name,
                reason=plain_failure_reason(exc.code, str(exc)),
                code=exc.code,
            ), None

    events, failed = extract_source(
        client,
        source=source,
        listing_url=listing_url,
        settings=settings,
    )
    return source.name, events, failed, note


def run_pipeline(
    request: RadarRequest,
    *,
    fresh: bool = False,
    output_path: Path | None = None,
) -> tuple[EventsOutput, CostSummary, list[str]]:
    """Run requested sources concurrently (max 3), isolate failures, and write output/events.json."""
    settings = load_settings()
    target_sources = resolve_requested_sources(request)
    notes: list[str] = []

    try:
        client = TinyFishClient(use_cache=True, fresh=fresh, settings=settings)
        # Check wallet once at startup if any requested source uses Agent (or to detect 401/404)
        client.check_wallet()
        if client.legacy_wallet_notice:
            notes.append(client.legacy_wallet_notice)
    except TinyFishClientError as exc:
        if exc.code != "INSUFFICIENT_CREDITS":
            failed = [
                FailedSource(name=src, reason=plain_failure_reason(exc.code, str(exc)), code=exc.code)
                for src in target_sources
            ]
            result = EventsOutput(
                retrieved_at=TinyFishClient.now_ist_iso(),
                request=request.model_dump(mode="json"),
                total_events=0,
                sources_used=[],
                failed_sources=failed,
                events=[],
                explanation=f"Run stopped before extraction: {exc}",
            )
            _write_output_file(result, output_path)
            return result, CostSummary(), notes
        # If wallet balance is low, Fetch-only sources can still proceed while Agent sources fail cleanly.
        notes.append("Wallet balance too low for Agent calls; Fetch-only sources will still run.")

    all_events: list[Event] = []
    sources_used: list[str] = []
    failed_sources: list[FailedSource] = []
    latest_retrieved_at: str | None = None

    max_workers = max(1, min(int(settings.get("max_concurrency", 3)), len(target_sources)))
    default_timeout = float(settings.get("agent_timeout_seconds", 180)) + 30.0
    source_timeouts = settings.get("source_timeouts") or {}

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            source.name: (
                pool.submit(_run_one_source, client, source, idx, settings),
                float(source_timeouts.get(source.name, default_timeout)) + idx * float(settings.get("stagger_seconds", 1.5)) + 10.0,
            )
            for idx, source in enumerate(target_sources.values())
        }

        for name, (future, wait_limit) in futures.items():
            try:
                _, events, failed, note = future.result(timeout=wait_limit)
                if note:
                    notes.append(note)
                if events:
                    all_events.extend(events)
                    sources_used.append(name)
                    latest_retrieved_at = events[0].retrieved_at
                if failed is not None:
                    failed_sources.append(failed)
            except FutureTimeoutError:
                failed_sources.append(
                    FailedSource(name=name, reason=plain_failure_reason("timeout"), code="timeout")
                )
            except Exception as exc:
                failed_sources.append(
                    FailedSource(name=name, reason=str(exc), code="unexpected_error")
                )

    explanation: str | None = None
    if len(all_events) == 0:
        explanation = "0 events collected. Check failed_sources for details."
    elif len(all_events) < 15:
        explanation = (
            f"Only {len(all_events)} events collected from {', '.join(sources_used) or 'none'} "
            f"(max_cards={settings.get('max_cards', 10)} per source)."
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
