# RULES.md: Hackathon Radar BACKEND (TinyFish x GDG Build Day)

> Project rules for the coding assistant. Re-read this file at the start of every session and before every step.
> TinyFish facts below were taken from the official docs on 2026-12-14. If the live docs differ, the docs win and the assistant must tell me.

---

## 0. My setup

- OS: Windows, PowerShell. Python version: **3.11.9 (`py -3.11`)**
- Project folder: `d:\impdocs\hackathon-radar` (inside open workspace `d:\impdocs`). Touch nothing outside it.
- I am a solo student, beginner-to-intermediate. Explain simply.
- I created `.env` myself with `TINYFISH_API_KEY` only. Never print, log, echo, or ask me to paste any key.
- **TinyFish is the ONLY external AI/web service this project may use.** No Gemini, OpenAI, Anthropic or any other LLM/AI API, and no other paid third-party API. All reasoning (eligibility, matching, ranking, de-duplication) is rule-based Python code. Free open-source Python libraries are fine.
- The TinyFish MCP may be connected in this IDE. It can be used while coding to inspect real responses, but the backend itself must call TinyFish at runtime from Python using the official SDK.
- "Today" is always computed at runtime in IST (Asia/Kolkata). Never hardcode dates.

## 1. What we are building

A backend that finds upcoming hackathons and tech events a VIT student can actually join.

It collects from Devfolio, Unstop, Luma and at least 3 more college/community sources, de-duplicates, labels eligibility for the student's profile with a reason, verifies registration links at run time, ranks results with explanations, and exports CSV, JSON and .ics.

It exposes a small FastAPI API for the frontend I will build myself. Event data must come from live TinyFish calls only.

## 2. Hard rules (any violation = disqualification)

1. **No hardcoded or fake events** anywhere in the application path (code, config, data files, UI payloads). Config holds source URLs and settings only.
2. **Never invent values.** Missing = `"not stated"`. Eligibility that the source text does not settle = `"unclear"`.
3. A closed, past, cancelled or unverifiable event is **never shown as open**.
4. **Read-only.** Never log in, register, apply, buy, or bypass CAPTCHAs/logins. A blocked source is reported as failed with a reason. Using TinyFish's documented stealth/proxy settings is allowed; defeating a CAPTCHA is not.
5. Secrets only in environment variables. `.env` must be in `.gitignore` before the first commit.
6. Different profiles/interests must produce different rankings.
7. README claims only what actually works. Never fabricate output to look finished; show me real output of real calls at every step.
8. **TinyFish only.** No other AI/LLM or paid external service (see section 0). Eligibility and matching are rule-based, and when the rules cannot decide, the answer is `unclear`.

## 3. TinyFish facts

Read before coding:

- https://docs.tinyfish.ai/for-coding-agents
- https://docs.tinyfish.ai/llms-full.txt
- https://docs.tinyfish.ai/agent-api/reference.md
- https://docs.tinyfish.ai/prompting-guide.md
- https://docs.tinyfish.ai/anti-bot-guide

Do not guess parameters from memory.

- **SDK:** `pip install -U tinyfish`; `from tinyfish import TinyFish, BrowserProfile, ProxyConfig, ProxyCountryCode, CompleteEvent, RunStatus`. The client reads `TINYFISH_API_KEY` from the environment. Check the docs for supported Python versions and for any async client (`AsyncTinyFish`).
- **Search:** `client.search.query("...", location="IN", language="en")` returns ranked results (position, site_name, title, url, snippet). Params include `recency_minutes`, `after_date`/`before_date` (YYYY-MM-DD; do not combine recency with dates). Typical 1-3s, use a 10s timeout. Free up to 12,000 requests/day.
- **Fetch:** `client.fetch.get_contents(urls=[...], format="markdown"|"html"|"json")`, up to 10 URLs per call, returns `results[]` (url, final_url, title, description, published_date, text, ...) and `errors[]`.
  - Per-URL error codes: `page_not_found`, `bot_blocked`, `login_required`, `timeout`, `target_unreachable`, `target_http_error`, `empty_content`, `invalid_url`, and more.
  - Use a client timeout of about 150s.
  - Default behaviour may return cached content: use `ttl=0` when a live fetch is needed (verification).
  - Free up to 1,000 URLs/day.
