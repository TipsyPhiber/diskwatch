"""Data classes for raw kernel disk stats and per-interval derived metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


@dataclass
class DiskStat:
    """Raw counters from one /proc/diskstats line at a single point in time."""

    device: str
    timestamp: float
    reads_completed: int
    reads_merged: int
    sectors_read: int
    time_reading_ms: int
    writes_completed: int
    writes_merged: int
    sectors_written: int
    time_writing_ms: int
    io_in_progress: int
    time_doing_io_ms: int
    weighted_io_time_ms: int


@dataclass
class DerivedMetrics:
    """Per-interval rates and averages computed from two consecutive DiskStat snapshots."""

    device: str
    timestamp: float
    interval_seconds: float
    read_iops: float
    write_iops: float
    read_throughput_kb: float
    write_throughput_kb: float
    io_utilization_pct: float
    avg_queue_depth: float
    avg_read_latency_ms: float
    avg_write_latency_ms: float

    METRIC_FIELDS: ClassVar[tuple[str, ...]] = (
        "read_iops",
        "write_iops",
        "read_throughput_kb",
        "write_throughput_kb",
        "io_utilization_pct",
        "avg_queue_depth",
        "avg_read_latency_ms",
        "avg_write_latency_ms",
    )

    def as_metrics(self) -> dict[str, float]:
        return {name: getattr(self, name) for name in self.METRIC_FIELDS}
