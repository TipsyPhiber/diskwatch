"""Unit tests for the /proc/diskstats parser and delta computation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from diskwatch.collector import Collector, compute_derived, parse_diskstats
from diskwatch.config import Config
from diskwatch.models import DiskStat


SAMPLE_DISKSTATS = """\
   7       0 loop0 14 0 34 0 0 0 0 0 0 0 0 0 0 0 0 0 0
   8       0 sda 1000 100 50000 5000 800 80 30000 2000 1 6000 7000 0 0 0 0 0 0
 259       0 nvme0n1 2000 200 80000 6000 1200 100 50000 1500 2 7500 9000 0 0 0 0 0 0
   1       0 ram0 0 0 0 0 0 0 0 0 0 0 0
"""


def test_parse_diskstats_extracts_expected_fields():
    stats = parse_diskstats(SAMPLE_DISKSTATS, timestamp=1000.0)
    by_device = {s.device: s for s in stats}

    assert set(by_device) >= {"loop0", "sda", "nvme0n1"}
    sda = by_device["sda"]
    assert sda.reads_completed == 1000
    assert sda.reads_merged == 100
    assert sda.sectors_read == 50000
    assert sda.time_reading_ms == 5000
    assert sda.writes_completed == 800
    assert sda.writes_merged == 80
    assert sda.sectors_written == 30000
    assert sda.time_writing_ms == 2000
    assert sda.io_in_progress == 1
    assert sda.time_doing_io_ms == 6000
    assert sda.weighted_io_time_ms == 7000
    assert sda.timestamp == 1000.0


def test_parse_diskstats_skips_short_lines():
    text = "8 0 sda 1 2 3\n"  # too few fields
    assert parse_diskstats(text, 1.0) == []


def test_parse_diskstats_skips_non_integer_garbage():
    text = "8 0 sda abc def ghi jkl mno pqr stu vwx yz1 a b c\n"
    assert parse_diskstats(text, 1.0) == []


def test_compute_derived_basic_rates():
    prev = DiskStat(
        device="sda",
        timestamp=0.0,
        reads_completed=100,
        reads_merged=0,
        sectors_read=2048,
        time_reading_ms=1000,
        writes_completed=50,
        writes_merged=0,
        sectors_written=1024,
        time_writing_ms=500,
        io_in_progress=0,
        time_doing_io_ms=1000,
        weighted_io_time_ms=2000,
    )
    curr = DiskStat(
        device="sda",
        timestamp=5.0,
        reads_completed=200,
        reads_merged=0,
        sectors_read=4096,
        time_reading_ms=1500,
        writes_completed=100,
        writes_merged=0,
        sectors_written=2048,
        time_writing_ms=1000,
        io_in_progress=0,
        time_doing_io_ms=1500,
        weighted_io_time_ms=3000,
    )
    d = compute_derived(curr, prev, interval=5.0)

    assert d.read_iops == pytest.approx(20.0)  # 100 reads / 5s
    assert d.write_iops == pytest.approx(10.0)  # 50 writes / 5s
    assert d.read_throughput_kb == pytest.approx(204.8)  # (2048 sectors * 512) / 1024 / 5
    assert d.write_throughput_kb == pytest.approx(102.4)
    assert d.io_utilization_pct == pytest.approx(10.0)  # 500ms / 5000ms
    assert d.avg_read_latency_ms == pytest.approx(5.0)  # 500ms / 100 reads
    assert d.avg_write_latency_ms == pytest.approx(10.0)  # 500ms / 50 writes
    assert d.avg_queue_depth == pytest.approx(2.0)  # 1000 weighted / 500 io


def test_compute_derived_handles_no_activity():
    prev = DiskStat(
        device="sda",
        timestamp=0.0,
        reads_completed=10,
        reads_merged=0,
        sectors_read=0,
        time_reading_ms=0,
        writes_completed=10,
        writes_merged=0,
        sectors_written=0,
        time_writing_ms=0,
        io_in_progress=0,
        time_doing_io_ms=0,
        weighted_io_time_ms=0,
    )
    curr = DiskStat(**{**prev.__dict__, "timestamp": 5.0})
    d = compute_derived(curr, prev, interval=5.0)
    assert d.read_iops == 0.0
    assert d.avg_read_latency_ms == 0.0
    assert d.avg_write_latency_ms == 0.0
    assert d.avg_queue_depth == 0.0


def test_compute_derived_treats_counter_reset_as_zero():
    prev = DiskStat(
        device="sda",
        timestamp=0.0,
        reads_completed=1000,
        reads_merged=0,
        sectors_read=2000,
        time_reading_ms=200,
        writes_completed=1000,
        writes_merged=0,
        sectors_written=2000,
        time_writing_ms=200,
        io_in_progress=0,
        time_doing_io_ms=200,
        weighted_io_time_ms=300,
    )
    # Counters all dropped to a smaller value: simulate device reset.
    curr = DiskStat(
        device="sda",
        timestamp=5.0,
        reads_completed=5,
        reads_merged=0,
        sectors_read=10,
        time_reading_ms=1,
        writes_completed=3,
        writes_merged=0,
        sectors_written=8,
        time_writing_ms=1,
        io_in_progress=0,
        time_doing_io_ms=1,
        weighted_io_time_ms=2,
    )
    d = compute_derived(curr, prev, interval=5.0)
    assert d.read_iops == 0.0
    assert d.write_iops == 0.0
    assert d.read_throughput_kb == 0.0


def test_collector_filters_excluded_prefixes(tmp_path: Path):
    diskstats = tmp_path / "diskstats"
    diskstats.write_text(SAMPLE_DISKSTATS)
    cfg = Config(diskstats_path=str(diskstats), exclude_device_prefixes=["loop", "ram"])
    clock = iter([1000.0, 1005.0])
    collector = Collector(cfg, clock=lambda: next(clock))
    snapshots = collector.poll()
    devices = [s.device for s, _ in snapshots]
    assert "loop0" not in devices
    assert "ram0" not in devices
    assert "sda" in devices
    assert "nvme0n1" in devices


def test_collector_first_poll_has_no_derived(tmp_path: Path):
    diskstats = tmp_path / "diskstats"
    diskstats.write_text(SAMPLE_DISKSTATS)
    cfg = Config(diskstats_path=str(diskstats))
    collector = Collector(cfg, clock=lambda: 1000.0)
    snapshots = collector.poll()
    assert all(d is None for _, d in snapshots)


def test_collector_second_poll_computes_derived(tmp_path: Path):
    diskstats = tmp_path / "diskstats"
    diskstats.write_text(SAMPLE_DISKSTATS)
    cfg = Config(diskstats_path=str(diskstats))
    times = iter([1000.0, 1005.0])
    collector = Collector(cfg, clock=lambda: next(times))
    collector.poll()

    # Bump sda counters in-place for a second snapshot.
    updated = """\
   7       0 loop0 14 0 34 0 0 0 0 0 0 0 0 0 0 0 0 0 0
   8       0 sda 1100 100 51024 5500 850 80 31024 2100 1 6500 7500 0 0 0 0 0 0
 259       0 nvme0n1 2100 200 81024 6500 1250 100 51024 1600 2 8000 9500 0 0 0 0 0 0
   1       0 ram0 0 0 0 0 0 0 0 0 0 0 0
"""
    diskstats.write_text(updated)
    snapshots = collector.poll()
    by_device = {s.device: d for s, d in snapshots if d is not None}
    sda = by_device["sda"]
    assert sda.read_iops == pytest.approx(20.0)  # (1100-1000)/5
    assert sda.write_iops == pytest.approx(10.0)  # (850-800)/5
    assert sda.read_throughput_kb == pytest.approx((1024 * 512) / 1024 / 5)


def test_collector_devices_allowlist_overrides_exclude(tmp_path: Path):
    diskstats = tmp_path / "diskstats"
    diskstats.write_text(SAMPLE_DISKSTATS)
    cfg = Config(diskstats_path=str(diskstats), devices=["loop0"])
    collector = Collector(cfg, clock=lambda: 1.0)
    snapshots = collector.poll()
    assert [s.device for s, _ in snapshots] == ["loop0"]