- **Agent:** `client.agent.run(url=..., goal=...)` (sync, about 15-60s typical), `client.agent.stream(...)` (progress and live `streaming_url` events), `client.agent.queue(...)` plus `client.runs.get(run_id)` for polling.
  - Sync runs stop after 10 minutes; runs time out at 20.
  - Costs about $0.016 per step from a wallet (minimum top-up $10).
  - Use a max-steps limit (`agent_config=AgentConfig(max_steps=...)`, 1-500; beta-gated at `agent.tinyfish.ai/beta` per live docs).
- `output_schema` may be gated by account entitlement. Do not depend on it: ask for JSON in the goal and validate the result yourself with pydantic.
- **`COMPLETED` does not mean success.** Validate every agent result: reject empty results, all-null fields, and text containing signals like captcha / blocked / access denied / could not / unable to.
- **Errors to handle:**
  - 401 (key)
  - 402 `INSUFFICIENT_CREDITS` (non-retryable: stop and tell me to top up)
  - 403 `FORBIDDEN`
  - 429 `RATE_LIMIT_EXCEEDED` (the SDK auto-retries 429/5xx; respect that)
  - run `FAILED` / `CANCELLED`
  - If an agent call errors or times out client-side, the run may still be executing: check it with `client.runs.get` before retrying. Never blind-retry.
- **Wallet:** check the balance at startup (`client.wallet.get()` or `GET /v1/wallet`; it can return 404 `FEATURE_NOT_AVAILABLE` on legacy accounts, so handle that). Refuse to start agent work if the balance is too low and say why.
- TinyFish does not throttle by domain, so we must: max 3 concurrent tasks, staggered starts per site.
- Do **NOT** use TinySet (about $0.10 per row) or TinyResearch ($2+ per run). TinyMonitor is a stretch goal only.
- **Raw REST fallback** (only if the SDK is unusable): `POST https://agent.tinyfish.ai/v1/automation/run-sse` (X-API-Key header), `GET https://api.search.tinyfish.ai`, `POST https://api.fetch.tinyfish.ai`.

## 4. Cost and reliability design (judged: "sensible economy of calls")

Three tiers, cheapest first:

1. **Search (free):** discover candidate listing pages and extra sources, confirm URLs.
2. **Fetch (free within allowance):** read event detail pages and registration pages in batches of up to 10 URLs. Always try Fetch first for any page that needs no interaction.
3. **Agent (paid):** ONLY for listing pages that need scrolling, filtering, "load more" or pagination (expected: Devfolio, Unstop, Luma listings), and as a fallback for a detail page when Fetch returns `empty_content` or `bot_blocked` and the event is worth it.

Rules:

- Config: `MAX_AGENT_STEPS_PER_CALL`, `MAX_AGENT_CALLS_PER_RUN`, `MAX_EVENTS_PER_SOURCE`, `RUN_DEADLINE_SECONDS` (default 240). Conservative defaults. Stop a source when its cap is hit and report "capped", not "failed".
- Cache every TinyFish response on disk (JSON) keyed by a hash of (call type + URL + goal/params), with `retrieved_at`. Cache directory comes from env `CACHE_DIR` (default `./cache`). A `--fresh` / `fresh=true` flag bypasses the cache. Verification always uses `ttl=0` and never reads the cache.
- Every run prints and returns a cost summary: number of search calls, fetch URLs, agent calls, agent steps, estimated agent spend (steps x $0.016), cache hits.
- Global deadline: when `RUN_DEADLINE_SECONDS` is reached, stop starting new work, finish what is in flight if possible, and return PARTIAL results with the unfinished sources marked `timed_out`. Never hang.
- Each source runs in its own task with its own timeout. One failure never stops the others.
- Retry only transient failures (timeouts, 5xx), at most once, never on 401/402/403, `login_required` or `page_not_found`.

## 5. Sources (config holds URLs only, never events)

- **Devfolio** listing: https://devfolio.co/hackathons (verify what the open/upcoming listing URL is)
- **Unstop** listing: https://unstop.com/hackathons (a live listing that likely needs a real browser, so use Agent)
- **Luma:** find the current discover/events URL for tech events in India with TinySearch and verify it loads (the domain may be lu.ma or luma.com).
- **Three extra sources:** I will give the URLs. Candidates to test: Hack2Skill (hack2skill.com), HackerEarth challenges, GDG community events pages, IEEE events pages, VIT's own event pages.
  - Test each candidate with a free Fetch first and tell me which are readable.
  - Prefer plain-text pages. Avoid sources whose details sit only in poster images or PDFs, and say so.

