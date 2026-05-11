"""Unit tests for the rolling baseline engine."""

from __future__ import annotations

import math
import statistics

import pytest

from diskwatch.baseline import DeviceBaseline, _RollingStats


def test_rolling_stats_mean_and_stddev_match_statistics():
    rs = _RollingStats(maxlen=100)
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    for v in values:
        rs.add(v)
    assert rs.mean() == pytest.approx(statistics.fmean(values))
    assert rs.stddev() == pytest.approx(statistics.pstdev(values))


def test_rolling_stats_window_eviction_keeps_only_recent():
    rs = _RollingStats(maxlen=5)
    for v in [100.0, 100.0, 100.0, 100.0, 100.0]:
        rs.add(v)
    # Push five new values that evict the originals.
    for v in [1.0, 2.0, 3.0, 4.0, 5.0]:
        rs.add(v)
    assert len(rs) == 5
    assert rs.mean() == pytest.approx(3.0)
    assert rs.stddev() == pytest.approx(statistics.pstdev([1.0, 2.0, 3.0, 4.0, 5.0]))


def test_rolling_stats_variance_never_negative():
    rs = _RollingStats(maxlen=200)
    for _ in range(200):
        rs.add(42.0)
    assert rs.variance() >= 0.0
    assert rs.stddev() == pytest.approx(0.0)


def test_baseline_not_ready_before_min_observations():
    b = DeviceBaseline("sda", window_size=10, min_observations=5)
    for v in [1.0, 2.0, 3.0]:
        b.update("read_iops", v)
    assert not b.is_ready()
    assert b.zscore("read_iops", 999.0) is None


def test_baseline_ready_after_min_observations():
    b = DeviceBaseline("sda", window_size=20, min_observations=5)
    for v in [10.0, 11.0, 9.0, 10.5, 9.5]:
        b.update("read_iops", v)
    assert b.is_ready()
    z = b.zscore("read_iops", 10.0)
    assert z is not None
    assert abs(z) < 1.0  # ~0 std deviations from the mean


def test_baseline_zscore_matches_manual_computation():
    values = [4.0, 4.5, 5.0, 5.5, 6.0, 5.0, 4.7, 5.3, 4.8, 5.2]
    b = DeviceBaseline("sda", window_size=100, min_observations=10)
    for v in values:
        b.update("avg_write_latency_ms", v)
    mean = statistics.fmean(values)
    std = statistics.pstdev(values)
    observed = 50.0
    expected = (observed - mean) / std
    z = b.zscore("avg_write_latency_ms", observed)
    assert z == pytest.approx(expected)


def test_baseline_zscore_returns_inf_for_zero_stddev_above_mean():
    b = DeviceBaseline("sda", window_size=20, min_observations=5)
    for _ in range(5):
        b.update("write_iops", 0.0)
    z = b.zscore("write_iops", 50.0)
    assert z == math.inf


def test_baseline_zscore_returns_zero_for_constant_then_same_value():
    b = DeviceBaseline("sda", window_size=20, min_observations=5)
    for _ in range(5):
        b.update("write_iops", 7.0)
    assert b.zscore("write_iops", 7.0) == 0.0


def test_baseline_requires_window_geq_min_observations():
    with pytest.raises(ValueError):
        DeviceBaseline("sda", window_size=5, min_observations=10)


def test_baseline_summary_includes_each_metric():
    b = DeviceBaseline("sda", window_size=20, min_observations=2)
    b.update("read_iops", 1.0)
    b.update("read_iops", 2.0)
    b.update("write_iops", 5.0)
    b.update("write_iops", 7.0)
    summary = b.summary()
    assert set(summary) == {"read_iops", "write_iops"}
    assert summary["read_iops"]["mean"] == pytest.approx(1.5)
    assert summary["read_iops"]["count"] == 2.0
