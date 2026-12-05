"""Minimal in-process Prometheus-style counters and latency summaries.

Intentionally dependency-free. Values are per-process; aggregate across replicas in the
scraper. Labels must never contain customer data.
"""

from __future__ import annotations

import threading
from collections import defaultdict

_lock = threading.Lock()
_counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
_latency_sum: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
_latency_count: dict[tuple[str, tuple[tuple[str, str], ...]], int] = defaultdict(int)


def _key(name: str, labels: dict[str, str] | None) -> tuple[str, tuple[tuple[str, str], ...]]:
    return name, tuple(sorted((labels or {}).items()))


def inc(name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
    with _lock:
        _counters[_key(name, labels)] += value


def observe_ms(name: str, ms: float, labels: dict[str, str] | None = None) -> None:
    with _lock:
        key = _key(name, labels)
        _latency_sum[key] += ms
        _latency_count[key] += 1


def _fmt(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    inner = ",".join(f'{k}="{v}"' for k, v in labels)
    return "{" + inner + "}"


def render_prometheus() -> str:
    lines: list[str] = []
    with _lock:
        for (name, labels), value in sorted(_counters.items()):
            lines.append(f"h2h_{name}_total{_fmt(labels)} {value}")
        for (name, labels), total in sorted(_latency_sum.items()):
            count = _latency_count[(name, labels)]
            lines.append(f"h2h_{name}_ms_sum{_fmt(labels)} {total:.3f}")
            lines.append(f"h2h_{name}_ms_count{_fmt(labels)} {count}")
    return "\n".join(lines) + "\n"


def reset() -> None:
    with _lock:
        _counters.clear()
        _latency_sum.clear()
        _latency_count.clear()
