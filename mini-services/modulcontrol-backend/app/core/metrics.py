"""In-process метрики Prometheus (ТЗ Part 14): counters, latency-гистограмма, живые gauge.

Без внешних зависимостей: счётчики в памяти процесса, экспорт текстом
(text/plain; version=0.0.4). Живые gauge (очередь jobs, outbox, AI-задачи)
считаются на скрейпе в эндпоинте /metrics отдельной сессией.
"""
from __future__ import annotations

import re
from threading import Lock

# Гистограмма латентности (секунды), cumulative-бакеты (ТЗ Part 14)
BUCKETS: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

_lock = Lock()
_request_counts: dict[tuple[str, str, int], int] = {}   # (method, path_template, status) -> n
_error_counts: dict[tuple[str, str], int] = {}          # (method, path_template) -> n (5xx)
_hist_buckets: dict[str, list[int]] = {}                # path_template -> cumulative counts по BUCKETS
_hist_sum: dict[str, float] = {}                        # path_template -> total seconds
_hist_count: dict[str, int] = {}                        # path_template -> observations


def normalize_path(path: str) -> str:
    """Шаблон пути: uuid и числовые сегменты → :id (агрегация метрик без кардинальности id)."""
    parts: list[str] = []
    for seg in path.strip("/").split("/"):
        if not seg:
            continue
        if _UUID_RE.match(seg) or seg.isdigit():
            parts.append(":id")
        else:
            parts.append(seg)
    return "/" + "/".join(parts)


def observe_request(method: str, path: str, status_code: int, duration_seconds: float) -> None:
    """Инкремент счётчиков и гистограммы. Вызывается из ContextMiddleware после ответа."""
    template = normalize_path(path)
    with _lock:
        key = (method, template, status_code)
        _request_counts[key] = _request_counts.get(key, 0) + 1
        if status_code >= 500:
            ekey = (method, template)
            _error_counts[ekey] = _error_counts.get(ekey, 0) + 1
        buckets = _hist_buckets.setdefault(template, [0] * len(BUCKETS))
        for i, bound in enumerate(BUCKETS):
            if duration_seconds <= bound:
                buckets[i] += 1
        _hist_sum[template] = _hist_sum.get(template, 0.0) + duration_seconds
        _hist_count[template] = _hist_count.get(template, 0) + 1


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(gauges: dict[str, float] | None = None) -> str:
    """Экспорт в текстовом формате Prometheus (text/plain; version=0.0.4)."""
    lines: list[str] = []

    lines.append("# HELP http_requests_total Total HTTP requests by method, path template and status.")
    lines.append("# TYPE http_requests_total counter")
    with _lock:
        requests = sorted(_request_counts.items())
        errors = sorted(_error_counts.items())
        buckets = {k: list(v) for k, v in _hist_buckets.items()}
        sums = dict(_hist_sum)
        counts = dict(_hist_count)
    for (method, template, status), n in requests:
        lines.append(f'http_requests_total{{method="{_escape(method)}",path="{_escape(template)}",status="{status}"}} {n}')
    if not requests:
        lines.append("http_requests_total 0")

    lines.append("# HELP http_errors_total Total HTTP 5xx errors by method and path template.")
    lines.append("# TYPE http_errors_total counter")
    for (method, template), n in errors:
        lines.append(f'http_errors_total{{method="{_escape(method)}",path="{_escape(template)}"}} {n}')
    if not errors:
        lines.append("http_errors_total 0")

    lines.append("# HELP http_request_duration_seconds HTTP request latency in seconds.")
    lines.append("# TYPE http_request_duration_seconds histogram")
    for template in sorted(counts):
        for bound, n in zip(BUCKETS, buckets.get(template, [])):
            lines.append(
                f'http_request_duration_seconds_bucket{{path="{_escape(template)}",le="{bound:g}"}} {n}'
            )
        lines.append(f'http_request_duration_seconds_bucket{{path="{_escape(template)}",le="+Inf"}} {counts[template]}')
        lines.append(f'http_request_duration_seconds_sum{{path="{_escape(template)}"}} {sums.get(template, 0.0):.6f}')
        lines.append(f'http_request_duration_seconds_count{{path="{_escape(template)}"}} {counts[template]}')

    # Живые gauge (запрашиваются на скрейпе из БД; при сбое БД = 0)
    live = gauges or {}
    for name, help_text in (
        ("mc_job_queue_depth", "Background jobs in QUEUED status."),
        ("mc_outbox_backlog", "Outbox events in PENDING status."),
        ("mc_ai_tasks_active", "AI tasks in QUEUED or RUNNING status."),
    ):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {live.get(name, 0.0):g}")

    lines.append("")
    return "\n".join(lines)
