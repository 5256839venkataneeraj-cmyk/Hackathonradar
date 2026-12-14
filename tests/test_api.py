"""Unit and contract tests for radar.api (Step 9 FastAPI endpoints, SSE, 409, 422, CORS)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from radar import api as api_module
from radar.models import CostSummary, Event, EventsOutput


def test_health_and_404_when_no_results(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "_output_dir", lambda: tmp_path)
    client = TestClient(api_module.app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Hackathon Radar" in home.text

    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    assert client.get("/results/latest").status_code == 404
    assert client.get("/export/csv").status_code == 404
    assert client.get("/export/json").status_code == 404
    assert client.get("/export/ics").status_code == 404


def test_cors_allows_configured_origin_and_blocks_unknown() -> None:
    client = TestClient(api_module.app)

    good = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert good.headers.get("access-control-allow-origin") == "http://localhost:3000"

    bad = client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


def test_post_run_bad_body_returns_422() -> None:
    client = TestClient(api_module.app)
    resp = client.post("/run", json={"time_window_days": -5})
    assert resp.status_code == 422


def test_post_run_while_locked_returns_409() -> None:
    client = TestClient(api_module.app)
    assert api_module._run_lock.acquire(blocking=False)
    try:
        resp = client.post("/run", json={"interests": ["AI/ML"]})
        assert resp.status_code == 409
    finally:
        api_module._run_lock.release()


def test_post_run_streams_sse_and_serves_exports(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(api_module, "_output_dir", lambda: tmp_path)

    def _fake_pipeline(request, *, fresh=False, output_path=None, status_callback=None):
        if status_callback:
            status_callback({"source": "luma", "state": "waiting", "detail": "queued"})
            status_callback({"source": "luma", "state": "scanning", "detail": "scanning"})
            status_callback({"source": "luma", "state": "done", "detail": "1 events"})

        out = EventsOutput(
            retrieved_at="2026-12-14T15:00:00+05:30",
            request=request.model_dump(mode="json"),
            total_events=1,
            sources_used=["luma"],
            events=[
                Event(
                    event_name="Demo SSE Event",
                    start_date="2026-12-20",
                    event_url="https://luma.com/demo",
                    registration_url="https://luma.com/demo",
                )
            ],
        )
        (tmp_path / "events.json").write_text(json.dumps(out.model_dump(mode="json")), encoding="utf-8")
        (tmp_path / "events.csv").write_text("event_name\nDemo SSE Event\n", encoding="utf-8-sig")
        (tmp_path / "events.ics").write_text("BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", encoding="utf-8")
        return out, CostSummary(), []

    monkeypatch.setattr(api_module, "run_pipeline", _fake_pipeline)
    client = TestClient(api_module.app)

    resp = client.post("/run", json={"interests": ["AI/ML"], "profile": {"year_of_study": 1, "team_size": 3}})
    assert resp.status_code == 200
    body = resp.text
    assert "event: source_status" in body
    assert '"state": "waiting"' in body
    assert '"state": "done"' in body
    assert "event: result" in body
    assert "Demo SSE Event" in body

    assert client.get("/results/latest").status_code == 200
    csv_resp = client.get("/export/csv")
    assert csv_resp.status_code == 200
    assert "events.csv" in csv_resp.headers.get("content-disposition", "")
    assert client.get("/export/json").status_code == 200
    assert client.get("/export/ics").status_code == 200


def test_cors_origins_env_and_output_dir_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://radar.example.com, https://app.example.com")
    assert api_module._get_cors_origins() == ["https://radar.example.com", "https://app.example.com"]

    custom_out = tmp_path / "custom_out"
    monkeypatch.setenv("OUTPUT_DIR", str(custom_out))
    assert api_module._output_dir() == custom_out
    assert custom_out.exists()

    monkeypatch.delenv("OUTPUT_DIR", raising=False)
    monkeypatch.setattr(Path, "mkdir", lambda self, *a, **kw: (_ for _ in ()).throw(OSError("read-only")) if "hackathon-radar-output" not in str(self) else None)
    fallback = api_module._output_dir()
    assert "hackathon-radar-output" in str(fallback)

