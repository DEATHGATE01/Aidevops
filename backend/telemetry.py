"""
AI-pipeline telemetry for VidhanAI: Prometheus instruments plus request traces.

``telemetry.py`` covers what happens inside one AI request: model calls, guardrail
decisions, retrieval, reranking, fact-checking and scheduled jobs.

Traces are appended to a local JSON-lines file and nothing is sent off the machine.
They record step names, timings and outcomes only. User questions, bill text, model
output and exception messages are deliberately left out, because any of them can
carry what a user typed. Recording telemetry must never fail a request.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from prometheus_client import Counter, Gauge, Histogram

logger = logging.getLogger(__name__)

# Model calls range from milliseconds (missing key) to minutes (local CPU model).
_SLOW_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300)

llm_requests_total = Counter(
    "vidhanai_llm_requests_total", "LLM backend calls", ["backend", "outcome"])
llm_request_duration_seconds = Histogram(
    "vidhanai_llm_request_duration_seconds", "LLM call latency, including retries",
    ["backend"], buckets=_SLOW_BUCKETS)
llm_tokens_total = Counter(
    "vidhanai_llm_tokens_total", "Tokens reported by the LLM API", ["model", "type"])
llm_rate_limited_total = Counter(
    "vidhanai_llm_rate_limited_total", "HTTP 429 responses from the LLM API", ["backend"])
guardrail_decisions_total = Counter(
    "vidhanai_guardrail_decisions_total", "Input guardrail decisions", ["decision", "layer"])
guardrail_degraded_total = Counter(
    "vidhanai_guardrail_degraded_total",
    "Guardrail classifier calls that failed open", ["classifier"])
retrieval_requests_total = Counter(
    "vidhanai_retrieval_requests_total", "Vector retrieval calls", ["outcome"])
retrieval_duration_seconds = Histogram(
    "vidhanai_retrieval_duration_seconds", "Vector retrieval latency", buckets=_SLOW_BUCKETS)
rerank_total = Counter("vidhanai_rerank_total", "Rerank calls", ["decided_by"])
fact_check_total = Counter(
    "vidhanai_fact_check_total", "Numeric fact-checks by risk level", ["risk"])
pipeline_step_duration_seconds = Histogram(
    "vidhanai_pipeline_step_duration_seconds", "Duration of each traced step",
    ["step", "status"], buckets=_SLOW_BUCKETS)
traces_total = Counter("vidhanai_traces_total", "Finished request traces", ["name", "status"])
scheduler_job_runs_total = Counter(
    "vidhanai_scheduler_job_runs_total", "Scheduled job runs", ["task", "status"])
scheduler_job_last_success = Gauge(
    "vidhanai_scheduler_job_last_success_timestamp_seconds",
    "Unix time of the last successful run", ["task"])


def _start_known_series_at_zero() -> None:
    """``increase()`` misses a series' first event unless it already exists."""
    for backend in ("groq", "ollama", "local_lora"):
        for outcome in ("success", "failure", "error"):
            llm_requests_total.labels(backend=backend, outcome=outcome)
    for classifier in ("injection", "domain"):
        guardrail_degraded_total.labels(classifier=classifier)
    for outcome in ("hit", "empty", "unavailable", "error"):
        retrieval_requests_total.labels(outcome=outcome)
    for job in ("fetch_new_bills", "update_bill_data", "generate_summaries",
                "cleanup_searches"):
        for status in ("success", "error", "crashed"):
            scheduler_job_runs_total.labels(task=job, status=status)


_start_known_series_at_zero()

_MAX_TRACE_FILE_BYTES = 5 * 1024 * 1024
_DEFAULT_TRACE_FILE = Path(__file__).resolve().parent / "instance" / "telemetry" / "traces.jsonl"

_current_trace: ContextVar = ContextVar("vidhanai_trace", default=None)
_recent: deque = deque(maxlen=100)
_write_lock = threading.Lock()


