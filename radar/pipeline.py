"""Concurrent pipeline orchestration with staggered starts, global deadline, and callbacks."""

from __future__ import annotations

import json
import random
import re
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from radar.discovery import discover_luma_listing
from radar.eligibility_ranking import evaluate_and_rank
from radar.export import export_all
from radar.extraction import extract_source, plain_failure_reason
from radar.input_profile import BASE_DIR, load_settings, resolve_requested_sources
from radar.models import CostSummary, Event, EventsOutput, FailedSource, RadarRequest, SourceConfig
from radar.normalisation import IST, normalise_and_dedup
from radar.tinyfish_client import TinyFishClient, TinyFishClientError
from radar.verification import verify_events

StatusCallback = Callable[[dict[str, str]], None]


def _emit_status(callback: StatusCallback | None, source: str, state: str, detail: str) -> None:
    if callback is not None:
        callback({"source": source, "state": state, "detail": detail})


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


def _matches_region(ev: Event, raw_region: str | None) -> bool:
    if not raw_region or not raw_region.strip():
        return True
    query = raw_region.strip().lower()
    aliases = {query}
    if query == "bangalore":
        aliases.add("bengaluru")
    elif query == "bengaluru":
        aliases.add("bangalore")
    haystack = " ".join(
        val.lower()
        for val in (ev.region, ev.venue)
        if val and val.strip().lower() != "not stated"
    )
    if not haystack:
        return False
    return any(alias in haystack for alias in aliases)


