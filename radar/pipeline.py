"""Concurrent pipeline orchestration with staggered starts and per-source failure isolation."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from radar.discovery import discover_luma_listing
from radar.eligibility_ranking import evaluate_and_rank
from radar.extraction import extract_source, plain_failure_reason
from radar.input_profile import BASE_DIR, load_settings, resolve_requested_sources
from radar.models import CostSummary, Event, EventsOutput, FailedSource, RadarRequest, SourceConfig
from radar.normalisation import IST, normalise_and_dedup
from radar.tinyfish_client import TinyFishClient, TinyFishClientError
from radar.verification import VerificationRow, verify_events


def _parse_iso_date_only(value: str) -> date | None:
    if not value or value == "not stated":
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", value)
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def filter_events(
    events: list[Event],
    request: RadarRequest,
    *,
    today: date | None = None,
) -> list[Event]:
    """Filter normalised events by IST time window and requested mode."""
    ref_today = today or datetime.now(IST).date()
    cutoff = ref_today + timedelta(days=request.time_window_days)
    kept: list[Event] = []

    for ev in events:
        if request.mode != "any" and ev.mode != request.mode:
            continue

        start_d = _parse_iso_date_only(ev.start_date)
        end_d = _parse_iso_date_only(ev.end_date)

        if start_d is None and end_d is None:
            kept.append(ev)
            continue

        effective_end = end_d if end_d is not None else start_d
        if effective_end is not None and effective_end < ref_today:
            continue

        if start_d is not None and start_d > cutoff:
            continue

        kept.append(ev)

    return kept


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

    norm_report = normalise_and_dedup(all_events)
    all_events = filter_events(norm_report.events, request)
    all_events, ver_rows = verify_events(all_events, client)
    all_events, label_counts = evaluate_and_rank(all_events, request)

    if ver_rows:
        sample = ver_rows[:10] if len(ver_rows) <= 10 else __import__("random").sample(ver_rows, 10)
        notes.append("=== Verification Sample (10 random events) ===")
        for row in sample:
            notes.append(
                f"  - {row.event_name} | status={row.status} | link_verified={row.link_verified} | {row.reason}"
            )

    notes.append(
        f"Normalisation: events before={norm_report.events_before}, "
        f"merged pairs={norm_report.merged_pairs}, events after={norm_report.events_after}, "
        f"after window/mode filter={len(all_events)}"
    )
    notes.append(
        "Eligibility counts: "
        f"eligible={label_counts['eligible']}, "
        f"likely eligible={label_counts['likely eligible']}, "
        f"not eligible={label_counts['not eligible']}, "
        f"unclear={label_counts['unclear']}"
    )
    notes.append(f"lost links: {norm_report.lost_links}")
    if norm_report.merges:
        for idx, m in enumerate(norm_report.merges[:3], start=1):
            notes.append(
                f"Merge #{idx} (score={m.score}): '{m.before_a['event_name']}' + "
                f"'{m.before_b['event_name']}' -> '{m.after['event_name']}' "
                f"(sources={len(m.after['sources'])})"
            )
    else:
        notes.append("Real merges: 0 (no cross-platform duplicates in current set).")

    if norm_report.near_misses:
        for nm in norm_report.near_misses[:10]:
            notes.append(
                f"Near-miss refused ({nm.score}): '{nm.event_a}' vs '{nm.event_b}' [{nm.reason}]"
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
        retrieved_at=client.now_ist_iso() if all_events else (latest_retrieved_at or client.now_ist_iso()),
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
