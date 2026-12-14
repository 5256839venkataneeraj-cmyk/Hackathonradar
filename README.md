# Hackathon Radar Backend

Live hackathon and tech-event finder for VIT students using only the official TinyFish Python SDK (`tinyfish`) and rule-based Python logic.

## Current Status

### Step 1 & Step 2
- `config/settings.json` (concurrency, staggered starts, per-source timeouts, card caps, CORS origins) and `config/sources.json` (source adapters: `name`, `url`, `listing`, optional `goal`).
- `radar/models.py` & `radar/input_profile.py`: Addendum request/event/output schemas (`"not stated"` for missing values).
- `radar/tinyfish_client.py`: wallet guard (reads balance and Agent rate dynamically; handles legacy 404), TinySearch, batched TinyFetch (`<= 10` URLs), TinyFish Agent, SHA-256 disk cache preserving original `retrieved_at`, semaphore concurrency cap (`<= 3`), stealth retry once on `bot_blocked`, `runs.list`/`runs.get` timeout recovery check, and cost counters.
- `scripts/step1_check.py`: Step 1 verification script.

### Step 3 (Luma, Devfolio, and Unstop Adapters)
- `radar/extraction.py`: unified adapter (`listing` + batched `detail` Fetch + `empty_content` Agent fallback cap) and `plain_failure_reason` mapping.
  - `luma`: `https://luma.com/discover/bengaluru` (`agent` listing via `goals/luma.txt` + detail `fetch`)
  - `devfolio`: `https://devfolio.co/hackathons` (`fetch` listing + detail `fetch`, skipping `Past`)
  - `unstop`: `https://unstop.com/hackathons` (`agent` listing via `goals/unstop.txt` + detail `fetch`)
- `radar/pipeline.py`: concurrent source runner (max 3 workers, staggered starts, per-source timeouts, failure isolation) writing combined `output/events.json`.
- `radar/cli.py`: `python -m radar.cli` with Addendum flags and cost summary (`peak_concurrency` included).

### Step 5 (Normalisation & De-duplication)
- `radar/normalisation.py`: converts dates to ISO-8601 IST (`Asia/Kolkata`, keeping date-only when no time exists), normalises `mode` (`online`/`hybrid`/`on-site`), classifies `type`, and de-duplicates with `rapidfuzz` (preserving all `sources` links, picking authoritative URLs, refusing edition/year mismatches, and reporting near-misses).
- `tests/test_normalisation.py`: unit + real-data idempotence tests.

### Step 6 (Eligibility & Ranking)
- `config/interests.json`: tag-to-keyword synonym map used for transparent rule-based matching.
- `radar/eligibility_ranking.py`: rule-based eligibility labelling (`eligible`, `likely eligible`, `not eligible`, `unclear` with one-sentence reasons) and 0–100 scoring (`interest` 50 + `urgency` 30 + `prize` 20, sorting `not eligible` last).
- `tests/test_eligibility_ranking.py`: exact eligibility cases, profile-dependent ranking, and determinism checks.

### Step 7 (Verification, `days_left`, & Status)
- `radar/verification.py`: freshly fetches every non-expired `registration_url` in batches of up to 10 using TinyFish's `ttl=0` option (and `bypass_cache=True`), computes `days_left` in IST, and sets `status` (`open`, `closed`, `cancelled`, `unverified`) and `link_verified`.
- `tests/test_verification.py`: unit tests for all Fetch error codes, closed/sold-out/cancelled/postponed signals, past deadlines, and the `2099-01-01` clock test.

### Step 8 (Exports: CSV, JSON, `.ics`)
- `radar/export.py`: writes `output/events.json`, `output/events.csv` (UTF-8 BOM, `; `-joined lists), and `output/events.ics` (RFC 5545 compliant by hand with `Asia/Kolkata` `VTIMEZONE`, folded lines, escaped punctuation, all-day + timed entries, deadline entries, and stable SHA-256 UIDs).
- `tests/test_export.py`: unit tests for CSV BOM/quoting, `.ics` folding/escaping/UID stability, and `VEVENT` counts.

