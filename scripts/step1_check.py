"""Step 1 verification script: wallet check, 1 Search, 1 Fetch, and 1 Luma Agent call."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from radar.input_profile import load_sources
from radar.tinyfish_client import TinyFishClient, TinyFishClientError


def main() -> int:
    parser = argparse.ArgumentParser(description="Step 1 TinyFish check (no cache).")
    parser.add_argument(
        "--use-step-cap",
        action="store_true",
        default=None,
        help="Send AgentConfig(max_steps<=10) (requires agent.tinyfish.ai/beta).",
    )
    args = parser.parse_args()

    try:
        client = TinyFishClient(use_cache=False)

        print(f"IST runtime timestamp: {client.now_ist_iso()}")

        print("\n=== (a) Wallet Balance ===")
        wallet = client.check_wallet()
        print(json.dumps(wallet, indent=2, default=str))

        print("\n=== (b) TinySearch: upcoming hackathons in India ===")
        search_resp, _ = client.search("upcoming hackathons in India", location="IN", language="en")
        print(json.dumps(search_resp, indent=2, ensure_ascii=False, default=str))

        results = search_resp.get("results") or []
        if not results:
            print("Search returned 0 results.", file=sys.stderr)
            return 1

        first_url = results[0]["url"]
        print(f"\n=== (c) TinyFetch: {first_url} ===")
        fetch_resp, _ = client.fetch([first_url], format="markdown", links=False)
        print(json.dumps(fetch_resp, indent=2, ensure_ascii=False, default=str))

        sources = load_sources()
        luma_url = sources["luma"]
        luma_goal = (PROJECT_ROOT / "goals" / "luma.txt").read_text(encoding="utf-8")
        print(f"\n=== (d) TinyFish Agent on Luma: {luma_url} ===")
        agent_resp, _ = client.run_agent(
            url=luma_url,
            goal=luma_goal,
            step_cap=10,
            use_step_cap=args.use_step_cap,
        )
        print(json.dumps(agent_resp, indent=2, ensure_ascii=False, default=str))

        print("\n=== Cost Summary ===")
        print(json.dumps(client.cost.model_dump(mode="json"), indent=2))
        return 0
    except TinyFishClientError as exc:
        # Print a plain error message with no traceback (handles wrong-key 401 cleanly)
        print(f"ERROR ({exc.code}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