def _trace_path() -> Path:
    return Path(os.environ.get("VIDHANAI_TRACE_FILE") or _DEFAULT_TRACE_FILE)


def _persist(record: dict) -> None:
    """Append one trace, keeping a single rotated backup. Never raises."""
    try:
        path = _trace_path()
        with _write_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size > _MAX_TRACE_FILE_BYTES:
                os.replace(path, path.with_name(path.name + ".1"))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=str) + "\n")
    except OSError as exc:
        logger.warning("Could not write trace: %s", exc)


def recent_traces(limit: int = 20) -> list[dict]:
    """Newest first. Held in memory, so it covers this process since startup."""
    return list(_recent)[::-1][: max(0, limit)]


@contextmanager
def trace(name: str):
    """Group every span opened inside this block into one persisted record."""
    record = {
        "trace_id": uuid.uuid4().hex[:16],
        "name": name,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "ok",
        "spans": [],
    }
    token = _current_trace.set(record)
    started = time.perf_counter()
    try:
        yield record
    except Exception:
        record["status"] = "error"
        raise
    finally:
        _current_trace.reset(token)
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
        traces_total.labels(name=name, status=record["status"]).inc()
        _recent.append(record)
        _persist(record)


@contextmanager
def span(name: str, **attributes):
    """Time one step. The yielded dict accepts ``status`` and extra attributes."""
    entry = {"name": name, "status": "ok", **attributes}
    parent = _current_trace.get()
    started = time.perf_counter()
    try:
        yield entry
    except Exception as exc:
        entry["status"] = "error"
        entry["error_type"] = type(exc).__name__
        if parent is not None:
            parent["status"] = "error"
        raise
    finally:
        elapsed = time.perf_counter() - started
        entry["duration_ms"] = round(elapsed * 1000, 1)
        pipeline_step_duration_seconds.labels(step=name, status=entry["status"]).observe(elapsed)
        if parent is not None:
            parent["spans"].append(entry)


def track_llm(backend: str):
    """Count and time an LLM call that returns ``None`` when it fails."""
    def decorate(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            started = time.perf_counter()
            outcome = "error"
            try:
                with span(f"llm:{backend}") as entry:
                    result = func(*args, **kwargs)
                    outcome = "success" if result else "failure"
                    if outcome == "failure":
                        entry["status"] = "failed"
                return result
            finally:
                llm_requests_total.labels(backend=backend, outcome=outcome).inc()
                llm_request_duration_seconds.labels(backend=backend).observe(
                    time.perf_counter() - started)
        return wrapper
    return decorate


def record_llm_tokens(model: str, usage) -> None:
    """Add the ``usage`` block of an OpenAI-style response, if there is one."""
    if not isinstance(usage, dict):
        return
    for kind in ("prompt", "completion"):
        count = usage.get(f"{kind}_tokens")
        if isinstance(count, (int, float)) and count >= 0:
            llm_tokens_total.labels(model=model, type=kind).inc(count)


def record_rate_limit(backend: str) -> None:
    llm_rate_limited_total.labels(backend=backend).inc()


def record_guardrail(allowed: bool, layer: str) -> None:
    decision = "allowed" if allowed else "blocked"
    guardrail_decisions_total.labels(decision=decision, layer=layer).inc()


def record_guardrail_degraded(classifier: str) -> None:
    guardrail_degraded_total.labels(classifier=classifier).inc()


def record_retrieval(outcome: str, duration: float) -> None:
    retrieval_requests_total.labels(outcome=outcome).inc()
    retrieval_duration_seconds.observe(duration)


def record_rerank(decided_by: str) -> None:
    rerank_total.labels(decided_by=decided_by).inc()


def record_fact_check(risk: str) -> None:
    fact_check_total.labels(risk=risk).inc()


def record_job(job: str, status: str) -> None:
    scheduler_job_runs_total.labels(task=job, status=status).inc()
    if status == "success":
        scheduler_job_last_success.labels(task=job).set_to_current_time()