def filter_events(
    events: list[Event],
    request: RadarRequest,
    *,
    today: date | None = None,
) -> list[Event]:
    """Filter normalised events by IST time window, mode, and optional region."""
    ref_today = today or datetime.now(IST).date()
    cutoff = ref_today + timedelta(days=request.time_window_days)
    kept: list[Event] = []

    for ev in events:
        if request.mode != "any" and ev.mode != request.mode:
            continue
        if not _matches_region(ev, request.region):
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
    status_callback: StatusCallback | None = None,
) -> tuple[str, list[Event], FailedSource | None, str | None]:
    """Run discovery (if applicable) and extraction for a single source with staggered start."""
    stagger = float(settings.get("stagger_seconds", 1.5))
    if stagger_index > 0 and stagger > 0:
        time.sleep(stagger_index * stagger)

    _emit_status(status_callback, source.name, "scanning", f"scanning {source.url}")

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
            return (
                source.name,
                [],
                FailedSource(
                    name=source.name,
                    reason=plain_failure_reason(exc.code, str(exc)),
                    code=exc.code,
                ),
                None,
            )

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
    status_callback: StatusCallback | None = None,
) -> tuple[EventsOutput, CostSummary, list[str]]:
    """Run full pipeline (extract -> normalise -> filter -> verify -> rank -> export)."""
    settings = load_settings()
    target_sources = resolve_requested_sources(request)
    notes: list[str] = []
    out_file = output_path or (BASE_DIR / "output" / "events.json")
    deadline_seconds = float(settings.get("run_deadline_seconds", 240))
    deadline_at = time.monotonic() + deadline_seconds

    for source_name in target_sources:
        _emit_status(status_callback, source_name, "waiting", "queued")

    try:
        client = TinyFishClient(use_cache=True, fresh=fresh, settings=settings)
        client.check_wallet()
        if client.legacy_wallet_notice:
            notes.append(client.legacy_wallet_notice)
    except TinyFishClientError as exc:
        if exc.code != "INSUFFICIENT_CREDITS":
            reason = plain_failure_reason(exc.code, str(exc))
            failed = [FailedSource(name=src, reason=reason, code=exc.code) for src in target_sources]
            for src in target_sources:
                _emit_status(status_callback, src, "failed", reason)
            result = EventsOutput(
                retrieved_at=TinyFishClient.now_ist_iso(),
                request=request.model_dump(mode="json"),
                total_events=0,
                sources_used=[],
                failed_sources=failed,
                events=[],
                explanation=f"Run stopped before extraction: {reason}",
            )
            export_all(result, out_file.parent)
            return result, CostSummary(), notes
        notes.append("Wallet balance too low for Agent calls; Fetch-only sources will still run.")

    all_events: list[Event] = []
    sources_used: list[str] = []
    failed_sources: list[FailedSource] = []
    latest_retrieved_at: str | None = None

    max_workers = max(1, min(int(settings.get("max_concurrency", 3)), len(target_sources)))
    source_timeouts = settings.get("source_timeouts") or {}
    default_timeout = float(settings.get("agent_timeout_seconds", 180))

    pool = ThreadPoolExecutor(max_workers=max_workers)
    future_to_name: dict[Future[Any], str] = {}
    future_deadlines: dict[Future[Any], float] = {}
    try:
        for idx, source in enumerate(target_sources.values()):
            fut = pool.submit(_run_one_source, client, source, idx, settings, status_callback)
            future_to_name[fut] = source.name
            per_src = float(source_timeouts.get(source.name, default_timeout)) + idx * float(
                settings.get("stagger_seconds", 1.5)
            )
            future_deadlines[fut] = time.monotonic() + per_src + 10.0

        pending = set(future_to_name.keys())
        while pending:
            remaining_global = deadline_at - time.monotonic()
            if remaining_global <= 0:
                break
            wait_step = min(remaining_global, 0.5)
            done, pending = wait(pending, timeout=wait_step, return_when=FIRST_COMPLETED)

            for fut in done:
                name = future_to_name[fut]
                try:
                    _, events, failed, note = fut.result()
                    if note:
                        notes.append(note)
                    if events:
                        all_events.extend(events)
                        sources_used.append(name)
                        latest_retrieved_at = events[0].retrieved_at
                    if failed is not None:
                        failed_sources.append(failed)
                        _emit_status(status_callback, name, "failed", failed.reason)
                    else:
                        _emit_status(status_callback, name, "done", f"{len(events)} events")
                except Exception as exc:
                    msg = str(exc)
                    failed_sources.append(FailedSource(name=name, reason=msg, code="unexpected_error"))
                    _emit_status(status_callback, name, "failed", msg)

            # Check per-source timeouts for still-pending futures
            now_mono = time.monotonic()
            for fut in list(pending):
                if now_mono >= future_deadlines[fut]:
                    pending.remove(fut)
                    fut.cancel()
                    name = future_to_name[fut]
                    failed_sources.append(
                        FailedSource(name=name, reason=plain_failure_reason("timeout"), code="timeout")
                    )
                    _emit_status(status_callback, name, "failed", plain_failure_reason("timeout"))

        # Any sources still unfinished when global run_deadline_seconds hits are marked timed out
        for fut in pending:
            fut.cancel()
            name = future_to_name[fut]
            failed_sources.append(FailedSource(name=name, reason="timed out", code="timeout"))
            _emit_status(status_callback, name, "failed", "timed out")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    norm_report = normalise_and_dedup(all_events)
    all_events = filter_events(norm_report.events, request)

    if time.monotonic() < deadline_at and all_events:
        all_events, ver_rows = verify_events(all_events, client)
    else:
        ver_rows = []
        if all_events:
            notes.append("Global run_deadline_seconds reached; skipped live verification on partial results.")

    all_events, label_counts = evaluate_and_rank(all_events, request)

    if ver_rows:
        sample = ver_rows[:10] if len(ver_rows) <= 10 else random.sample(ver_rows, 10)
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
    exports = export_all(result, out_file.parent)
    ics_stats = exports["ics_stats"]
    notes.append(
        f"Exports: wrote {exports['csv'].name} ({result.total_events} rows) and "
        f"{exports['ics'].name} (dated={ics_stats.dated_events}, deadlines={ics_stats.deadline_events}, "
        f"VEVENTs={ics_stats.total_vevents}, skipped_no_start={ics_stats.skipped_no_start})"
    )
    return result, client.cost, notes
