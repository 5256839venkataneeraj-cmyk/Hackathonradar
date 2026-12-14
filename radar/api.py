"""Step 9: FastAPI server exposing the shared pipeline with SSE streaming and exports."""

from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from radar.input_profile import BASE_DIR, load_settings
from radar.models import RadarRequest
from radar.pipeline import run_pipeline

_DEFAULT_CORS = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
]


def _get_cors_origins() -> list[str]:
    env_origins = os.getenv("CORS_ORIGINS", "").strip()
    if env_origins:
        parsed = [o.strip() for o in env_origins.split(",") if o.strip()]
        if parsed:
            return parsed
    try:
        settings = load_settings()
        origins = settings.get("cors_origins") or _DEFAULT_CORS
        return [str(o).strip() for o in origins if str(o).strip()]
    except Exception:
        return _DEFAULT_CORS


def _output_dir() -> Path:
    configured = os.getenv("OUTPUT_DIR", "").strip()
    target = Path(configured) if configured else (BASE_DIR / "output")
    try:
        target.mkdir(parents=True, exist_ok=True)
        return target
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "hackathon-radar-output"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


_run_lock = threading.Lock()

app = FastAPI(title="Hackathon Radar API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
def serve_frontend() -> FileResponse:
    """Serve the Stitch-designed Hackathon Radar frontend UI."""
    index_path = BASE_DIR / "frontend" / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(path=index_path, media_type="text/html; charset=utf-8")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check."""
    return {"status": "ok"}


@app.get("/results/latest")
def results_latest() -> JSONResponse:
    """Return the most recent output/events.json or 404 if none exists yet."""
    path = _output_dir() / "events.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="No results available yet. Run POST /run first.")
    data = json.loads(path.read_text(encoding="utf-8"))
    return JSONResponse(content=data)


def _serve_export(filename: str, media_type: str) -> FileResponse:
    path = _output_dir() / filename
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Export '{filename}' not available yet. Run POST /run first.",
        )
    return FileResponse(
        path=path,
        media_type=media_type,
        filename=filename,
    )


@app.get("/export/csv")
def download_csv() -> FileResponse:
    """Download output/events.csv."""
    return _serve_export("events.csv", "text/csv; charset=utf-8")


@app.get("/export/json")
def download_json() -> FileResponse:
    """Download output/events.json."""
    return _serve_export("events.json", "application/json")


@app.get("/export/ics")
def download_ics() -> FileResponse:
    """Download output/events.ics."""
    return _serve_export("events.ics", "text/calendar; charset=utf-8")


def _format_sse(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post("/run")
def run_scan(
    request: RadarRequest,
    fresh: bool = Query(default=False, description="Bypass disk cache"),
) -> StreamingResponse:
    """Run the shared pipeline and stream source_status + final result over SSE."""
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A scan is already in progress. Wait for it to finish before starting another.",
        )

    event_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

    def _on_status(status_payload: dict[str, str]) -> None:
        event_queue.put(("source_status", {"type": "source_status", **status_payload}))

    def _worker() -> None:
        try:
            result, cost, _ = run_pipeline(
                request,
                fresh=fresh,
                output_path=_output_dir() / "events.json",
                status_callback=_on_status,
            )
            payload = result.model_dump(mode="json", exclude_none=True)
            event_queue.put(
                (
                    "result",
                    {
                        "type": "result",
                        "data": payload,
                        "cost_summary": cost.model_dump(mode="json"),
                    },
                )
            )
        except Exception as exc:
            event_queue.put(
                (
                    "result",
                    {
                        "type": "result",
                        "error": f"Pipeline failed: {exc}",
                    },
                )
            )
        finally:
            event_queue.put(None)

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()

    def _stream() -> Iterator[str]:
        try:
            while True:
                item = event_queue.get()
                if item is None:
                    break
                ev_name, payload = item
                yield _format_sse(ev_name, payload)
        finally:
            worker.join(timeout=1.0)
            _run_lock.release()

    return StreamingResponse(_stream(), media_type="text/event-stream")
