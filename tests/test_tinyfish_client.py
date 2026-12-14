"""Unit tests for radar.tinyfish_client (cache, original retrieved_at, validation, wrong-key)."""

from __future__ import annotations

from pathlib import Path

import pytest

from radar.tinyfish_client import TinyFishClient, TinyFishClientError


def test_missing_api_key_raises_without_leaking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TINYFISH_API_KEY", "")
    with pytest.raises(TinyFishClientError) as exc:
        TinyFishClient(cache_dir=tmp_path)
    assert exc.value.code == "missing_api_key"


def test_cache_preserves_original_retrieved_at_and_fresh_bypasses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TINYFISH_API_KEY", "dummy-key")
    client = TinyFishClient(cache_dir=tmp_path, fresh=False)
    path = client._cache_path("search", "q", {"location": "IN"})
    original_ts = client._write_cache(path, {"results": []})

    cached = client._read_cache(path)
    assert cached is not None
    data, cached_ts = cached
    assert data == {"results": []}
    assert cached_ts == original_ts
    assert client.cost.cache_hits == 1

    fresh_client = TinyFishClient(cache_dir=tmp_path, fresh=True)
    assert fresh_client._read_cache(path) is None
    assert fresh_client.cost.cache_hits == 0


def test_validate_agent_result_rejects_empty_null_and_blocked() -> None:
    assert TinyFishClient.validate_agent_result([])[0] is False
    assert TinyFishClient.validate_agent_result({"error": "blocked"})[0] is False
    assert TinyFishClient.validate_agent_result({"a": None, "b": None})[0] is False
    assert TinyFishClient.validate_agent_result([{"title": "Captcha check"}])[0] is False
    assert TinyFishClient.validate_agent_result([{"title": "Valid item"}])[0] is True
