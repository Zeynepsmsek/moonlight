from __future__ import annotations

import json
import threading
from collections import deque
from datetime import datetime
from typing import Any, Optional

_MAX_LOGS = 500
_LOGS: deque[dict[str, Any]] = deque(maxlen=_MAX_LOGS)
_LOCK = threading.Lock()


def record_step(
    trace_id: str,
    step: str,
    duration_ms: float,
    details: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Append a structured step log entry to memory and emit it as JSON to stdout."""
    entry: dict[str, Any] = {
        "trace_id": trace_id,
        "timestamp": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "step": step,
        "duration_ms": round(float(duration_ms), 2),
        "details": details or {},
    }
    with _LOCK:
        _LOGS.append(entry)
    line = json.dumps(entry, ensure_ascii=False)
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(json.dumps(entry, ensure_ascii=True), flush=True)
    return entry


def get_recent_logs(limit: int = 50, trace_id: Optional[str] = None) -> list[dict[str, Any]]:
    """Return the most recent log entries, optionally filtered by trace_id."""
    safe_limit = max(1, min(limit, _MAX_LOGS))
    with _LOCK:
        items = list(_LOGS)
    if trace_id:
        items = [item for item in items if item.get("trace_id") == trace_id]
    return items[-safe_limit:]


def clear_logs() -> None:
    """Clear in-memory logs (primarily for isolated tests)."""
    with _LOCK:
        _LOGS.clear()
