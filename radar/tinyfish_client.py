"""Only module allowed to talk to TinyFish: owns cache, retries, concurrency, wallet, and costs."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from tinyfish import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AgentConfig,
    AuthenticationError,
    BrowserProfile,
    InternalServerError,
    NotFoundError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    RunStatus,
    TinyFish,
)

from radar.input_profile import BASE_DIR, load_settings
from radar.models import CostSummary

IST = ZoneInfo("Asia/Kolkata")
BLOCKED_SIGNALS = ("captcha", "access denied", "blocked", "could not", "unable to")
FETCH_MAX_URLS = 10


class TinyFishClientError(RuntimeError):
    """Structured TinyFish failure carrying a short error code for failed_sources."""

    def __init__(self, message: str, code: str = "tinyfish_error") -> None:
        super().__init__(message)
        self.code = code


class TinyFishClient:
    """Wrapper around tinyfish SDK with disk cache, wallet-derived rate, concurrency cap, and costs."""

    def __init__(
        self,
        *,
        use_cache: bool = True,
        fresh: bool = False,
        cache_dir: Path | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        # Load .env WITHOUT override=True so shell env vars (e.g. wrong-key test) win.
        load_dotenv(BASE_DIR / ".env")
        self._api_key = os.getenv("TINYFISH_API_KEY", "").strip()
        if not self._api_key:
            raise TinyFishClientError(
                "TINYFISH_API_KEY is missing. Set it in .env or environment.",
                code="missing_api_key",
            )

        self.settings = settings or load_settings()
        self.use_cache = use_cache
        self.fresh = fresh
        self.cache_dir = self._resolve_cache_dir(cache_dir)
        self.cost = CostSummary()
        self._agent_step_rate: float | None = None

        max_concurrency = int(self.settings.get("max_concurrency", 3))
        self._semaphore = threading.BoundedSemaphore(max_concurrency)
        self._lock = threading.Lock()
        self._active_calls = 0

    @staticmethod
    def _resolve_cache_dir(explicit: Path | None) -> Path:
        configured = os.getenv("CACHE_DIR", "").strip()
        target = explicit or (Path(configured) if configured else (BASE_DIR / "cache"))
        try:
            target.mkdir(parents=True, exist_ok=True)
            return target
        except OSError:
            fallback = Path("/tmp/hackathon-radar-cache")
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback

    @staticmethod
    def now_ist_iso() -> str:
        """Return current runtime timestamp in Asia/Kolkata ISO format."""
        return datetime.now(IST).isoformat()

    def _enter_call(self) -> None:
        self._semaphore.acquire()
        with self._lock:
            self._active_calls += 1
            if self._active_calls > self.cost.peak_concurrency:
                self.cost.peak_concurrency = self._active_calls

    def _exit_call(self) -> None:
        with self._lock:
            self._active_calls = max(0, self._active_calls - 1)
        self._semaphore.release()

    def _sdk(self, timeout_seconds: float) -> TinyFish:
        return TinyFish(api_key=self._api_key, timeout=timeout_seconds)

    @staticmethod
    def _to_plain(obj: Any) -> Any:
        if hasattr(obj, "model_dump"):
            return obj.model_dump(mode="json")
        return obj

    def _cache_path(self, call_type: str, url: str, params: dict[str, Any]) -> Path:
        payload = json.dumps(
            {"call_type": call_type, "url": url, "params": params},
            sort_keys=True,
            ensure_ascii=False,
        )
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{call_type}_{digest}.json"

    def _read_cache(self, path: Path) -> tuple[Any, str] | None:
        if not self.use_cache or self.fresh or not path.exists():
            return None
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
            with self._lock:
                self.cost.cache_hits += 1
            return envelope["data"], str(envelope["retrieved_at"])
        except (OSError, KeyError, json.JSONDecodeError):
            return None

    def _write_cache(self, path: Path, data: Any) -> str:
        retrieved_at = self.now_ist_iso()
        if not self.use_cache:
            return retrieved_at
        envelope = {"retrieved_at": retrieved_at, "data": data}
        path.write_text(
            json.dumps(envelope, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        return retrieved_at

    def check_wallet(self) -> dict[str, Any]:
        """Call GET /v1/wallet, read the Agent step rate, and handle legacy 404 accounts."""
        timeout = float(self.settings.get("search_timeout_seconds", 10))
        self._enter_call()
        try:
            wallet = self._sdk(timeout).wallet.get()
            data = self._to_plain(wallet)
            for meter in (data.get("rates") or {}).get("meters") or []:
                if "agent" in str(meter.get("label", "")).lower():
                    try:
                        self._agent_step_rate = float(meter["unit_amount"])
                    except (KeyError, TypeError, ValueError):
                        pass
            balance = data.get("available_balance")
            step_cap = int(self.settings.get("step_cap", 10))
            if balance is not None and self._agent_step_rate is not None:
                needed = step_cap * self._agent_step_rate
                if float(balance) < needed:
                    raise TinyFishClientError(
                        f"Wallet balance (${balance}) is below estimated step-cap cost (~${needed:.3f}).",
                        code="INSUFFICIENT_CREDITS",
                    )
            return data
        except NotFoundError:
            return {"status": "legacy_account", "code": "FEATURE_NOT_AVAILABLE"}
        except AuthenticationError as exc:
            raise TinyFishClientError("key rejected (401)", code="401") from exc
        except PaymentRequiredError as exc:
            raise TinyFishClientError(f"Insufficient credits (402): {exc}", code="INSUFFICIENT_CREDITS") from exc
        except PermissionDeniedError as exc:
            raise TinyFishClientError(f"Access forbidden (403): {exc}", code="403") from exc
        except (APITimeoutError, APIConnectionError, APIStatusError) as exc:
            raise TinyFishClientError(f"Wallet check failed: {exc}", code="wallet_error") from exc
        finally:
            self._exit_call()

    def search(
        self,
        query: str,
        *,
        location: str = "IN",
        language: str = "en",
        timeout_seconds: float | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Run TinySearch (free tier) with disk cache and 1 transient retry."""
        params = {"location": location, "language": language}
        cache_path = self._cache_path("search", query, params)
        cached = self._read_cache(cache_path)
        if cached is not None:
            return cached

        timeout = float(timeout_seconds or self.settings.get("search_timeout_seconds", 10))
        for attempt in range(2):
            self._enter_call()
            try:
                resp = self._sdk(timeout).search.query(query, location=location, language=language)
                with self._lock:
                    self.cost.search_calls += 1
                plain = self._to_plain(resp)
                retrieved_at = self._write_cache(cache_path, plain)
                return plain, retrieved_at
            except AuthenticationError as exc:
                raise TinyFishClientError("key rejected (401)", code="401") from exc
            except PaymentRequiredError as exc:
                raise TinyFishClientError(f"Insufficient credits (402): {exc}", code="INSUFFICIENT_CREDITS") from exc
            except PermissionDeniedError as exc:
                raise TinyFishClientError(f"Access forbidden (403): {exc}", code="403") from exc
            except (APITimeoutError, APIConnectionError, RateLimitError, InternalServerError) as exc:
                if attempt == 0:
                    continue
                raise TinyFishClientError(f"Search timed out or failed: {exc}", code="timeout") from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt == 0:
                    continue
                raise TinyFishClientError(f"Search failed ({exc.status_code}): {exc}", code=str(exc.status_code)) from exc
            finally:
                self._exit_call()
        raise TinyFishClientError("Search failed.", code="search_failed")

    def fetch(
        self,
        urls: list[str],
        *,
        format: str = "markdown",
        links: bool = True,
        ttl: int | None = None,
        bypass_cache: bool = False,
        timeout_seconds: float | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Fetch URLs in batches of up to 10; returns combined results/errors + retrieved_at."""
        all_results: list[dict[str, Any]] = []
        all_errors: list[dict[str, Any]] = []
        latest_ts = self.now_ist_iso()
        timeout = float(timeout_seconds or self.settings.get("fetch_timeout_seconds", 150))

        for i in range(0, len(urls), FETCH_MAX_URLS):
            chunk = urls[i : i + FETCH_MAX_URLS]
            params = {"urls": chunk, "format": format, "links": links, "ttl": ttl}
            cache_path = self._cache_path("fetch", "|".join(chunk), params)

            cached = None if (bypass_cache or ttl == 0) else self._read_cache(cache_path)
            if cached is not None:
                data, latest_ts = cached
                all_results.extend(data.get("results", []))
                all_errors.extend(data.get("errors", []))
                continue

            kwargs: dict[str, Any] = {"urls": chunk, "format": format, "links": links}
            if ttl is not None:
                kwargs["ttl"] = ttl

            plain = self._fetch_chunk(kwargs, len(chunk), timeout)
            if not (bypass_cache or ttl == 0):
                latest_ts = self._write_cache(cache_path, plain)
            else:
                latest_ts = self.now_ist_iso()
            all_results.extend(plain.get("results", []))
            all_errors.extend(plain.get("errors", []))

        return {"results": all_results, "errors": all_errors}, latest_ts

    def _fetch_chunk(self, kwargs: dict[str, Any], count: int, timeout: float) -> dict[str, Any]:
        for attempt in range(2):
            self._enter_call()
            try:
                resp = self._sdk(timeout).fetch.get_contents(**kwargs)
                with self._lock:
                    self.cost.fetch_urls += count
                return self._to_plain(resp)
            except AuthenticationError as exc:
                raise TinyFishClientError("key rejected (401)", code="401") from exc
            except PaymentRequiredError as exc:
                raise TinyFishClientError(f"Insufficient credits (402): {exc}", code="INSUFFICIENT_CREDITS") from exc
            except PermissionDeniedError as exc:
                raise TinyFishClientError(f"Access forbidden (403): {exc}", code="403") from exc
            except (APITimeoutError, APIConnectionError, RateLimitError, InternalServerError) as exc:
                if attempt == 0:
                    continue
                raise TinyFishClientError(f"Fetch timed out or failed: {exc}", code="timeout") from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt == 0:
                    continue
                raise TinyFishClientError(f"Fetch failed ({exc.status_code}): {exc}", code=str(exc.status_code)) from exc
            finally:
                self._exit_call()
        raise TinyFishClientError("Fetch failed.", code="fetch_failed")

    @staticmethod
    def validate_agent_result(result: Any) -> tuple[bool, str]:
        """Reject empty, all-null, or blocked/captcha Agent payloads even when COMPLETED."""
        if result is None:
            return False, "Agent returned empty result (None)."
        if isinstance(result, (list, dict, str)) and len(result) == 0:
            return False, "Agent returned an empty result."
        if isinstance(result, dict):
            if result.get("error"):
                return False, f"Agent reported blocked/error: {result.get('error')}"
            if all(v is None for v in result.values()):
                return False, "Agent returned all-null fields."

        lowered = json.dumps(result, ensure_ascii=False, default=str).lower()
        for signal in BLOCKED_SIGNALS:
            if signal in lowered:
                return False, f"Agent result contains failure signal '{signal}'."
        return True, "OK"

    def run_agent(
        self,
        *,
        url: str,
        goal: str,
        step_cap: int | None = None,
        use_step_cap: bool | None = None,
        browser_profile: BrowserProfile | None = None,
        timeout_seconds: float | None = None,
        cache_tag: str = "agent",
    ) -> tuple[dict[str, Any], str]:
        """Run TinyFish Agent with disk cache, optional step cap, stealth retry on block, and cost tracking."""
        effective_use_cap = (
            bool(self.settings.get("use_step_cap", False))
            if use_step_cap is None
            else use_step_cap
        )
        effective_cap = int(step_cap or self.settings.get("step_cap", 10))
        params = {
            "goal": goal,
            "use_step_cap": effective_use_cap,
            "step_cap": effective_cap,
            "browser_profile": browser_profile,
        }
        cache_path = self._cache_path(cache_tag, url, params)
        cached = self._read_cache(cache_path)
        if cached is not None:
            return cached

        timeout = float(timeout_seconds or self.settings.get("agent_timeout_seconds", 180))
        kwargs: dict[str, Any] = {"url": url, "goal": goal}
        if effective_use_cap:
            kwargs["agent_config"] = AgentConfig(max_steps=effective_cap)
        if browser_profile is not None:
            kwargs["browser_profile"] = browser_profile

        plain = self._execute_agent_with_recovery(kwargs, goal, timeout)

        # Retry once with stealth if blocked and we haven't tried stealth yet (Addendum E)
        ok, reason = self.validate_agent_result(plain.get("result"))
        if not ok and browser_profile != "stealth" and "blocked" in reason.lower():
            stealth_kwargs = dict(kwargs)
            stealth_kwargs["browser_profile"] = "stealth"
            plain = self._execute_agent_with_recovery(stealth_kwargs, goal, timeout)
            ok, reason = self.validate_agent_result(plain.get("result"))

        if not ok:
            raise TinyFishClientError(reason, code="invalid_agent_result")

        retrieved_at = self._write_cache(cache_path, plain)
        return plain, retrieved_at

    def _execute_agent_with_recovery(
        self,
        kwargs: dict[str, Any],
        goal: str,
        timeout: float,
    ) -> dict[str, Any]:
        for attempt in range(2):
            self._enter_call()
            try:
                resp = self._sdk(timeout).agent.run(**kwargs)
                steps = int(resp.num_of_steps or 0)
                with self._lock:
                    self.cost.agent_calls += 1
                    self.cost.agent_steps += steps
                    if self._agent_step_rate is not None:
                        self.cost.estimated_spend_usd = round(
                            self.cost.agent_steps * self._agent_step_rate, 4
                        )
                if resp.status != RunStatus.COMPLETED:
                    raise TinyFishClientError(
                        f"Agent ended with status={resp.status}: {resp.error}",
                        code=str(resp.status),
                    )
                return self._to_plain(resp)
            except AuthenticationError as exc:
                raise TinyFishClientError("key rejected (401)", code="401") from exc
            except PaymentRequiredError as exc:
                raise TinyFishClientError(f"Insufficient credits (402): {exc}", code="INSUFFICIENT_CREDITS") from exc
            except PermissionDeniedError as exc:
                msg = str(exc)
                if "max steps" in msg.lower() or "/beta" in msg.lower():
                    raise TinyFishClientError(
                        "Custom max_steps requires joining https://agent.tinyfish.ai/beta "
                        "(or set use_step_cap=false in config/settings.json).",
                        code="403_beta_required",
                    ) from exc
                raise TinyFishClientError(f"Access forbidden (403): {exc}", code="403") from exc
            except APITimeoutError as exc:
                recovered = self._check_recent_run(goal, min(timeout, 5.0))
                if recovered is not None:
                    return recovered
                raise TinyFishClientError(f"Agent timed out after {timeout}s: {exc}", code="timeout") from exc
            except (APIConnectionError, RateLimitError, InternalServerError) as exc:
                if attempt == 0:
                    continue
                raise TinyFishClientError(f"Agent transient failure: {exc}", code="transient_error") from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt == 0:
                    continue
                raise TinyFishClientError(f"Agent failed ({exc.status_code}): {exc}", code=str(exc.status_code)) from exc
            finally:
                self._exit_call()
        raise TinyFishClientError("Agent failed.", code="agent_failed")

    def _check_recent_run(self, goal: str, timeout: float) -> dict[str, Any] | None:
        """Check runs.list + runs.get before failing on a client-side Agent timeout."""
        try:
            sdk = self._sdk(timeout)
            runs = sdk.runs.list(goal=goal, limit=1)
            if not runs.data:
                return None
            run = sdk.runs.get(runs.data[0].run_id)
            if run.status == RunStatus.COMPLETED:
                ok, _ = self.validate_agent_result(run.result)
                if ok:
                    return self._to_plain(run)
        except Exception:
            return None
        return None
