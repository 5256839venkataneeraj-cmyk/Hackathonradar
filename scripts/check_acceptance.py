"""Step 10: Automated acceptance suite checking RULES.md Section 17 and two-profile ranking."""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from radar.eligibility_ranking import evaluate_and_rank
from radar.input_profile import BASE_DIR, build_request, load_sources
from radar.models import Event, EventsOutput
from radar.normalisation import IST
from radar.pipeline import run_pipeline
from radar.tinyfish_client import TinyFishClient
from radar.verification import _is_date_passed, verify_events

_VALID_ELIGIBILITY_LABELS = {"eligible", "likely eligible", "not eligible", "unclear"}


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str


def check_event_volume_and_sources(output: EventsOutput) -> CheckResult:
    """Criterion 1: >= 15 distinct events from >= 3 sources, or explicit explanation."""
    sources_count = len(set(output.sources_used))
    names = [ev.event_name.strip().lower() for ev in output.events]
    distinct_count = len(set(names))
    if sources_count >= 3 and distinct_count >= 15:
        return CheckResult(
            "1. Volume & sources",
            True,
            f"{distinct_count} distinct events from {sources_count} sources ({', '.join(output.sources_used)}).",
        )
    if output.explanation and output.explanation.strip():
        return CheckResult(
            "1. Volume & sources",
            True,
            f"Fewer than 15 events or <3 sources, explained cleanly: {output.explanation}",
        )
    return CheckResult(
        "1. Volume & sources",
        False,
        f"Got {distinct_count} distinct events from {sources_count} sources without explanation.",
    )


def check_sample_links_consistent(
    events: list[Event],
    *,
    live: bool = False,
    seed: int = 42,
) -> tuple[CheckResult, dict[str, Any] | None]:
    """Criterion 2: 10 random registration links are valid and consistent with verification status."""
    if not events:
        return CheckResult("2. Ten random links", False, "No events available to sample."), None

    rng = random.Random(seed)
    sample = events if len(events) <= 10 else rng.sample(events, 10)
    cost_dump: dict[str, Any] | None = None

    if live:
        client = TinyFishClient(use_cache=False)
        verified_sample, ver_rows = verify_events(sample, client)
        cost_dump = client.cost.model_dump(mode="json")
        sample = verified_sample
        print("\n=== Live 10-Link Verification Sample ===")
        for row in ver_rows:
            print(f"  - {row.event_name} | status={row.status} | link_verified={row.link_verified} | {row.reason}")

    bad: list[str] = []
    for ev in sample:
        url = ev.registration_url
        if not isinstance(url, str) or not re.match(r"^https?://", url, re.IGNORECASE):
            bad.append(f"{ev.event_name}: invalid registration_url '{url}'")
            continue
        if ev.status == "open" and not ev.link_verified:
            bad.append(f"{ev.event_name}: status=open while link_verified=False")

    if bad:
        return CheckResult("2. Ten random links", False, "; ".join(bad)), cost_dump
    return (
        CheckResult(
            "2. Ten random links",
            True,
            f"Checked {len(sample)} random registration links ({'live ttl=0' if live else 'saved output'}); all valid and consistent.",
        ),
        cost_dump,
    )


def check_two_profiles(events: list[Event]) -> CheckResult:
    """Criterion 3: Two different profiles produce different, justified rankings."""
    if len(events) < 2:
        return CheckResult("3. Two-profile ranking", False, "Need at least 2 events to compare rankings.")

    req_a = build_request(
        interests=["ai/ml"],
        institution="VIT",
        year_of_study=1,
        team_size=1,
    )
    req_b = build_request(
        interests=["web", "design"],
        institution="VIT",
        year_of_study=3,
        team_size=2,
    )

    ranked_a, counts_a = evaluate_and_rank(events, req_a)
    ranked_b, counts_b = evaluate_and_rank(events, req_b)

    sig_a = [(ev.event_name, ev.match_score, ev.eligibility_label) for ev in ranked_a]
    sig_b = [(ev.event_name, ev.match_score, ev.eligibility_label) for ev in ranked_b]

    missing_reasons = [
        ev.event_name for ev in (ranked_a + ranked_b) if not ev.rank_reason or ev.rank_reason == "Ranking not evaluated yet."
    ]
    if missing_reasons:
        return CheckResult("3. Two-profile ranking", False, f"Missing rank_reason on: {missing_reasons[:3]}")

    print("\n=== Two-Profile Comparison (Top 5) ===")
    print(f"Profile A (AI/ML, 1st year, team=1) counts={counts_a}:")
    for idx, ev in enumerate(ranked_a[:5], start=1):
        print(f"  {idx}. {ev.event_name} [score={ev.match_score}, {ev.eligibility_label}] - {ev.rank_reason}")

    print(f"Profile B (Web+Design, 3rd year, team=2) counts={counts_b}:")
    for idx, ev in enumerate(ranked_b[:5], start=1):
        print(f"  {idx}. {ev.event_name} [score={ev.match_score}, {ev.eligibility_label}] - {ev.rank_reason}")

    if sig_a == sig_b:
        return CheckResult(
            "3. Two-profile ranking",
            False,
            "Profile A and Profile B produced identical rankings and scores.",
        )
    return CheckResult(
        "3. Two-profile ranking",
        True,
        "Profile A (AI/ML, year 1) and Profile B (web+design, year 3) produced distinct justified rankings.",
    )