### Step 9 (FastAPI Server)
- `radar/api.py`: `uvicorn radar.api:app` exposing `GET /` (serves `frontend/index.html`), `GET /health`, `POST /run` (SSE `source_status` + `result`, single-run `409` lock, `422` validation, `run_deadline_seconds` partial-result timeout), `GET /results/latest`, `GET /export/csv`, `/export/json`, `/export/ics`, and CORS from `config/settings.json`.
- `tests/test_api.py`: FastAPI `TestClient` contract tests (`200`, `404`, `409`, `422`, CORS, SSE streaming, downloads).

### Frontend UI (Stitch)
- `frontend/index.html`: Single-page UI built from the Stitch design system (`stitch/DESIGN.md`, `stitch/tokens.json`, `stitch/components/`, `stitch/hackathon-radar.html`), wired to `GET /results/latest`, `POST /run` (live SSE source progress + ranked event cards), and `/export/{csv,json,ics}`.

### Step 10 (Acceptance, Smoke Test, & Vercel Compatibility)
- `scripts/smoke_live.py`: runs one configured source (`devfolio` by default) end-to-end live through `run_pipeline` and prints real TinyFish results + cost counters.
- `scripts/check_acceptance.py`: verifies all `RULES.md` §17 acceptance criteria (event volume & sources, 10-link consistency, two-profile ranking difference, eligibility/expiry checks, no hardcoded events).
- `radar/api.py`: reads `CORS_ORIGINS` env var (falling back to `config/settings.json`) and supports `OUTPUT_DIR` with `/tmp` fallback on read-only filesystems.

## Setup (Windows PowerShell)

```powershell
cd d:\impdocs\hackathon-radar
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Put `TINYFISH_API_KEY=...` in `.env` (never commit `.env`).

## Run Commands (Step 3)

```powershell
# Run unit tests
python -m pytest -v

# Run individual sources or all three combined (writes output\events.json)
python -m radar.cli --sources devfolio
python -m radar.cli --sources unstop
python -m radar.cli

# Run a second time to verify 0 agent calls / 0 fetch URLs from disk cache
python -m radar.cli

# Run the web app (FastAPI + Stitch UI at http://127.0.0.1:8000/)
python -m uvicorn radar.api:app --reload

# Step 10: Run live single-source smoke check and acceptance suite
python scripts/smoke_live.py --source devfolio
python scripts/check_acceptance.py
```

*(Note: Custom `max_steps` is beta-gated at `https://agent.tinyfish.ai/beta`, so `use_step_cap` in `config/settings.json` stays `false` until enabled.)*

## Limitations

- **Source coverage:** Currently configured for 3 primary sources (`luma`, `devfolio`, `unstop`) capped at `max_cards=10` per source to keep scan latency and TinyFish Agent credit spend predictable.
- **Deterministic eligibility scope:** Eligibility is rule-based (no LLM). Pages with missing eligibility text, gender-restricted criteria (not in student profile), or host-approval screening are honestly labelled `"unclear"` with the original quote.
- **Anti-bot / login walls:** Pages returning `bot_blocked` (even after one stealth retry), `login_required`, or CAPTCHAs are marked `"unverified"` or reported in `failed_sources`—never bypassed.
- **Serverless / Vercel notes:** `CACHE_DIR` and `OUTPUT_DIR` fall back to the OS temp directory when the project root is read-only, and `run_deadline_seconds` (`240s`) bounds runtime before returning partial results. However, long-running SSE streams on serverless functions remain subject to host execution timeouts and ephemeral `/tmp` storage.

## Demo Notes

1. Start the server (`python -m uvicorn radar.api:app --reload`) and open `http://127.0.0.1:8000/`. Cached results from `output/events.json` load automatically with 0 TinyFish API calls.
2. Adjust interests (e.g. `AI/ML` for a `1st year` student vs `Web` + `Design` for a `3rd year` student) and click **Scan now** to show live SSE source status (`Waiting` → `Scanning` → `Done`/`Failed`) and updated rankings + `Why this rank` explanations.
3. Click **Export CSV**, **JSON**, or **Calendar** (`.ics`) to download verified results, or run `python scripts/check_acceptance.py` in the terminal to show all 5 acceptance checks passing.
