# Hackathon Radar Backend

Live hackathon and tech-event finder for VIT students using only the official TinyFish Python SDK (`tinyfish`) and rule-based Python logic.

## Current Status

### Step 1 & Step 2 (Aligned with Addendum)
- Config in `config/settings.json` (limits & timeouts) and `config/sources.json` (Luma listing URL only).
- `radar/models.py` & `radar/input_profile.py`: Addendum request/event/output schemas (`"not stated"` for missing values).
- `radar/tinyfish_client.py`: wallet balance & step-rate lookup, TinySearch, batched TinyFetch (`<= 10` URLs), TinyFish Agent, SHA-256 disk cache preserving original `retrieved_at`, concurrency cap, and cost counters.
- `radar/discovery.py` & `radar/extraction.py`: Luma listing discovery + Agent extraction + batched detail Fetch parser.
- `radar/pipeline.py` & `radar/cli.py`: writes `output/events.json` and prints the cost summary.
- `scripts/step1_check.py`: Step 1 verification script (wallet, 1 Search, 1 Fetch, 1 Luma Agent call).

## Setup (Windows PowerShell)

```powershell
cd d:\impdocs\hackathon-radar
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If PowerShell blocks `Activate.ps1`:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

*(Note: If Windows Application Control blocks `.venv\Scripts\pip.exe`, run `.\.venv\Scripts\python.exe -m pip ...` instead. Custom `max_steps` requires joining `https://agent.tinyfish.ai/beta`, so `use_step_cap` in `config/settings.json` is `false` until enabled.)*

Put `TINYFISH_API_KEY=...` in `.env` (never commit `.env`).

## Run Commands

```powershell
# Confirm .env is ignored by git
git check-ignore -v .env
git status

# Run offline unit tests
python -m pytest -v

# Step 1 smoke check
python scripts\step1_check.py

# Step 2 Luma end-to-end (writes output\events.json; run twice to verify cache, then with --fresh)
python -m radar.cli --sources luma
python -m radar.cli --sources luma
python -m radar.cli --sources luma --fresh
```