def check_eligibility_and_no_expired_open(
    events: list[Event],
    *,
    now_ist: datetime | None = None,
) -> CheckResult:
    """Criterion 4: Every event has an eligibility label + reason; no expired event is open."""
    now = now_ist or datetime.now(IST)
    issues: list[str] = []
    for ev in events:
        if ev.eligibility_label not in _VALID_ELIGIBILITY_LABELS:
            issues.append(f"{ev.event_name}: invalid eligibility_label '{ev.eligibility_label}'")
        if not ev.eligibility_reason or ev.eligibility_reason.strip().lower() in {
            "not stated",
            "eligibility rules have not been evaluated yet.",
        }:
            issues.append(f"{ev.event_name}: missing evaluated eligibility_reason")
        passed, reason = _is_date_passed(ev, now)
        if passed and ev.status == "open":
            issues.append(f"{ev.event_name}: expired ({reason}) but status='open'")

    if issues:
        return CheckResult("4. Eligibility & expiry", False, "; ".join(issues[:5]))
    return CheckResult(
        "4. Eligibility & expiry",
        True,
        f"All {len(events)} events have eligibility labels/reasons and 0 expired events are marked open.",
    )


def check_no_hardcoded_events(root: Path = BASE_DIR) -> CheckResult:
    """Criterion 5: Config holds URLs/settings only; no hardcoded event data in config or frontend."""
    try:
        sources = load_sources()
        if not sources:
            return CheckResult("5. No hardcoded events", False, "config/sources.json is empty.")
        raw_sources = json.loads((root / "config" / "sources.json").read_text(encoding="utf-8"))
        for entry in raw_sources:
            extra_keys = set(entry.keys()) - {"name", "url", "listing", "goal"}
            if extra_keys:
                return CheckResult(
                    "5. No hardcoded events",
                    False,
                    f"Unexpected keys in config/sources.json: {sorted(extra_keys)}",
                )
        frontend_path = root / "frontend" / "index.html"
        if frontend_path.exists():
            html = frontend_path.read_text(encoding="utf-8")
            if '<div id="events-grid"' not in html or "fetch('/results/latest')" not in html:
                return CheckResult(
                    "5. No hardcoded events",
                    False,
                    "frontend/index.html is missing dynamic /results/latest loader.",
                )
    except Exception as exc:
        return CheckResult("5. No hardcoded events", False, f"Inspection error: {exc}")

    return CheckResult(
        "5. No hardcoded events",
        True,
        f"Verified {len(sources)} source URLs in config/sources.json and dynamic frontend loading.",
    )


def run_acceptance(
    *,
    output_path: Path | None = None,
    run_pipeline_first: bool = False,
    fresh: bool = False,
    live_links: bool = False,
) -> tuple[list[CheckResult], dict[str, Any] | None]:
    target = output_path or (BASE_DIR / "output" / "events.json")
    cost_dump: dict[str, Any] | None = None

    if run_pipeline_first or not target.exists():
        req = build_request(time_window_days=60, interests=[], mode="any")
        output, cost, _ = run_pipeline(req, fresh=fresh, output_path=target)
        cost_dump = cost.model_dump(mode="json")
    else:
        raw = json.loads(target.read_text(encoding="utf-8"))
        output = EventsOutput.model_validate(raw)

    results = [
        check_event_volume_and_sources(output),
    ]
    link_res, link_cost = check_sample_links_consistent(output.events, live=live_links)
    results.append(link_res)
    if link_cost is not None:
        cost_dump = link_cost
    results.append(check_two_profiles(output.events))
    results.append(check_eligibility_and_no_expired_open(output.events))
    results.append(check_no_hardcoded_events(BASE_DIR))
    return results, cost_dump


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check RULES.md Section 17 acceptance criteria.")
    parser.add_argument("--run", action="store_true", help="Run pipeline before checking acceptance.")
    parser.add_argument("--fresh", action="store_true", help="Bypass cache when used with --run.")
    parser.add_argument(
        "--live-links",
        action="store_true",
        help="Re-verify 10 random registration URLs live (ttl=0) via TinyFish.",
    )
    args = parser.parse_args(argv)

    results, cost_dump = run_acceptance(
        run_pipeline_first=args.run,
        fresh=args.fresh,
        live_links=args.live_links,
    )

    print("\n=== Acceptance Check Summary (RULES.md Section 17) ===")
    all_passed = True
    for res in results:
        tag = "PASS" if res.passed else "FAIL"
        print(f"[{tag}] {res.name}: {res.detail}")
        if not res.passed:
            all_passed = False

    if cost_dump is not None:
        print("\n=== Cost Summary ===")
        print(json.dumps(cost_dump, indent=2))

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
