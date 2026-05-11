"""Rolling per-device, per-metric baseline with online mean/stddev and z-score."""

from __future__ import annotations

import math
from collections import deque
from typing import Optional


class _RollingStats:
    """Fixed-size window with O(1) mean/stddev via running sum and sum-of-squares."""

    def __init__(self, maxlen: int):
        if maxlen <= 0:
            raise ValueError("maxlen must be positive")
        self._dq: deque[float] = deque(maxlen=maxlen)
        self._sum: float = 0.0
        self._sumsq: float = 0.0

    def __len__(self) -> int:
        return len(self._dq)

    @property
    def maxlen(self) -> int:
        return self._dq.maxlen  # type: ignore[return-value]

    def add(self, value: float) -> None:
        v = float(value)
        if len(self._dq) == self._dq.maxlen:
            evicted = self._dq[0]
            self._sum -= evicted
            self._sumsq -= evicted * evicted
        self._dq.append(v)
        self._sum += v
        self._sumsq += v * v

    def mean(self) -> float:
        n = len(self._dq)
        return self._sum / n if n else 0.0

    def variance(self) -> float:
        n = len(self._dq)
        if n < 2:
            return 0.0
        m = self.mean()
        # Clamp to avoid tiny negative roundoff drift.
        return max(self._sumsq / n - m * m, 0.0)

    def stddev(self) -> float:
        return math.sqrt(self.variance())


class DeviceBaseline:
    """Per-device baseline holding a rolling window for each tracked metric.

    A baseline becomes 'ready' once every observed metric has at least
    `min_observations` samples. Z-scores are only emitted once ready.
    """

    def __init__(self, device: str, window_size: int, min_observations: int):
        if min_observations <= 0:
            raise ValueError("min_observations must be positive")
        if window_size < min_observations:
            raise ValueError("window_size must be >= min_observations")
        self.device = device
        self.window_size = window_size
        self.min_observations = min_observations
        self._stats: dict[str, _RollingStats] = {}

    def update(self, metric: str, value: float) -> None:
        rs = self._stats.get(metric)
        if rs is None:
            rs = _RollingStats(self.window_size)
            self._stats[metric] = rs
        rs.add(value)

    def update_many(self, metrics: dict[str, float]) -> None:
        for name, value in metrics.items():
            self.update(name, value)

    def is_ready(self) -> bool:
        if not self._stats:
            return False
        return min(len(rs) for rs in self._stats.values()) >= self.min_observations

    def has_metric(self, metric: str) -> bool:
        return metric in self._stats

    def mean(self, metric: str) -> float:
        return self._stats[metric].mean()

    def stddev(self, metric: str) -> float:
        return self._stats[metric].stddev()

    def zscore(self, metric: str, value: float) -> Optional[float]:
        rs = self._stats.get(metric)
        if rs is None or len(rs) < self.min_observations:
            return None
        std = rs.stddev()
        mean = rs.mean()
        if std < 1e-12:
            if abs(value - mean) < 1e-12:
                return 0.0
            return math.inf if value > mean else -math.inf
        return (value - mean) / std

    def summary(self) -> dict[str, dict[str, float]]:
        return {
            m: {
                "mean": rs.mean(),
                "stddev": rs.stddev(),
                "count": float(len(rs)),
            }
            for m, rs in self._stats.items()
        }
