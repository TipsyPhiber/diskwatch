"""Read /proc/diskstats, parse it into DiskStat, and emit per-interval DerivedMetrics."""

from __future__ import annotations

import time
from typing import Iterable

from .config import Config
from .models import DerivedMetrics, DiskStat


def _delta(curr: int, prev: int) -> int:
    """Counter delta; treat any negative result (reset/wrap) as zero."""
    diff = curr - prev
    return diff if diff >= 0 else 0


def parse_diskstats(text: str, timestamp: float) -> list[DiskStat]:
    """Parse the contents of /proc/diskstats into a list of DiskStat."""
    stats: list[DiskStat] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 14:
            continue
        try:
            stats.append(
                DiskStat(
                    device=fields[2],
                    timestamp=timestamp,
                    reads_completed=int(fields[3]),
                    reads_merged=int(fields[4]),
                    sectors_read=int(fields[5]),
                    time_reading_ms=int(fields[6]),
                    writes_completed=int(fields[7]),
                    writes_merged=int(fields[8]),
                    sectors_written=int(fields[9]),
                    time_writing_ms=int(fields[10]),
                    io_in_progress=int(fields[11]),
                    time_doing_io_ms=int(fields[12]),
                    weighted_io_time_ms=int(fields[13]),
                )
            )
        except ValueError:
            continue
    return stats


def compute_derived(curr: DiskStat, prev: DiskStat, interval: float) -> DerivedMetrics:
    d_reads = _delta(curr.reads_completed, prev.reads_completed)
    d_writes = _delta(curr.writes_completed, prev.writes_completed)
    d_sectors_read = _delta(curr.sectors_read, prev.sectors_read)
    d_sectors_written = _delta(curr.sectors_written, prev.sectors_written)
    d_time_reading = _delta(curr.time_reading_ms, prev.time_reading_ms)
    d_time_writing = _delta(curr.time_writing_ms, prev.time_writing_ms)
    d_io_time = _delta(curr.time_doing_io_ms, prev.time_doing_io_ms)
    d_weighted = _delta(curr.weighted_io_time_ms, prev.weighted_io_time_ms)

    return DerivedMetrics(
        device=curr.device,
        timestamp=curr.timestamp,
        interval_seconds=interval,
        read_iops=d_reads / interval,
        write_iops=d_writes / interval,
        read_throughput_kb=(d_sectors_read * 512) / 1024 / interval,
        write_throughput_kb=(d_sectors_written * 512) / 1024 / interval,
        io_utilization_pct=(d_io_time / (interval * 1000.0)) * 100.0,
        avg_queue_depth=(d_weighted / d_io_time) if d_io_time > 0 else 0.0,
        avg_read_latency_ms=(d_time_reading / d_reads) if d_reads > 0 else 0.0,
        avg_write_latency_ms=(d_time_writing / d_writes) if d_writes > 0 else 0.0,
    )


class Collector:
    """Reads /proc/diskstats and produces (DiskStat, DerivedMetrics | None) tuples.

    DerivedMetrics is None on the first poll for a given device because deltas need
    a prior snapshot.
    """

    def __init__(self, config: Config, clock=time.time):
        self.config = config
        self._clock = clock
        self._previous: dict[str, DiskStat] = {}

    def included(self, device: str) -> bool:
        if self.config.devices:
            return device in self.config.devices
        for prefix in self.config.exclude_device_prefixes:
            if device.startswith(prefix):
                return False
        return True

    def _read(self) -> tuple[str, float]:
        with open(self.config.diskstats_path, "r", encoding="utf-8") as f:
            text = f.read()
        return text, self._clock()

    def poll(self) -> list[tuple[DiskStat, DerivedMetrics | None]]:
        text, ts = self._read()
        results: list[tuple[DiskStat, DerivedMetrics | None]] = []
        for stat in parse_diskstats(text, ts):
            if not self.included(stat.device):
                continue
            derived: DerivedMetrics | None = None
            prev = self._previous.get(stat.device)
            if prev is not None:
                interval = stat.timestamp - prev.timestamp
                if interval > 0:
                    derived = compute_derived(stat, prev, interval)
            self._previous[stat.device] = stat
            results.append((stat, derived))
        return results

    def devices(self) -> Iterable[str]:
        return list(self._previous.keys())
