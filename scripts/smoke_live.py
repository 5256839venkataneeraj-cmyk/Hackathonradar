"""Step 10: Run one configured source end-to-end live through the shared pipeline."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from radar.input_profile import build_request
from radar.pipeline import run_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live end-to-end smoke check for one source.")
    parser.add_argument(
        "--source",
        type=str,
        default="devfolio",
        help="Configured source name to run live (default: devfolio).",
    )
    parser.add_argument(
        "--no-fresh",
        action="store_true",
        help="Allow disk cache hits instead of forcing fresh extraction.",
    )
    args = parser.parse_args(argv)

    request = build_request(
        time_window_days=60,
        interests=["ai/ml"],
        sources=[args.source],
    )
    smoke_out = Path(tempfile.gettempdir()) / "hackathon-radar-smoke" / "events.json"
    smoke_out.parent.mkdir(parents=True, exist_ok=True)
    result, cost, notes = run_pipeline(request, fresh=not args.no_fresh, output_path=smoke_out)

    for note in notes:
        print(note)

    print(f"\n=== Smoke Live Result ({args.source}) ===")
    print(f"retrieved_at={result.retrieved_at} total_events={result.total_events}")
    print(f"sources_used={result.sources_used}")
    if result.explanation:
        print(f"explanation={result.explanation}")

    if result.events:
        print("\nTop 5 events:")
        for idx, ev in enumerate(result.events[:5], start=1):
            print(
                f"  {idx}. {ev.event_name} | status={ev.status} | verified={ev.link_verified} "
                f"| elig={ev.eligibility_label} | score={ev.match_score} | url={ev.registration_url}"
            )

    if result.failed_sources:
        print("\nFailed sources:")
        for fs in result.failed_sources:
            print(f"  - {fs.name} [{fs.code}]: {fs.reason}")

    print("\n=== Cost Summary ===")
    print(json.dumps(cost.model_dump(mode="json"), indent=2))

    if args.source.strip().lower() not in result.sources_used and result.failed_sources:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