Agent goal templates live in their own files, written per the prompting guide:

- numbered steps
- dismiss cookie/consent banners first
- wait for load
- describe elements visually, not by CSS selector
- scroll or paginate with a clear stop condition (a max number of cards)
- fallback instructions (if access denied, return `{"error":"blocked"}`)
- say exactly which fields to return as a JSON array
- never click register/apply/login buttons

## 6. Tech stack

Python 3.11.9, FastAPI, uvicorn, pydantic, python-dotenv, tinyfish, python-dateutil, **tzdata (required on Windows for IST)**, rapidfuzz, icalendar, pytest.

No Firebase, no database; JSON-file cache only. No LLM/AI client libraries or API keys other than TinyFish. Build and run as a CLI first, then expose the same pipeline through the API. Short, commented, readable code.

## 7. Pipeline: 7 modules, each its own file and its own tests

1. **input/profile:** typed request (pydantic): `time_window_days` (default 60), `interests` (tags), `mode` (any/online/hybrid/on-site), `region`, `institution` (default VIT), `year_of_study`, `team_size`. Validate and normalise (tags to a controlled vocabulary with synonyms).
2. **discovery:** Search and Fetch to locate and confirm source pages and candidate event URLs.
3. **extraction:** Agent for listing pages, then Fetch (batched) for each event's detail page, extracting the full event schema. Keep the original wording of dates and eligibility text.
4. **normalisation:** dates to ISO in IST (explicit about time zones for online events); standard mode values; type classification; de-dup.
   - De-dup: fuzzy match (rapidfuzz) on normalised name + organiser + start date within +/-2 days.
   - Do **NOT** merge when edition numbers or years differ (for example 2.0 vs 3.0).
   - Keep every source link in `sources`; choose a preferred authoritative link (the event's own page or its official platform page over an aggregator).
   - Show near-misses that were refused for merging.
5. **eligibility + ranking:** see sections 9 and 10.
6. **verification:** see section 11.
7. **export:** see section 12.

## 8. Event object (exact fields)

`event_name`, `organiser`, `type` (hackathon/workshop/conference/competition/other), `start_date`, `end_date` (ISO, IST), `registration_deadline` (ISO or "not stated"), `mode`, `venue`, `region`, `eligibility_text` (as written), `eligibility_label` (eligible/likely eligible/not eligible/unclear), `eligibility_reason`, `team_size`, `fee`, `prize_pool`, `themes`, `event_url`, `registration_url`, `preferred_source_url`, `sources` (every platform + link), `retrieved_at`, `status` (open/closed/cancelled/postponed/unverified), `link_verified` (bool), `verification_note`, `days_left`, `match_score`, `rank_reason`.

Top-level response: `events`, `total_count`, `sources_used`, `failed_sources` (name + plain reason + TinyFish error code if any), `capped_sources`, `cost_summary`, `retrieved_at`, `request` (echoed).

## 9. Eligibility

- **First pass:** rule-based on the source text (open to all / all colleges / students only, named institutions, year or batch limits, team size limits, gender-restricted, invite-only, paid).
- **No AI model for this.** If the rules cannot settle the text, the label is `unclear`. Every label comes with a one-sentence reason and the original wording.
- All rules live in one readable file (`eligibility_rules.py`) with unit tests, so every decision can be explained to the judges.
- **Labels:**
  - `eligible`: explicitly satisfied
  - `likely eligible`: compatible but not explicit
  - `not eligible`: explicit exclusion (for example another institution only or a different year)
  - `unclear`: default when unsure
- Gender-restricted events are `unclear` because the profile does not include gender.

## 10. Ranking (transparent, rule-based)

`match_score` 0-100 =

- interest match (0-45): theme/title/description overlap with synonyms
- deadline urgency (0-25): sooner but still open is higher
- prize pool (0-15): parsed from text; "not stated" = 0; never guessed
- fit (0-15): mode/region preference, team size fit, eligibility label

Write a `rank_reason` per event listing the components. Different interests or profiles must visibly reorder results.

## 11. Verification and status

For every event that might be open: Fetch its `registration_url` with `ttl=0` in batches of 10.

- fetch error `page_not_found` -> status `closed`, `link_verified=false` (dead link noted)
- `bot_blocked` / `login_required` / `timeout` / `target_unreachable` -> status `unverified`, `link_verified=false`, reason recorded
- success -> read the page text and apply closed/cancelled/postponed/"registrations closed"/"sold out" signals; if none and the deadline/date has not passed -> `open`, `link_verified=true`
- `registration_deadline` or `end_date` earlier than today (IST) -> closed or past, never open
- compute `days_left` (to `registration_deadline`, otherwise `start_date`)

Statuses are never upgraded from `unverified` by guessing.

## 12. Exports

- **CSV:** lists joined with "; ", opens cleanly in Excel/Sheets.
- **JSON.**
- **.ics:** stable UIDs, Asia/Kolkata timezone, one entry for the event and one for the registration deadline when known; all-day entries when no time is available.

## 13. API (FastAPI)

- `POST /run` (body = request object) streams Server-Sent Events:
  - `{"type":"source_status","source":...,"status":"waiting|scanning|done|failed|capped|timed_out"}`
  - progress lines
  - `{"type":"result","data":...}`
- `GET /results/latest`
- `GET /export/csv`, `/export/json`, `/export/ics`
- `GET /health`
- CORS origins from env `CORS_ORIGINS` (default localhost).

Do not change this contract without asking me.

## 14. Deployment compatibility (I plan to deploy on Vercel)

- The filesystem may be read-only except `/tmp`: all writes go under `CACHE_DIR`, which must be configurable and fall back gracefully.
- A function run may be limited (Hobby plan about 300s), so the global `RUN_DEADLINE_SECONDS` and partial results are essential. Streaming on serverless can behave differently: tell me clearly what was tested and what was not.
- No secrets in the repo.

## 15. Testing

- Unit tests for pure helpers (date parsing, IST conversion, fuzzy matching, status logic) may use tiny literal strings.
- No fabricated events in the application path or any demo payload. Prefer tests that replay REAL TinyFish responses saved from live runs in `tests/recorded`.
- `scripts/smoke_live.py`: runs one source end to end live.
- `scripts/check_acceptance.py`: automatically checks section 17 and prints pass/fail.

## 16. Edge cases

- "Coming soon" / no dates
- Registration closed while the event is still in the future
- Postponed, cancelled, paid or invite-only events
- Named-institution / gender / year restrictions
- Online events in other time zones
- The same event under different names or dates on two platforms
- Blocked, login-walled or CAPTCHA pages (report, never bypass)
- Empty results (explain, do not error)
- A wallet with insufficient funds (stop and say so)

## 17. Acceptance criteria

1. At least 15 distinct de-duplicated events from at least 3 sources in the default 60-day window, or a clear explanation why fewer exist.
2. Ten random registration links are live and consistent with the data shown.
3. Two different interest/profile combinations (for example AI/ML 1st-year vs web-design 3rd-year) produce different, justified rankings.
4. Every event has an eligibility label with a reason; no expired event appears as open.
5. No event data hardcoded anywhere.

## 18. How we work

- **ONE STEP AT A TIME.** After each step: what was built, exact commands to run it (PowerShell), what I should see, then STOP and wait for "next".
- Before each step, say in 2 lines what you will do and why.
- If something breaks, explain the cause simply, then fix it.
- Update `README.md` at the end of each step with only what works. Remind me to commit (after confirming `.env` is ignored).
- Whenever output is shown, show the real TinyFish response and the cost counters.
- Never run ahead. Never build several stages at once.

## 19. Steps (only when I say "start Step N" or "next")

| Step | Work |
|---|---|
| 1 | Skeleton, `.gitignore`, `.env.example`, `requirements.txt` (including `tzdata`), config files, venv commands. Then a script that (a) checks my wallet balance, (b) runs ONE Search for upcoming hackathons in India, (c) Fetches ONE result page, (d) runs ONE small Agent call on a Luma listing with a low step cap, and prints the raw real responses plus the cost counters. |
| 2 | Luma end to end |
| 3 | Devfolio and Unstop |
| 4 | The three extra sources |
| 5 | Normalisation and de-duplication |
| 6 | Eligibility and ranking |
| 7 | Verification, `days_left`, status |
| 8 | Exports |
| 9 | FastAPI with streaming and the endpoints above |
| 10 | Acceptance script, two-profile test, README with limitations, demo notes |


## ADDENDUM (overrides anything earlier in this file)

A. AI rule. TinyFish is the only AI service. No LLM, no Gemini/OpenAI, no other API keys. `.env` holds only `TINYFISH_API_KEY`, loaded with `load_dotenv()` WITHOUT `override=True`, so a variable already set in the shell wins. Eligibility, interest matching, ranking and de-duplication are plain rule-based Python. If the rules cannot decide, the label is `"unclear"`.

B. Scope rule. Build only what the current step lists. No extra flags, config keys, endpoints, files, classes or features. If something extra seems needed, ask me first. Add a library only in the step that needs it.

C. Environment. Windows + PowerShell. Python 3.11 or newer (the TinyFish SDK needs it). One venv in `.venv`.

D. TinyFish access. Only `radar/tinyfish_client.py` talks to TinyFish. It owns the disk cache, retries, timeouts, the concurrency limit (3) and the cost counters. Never guess method or parameter names: read the official docs (`https://docs.tinyfish.ai/llms-full.txt`) and the installed package.

E. Facts from the official docs (re-check exact SDK names before using them):
- Search is free up to 12,000 requests/day, Fetch up to 1,000 URLs/day (reset 00:00 UTC). Fetch takes at most 10 URLs per call. Failures come back per URL in `errors[]` with codes such as `page_not_found`, `target_http_error`, `target_unreachable`, `timeout`, `proxy_error`, `bot_blocked`, `empty_content`, `login_required`, `content_too_large`, `invalid_url`.
- Agent is charged per step. Read the rate from the wallet response; never hardcode it. Always set a step cap (note: custom `max_steps` is beta-gated at `agent.tinyfish.ai/beta`, so `use_step_cap` in `config/settings.json` stays `false` until `/beta` is enabled). Use async or streaming runs (synchronous runs cannot be cancelled).
- Agent status `COMPLETED` does not mean success. Validate the result: empty fields, or text like `captcha` / `access denied` / `blocked`, means failure.
- If an Agent call errors, check the run's status (`runs.get`) before retrying, because it may still be running. Retry only transient errors (`429`, `5xx`, timeout). Never retry `401`, `402`, `403` or `INSUFFICIENT_CREDITS`.
- A stealth browser profile exists. Use it at most once, as a retry after `bot_blocked`. If still blocked, the source is a failed source. Never solve CAPTCHAs, log in, or work around a wall.
- Wallet: `GET /v1/wallet` (`client.wallet.get()`). A `404 FEATURE_NOT_AVAILABLE` means a legacy account: handle it, do not crash.

F. Request object (same shape for CLI and API):
`{"time_window_days": 60, "interests": [], "mode": "any", "region": null, "profile": {"institution": "VIT", "year_of_study": 1, "team_size": 1}, "sources": null}`
`sources` `null` = every source in `config/sources.json`.

G. Result file `output/events.json`:
`{"retrieved_at": "...", "request": {...}, "total_events": N, "sources_used": [...], "failed_sources": [{"name": "...", "reason": "plain English", "code": "..."}], "events": [...], "explanation": "only when events is empty or fewer than 15"}`

H. Event object, exactly these fields: `event_name`, `organiser`, `type`, `start_date`, `end_date`, `registration_deadline`, `mode`, `venue`, `region`, `eligibility_text`, `eligibility_label`, `eligibility_reason`, `team_size`, `fee`, `prize_pool`, `themes`, `event_url`, `registration_url`, `sources`, `retrieved_at`, `status`, `link_verified`, `days_left`, `match_score`, `rank_reason`. A missing value is the string `"not stated"`, never `null` or `""`. Lists use `["not stated"]`. `link_verified` is `true`/`false`; `match_score` is a number; `days_left` is a number or `"not stated"`. `sources` is a list of `{platform, url}`.

I. Commands. `python -m radar.cli [--days N] [--interests "AI/ML,web"] [--mode any|online|hybrid|on-site] [--region TEXT] [--institution TEXT] [--year N] [--team-size N] [--sources luma,devfolio] [--fresh]`. API: `uvicorn radar.api:app`. Every run prints a cost summary: search calls, fetch URLs, agent calls, agent steps, estimated spend, cache hits, peak concurrency.

J. Tests. `pytest`, one `tests/test_<module>.py` per module. Tests never contain event data. Pure-function tests may use short literal strings (one sentence, one date, one name). Anything that needs events uses the real saved TinyFish output.

K. Config. `config/settings.json` holds limits only (concurrency, timeouts, step cap, max cards, agent-fallback cap, run deadline, CORS origins). `config/sources.json` holds source names and URLs only. Never event data.
