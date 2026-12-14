"""CLI entry point: python -m radar.cli [options]."""

from __future__ import annotations

import argparse
import json
import sys

from radar.input_profile import build_request
from radar.pipeline import run_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hackathon Radar CLI")
    parser.add_argument("--days", type=int, default=60, help="Time window in days (default: 60)")
    parser.add_argument("--interests", type=str, default="", help="Comma-separated interest tags")
    parser.add_argument("--mode", type=str, default="any", help="any|online|hybrid|on-site")
    parser.add_argument("--region", type=str, default=None, help="Preferred region or city")
    parser.add_argument("--institution", type=str, default="VIT", help="Student institution")
    parser.add_argument("--year", type=int, default=1, help="Year of study")
    parser.add_argument("--team-size", type=int, default=1, help="Team size")
    parser.add_argument("--sources", type=str, default=None, help="Comma-separated source names")
    parser.add_argument("--fresh", action="store_true", help="Bypass disk cache")
    args = parser.parse_args(argv)

    try:
        request = build_request(
            time_window_days=args.days,
            interests=args.interests,
            mode=args.mode,
            region=args.region,
            institution=args.institution,
            year_of_study=args.year,
            team_size=args.team_size,
            sources=args.sources,
        )
        result, cost, notes = run_pipeline(request, fresh=args.fresh)
    except ValueError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 1

    for note in notes:
        print(note)

    print(f"Wrote output/events.json ({result.total_events} events, retrieved_at={result.retrieved_at})")
    if result.events:
        print("\n=== Top 5 Events ===")
        for idx, ev in enumerate(result.events[:5], start=1):
            print(
                f"{idx}. {ev.event_name} [score={ev.match_score}, {ev.eligibility_label}] "
                f"- {ev.rank_reason}"
            )
    if result.failed_sources:
        print("Failed sources:")
        for fs in result.failed_sources:
            print(f"  - {fs.name} [{fs.code}]: {fs.reason}")

    print("\n=== Cost Summary ===")
    print(json.dumps(cost.model_dump(mode="json"), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
