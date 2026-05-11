"""Unit tests for the z-score anomaly detector."""

from __future__ import annotations

import pytest

from diskwatch.baseline import DeviceBaseline
from diskwatch.detector import AnomalyDetector, classify_severity
from diskwatch.models import DerivedMetrics


def _make_derived(latency: float, device: str = "sda", timestamp: float = 0.0) -> DerivedMetrics:
    return DerivedMetrics(
        device=device,
        timestamp=timestamp,
        interval_seconds=5.0,
        read_iops=10.0,
        write_iops=10.0,
        read_throughput_kb=100.0,
        write_throughput_kb=100.0,
        io_utilization_pct=20.0,
        avg_queue_depth=1.0,
        avg_read_latency_ms=5.0,
        avg_write_latency_ms=latency,
    )


def _seeded_baseline() -> DeviceBaseline:
    """A baseline seeded with low-variance 'normal' values for every metric we feed."""
    b = DeviceBaseline("sda", window_size=200, min_observations=10)
    sample = _make_derived(latency=4.0)
    metrics = sample.as_metrics()
    # Tiny alternating variation so stddev > 0 for every metric.
    for i in range(20):
        for name, value in metrics.items():
            b.update(name, value + (0.01 if i % 2 == 0 else -0.01))
    return b


def test_severity_classification():
    assert classify_severity(3.5) == "warning"
    assert classify_severity(5.0) == "critical"
    assert classify_severity(7.9) == "critical"
    assert classify_severity(10.0) == "emergency"
    assert classify_severity(-12.0) == "emergency"


def test_no_alert_before_min_duration_polls():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    # First two anomalous polls — no alert yet.
    derived = _make_derived(latency=500.0, timestamp=100.0)
    assert detector.evaluate("sda", derived, baseline, now=100.0) == []
    derived = _make_derived(latency=500.0, timestamp=105.0)
    assert detector.evaluate("sda", derived, baseline, now=105.0) == []


def test_alert_emitted_after_min_duration_polls():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    for t in (100.0, 105.0):
        detector.evaluate("sda", _make_derived(latency=500.0, timestamp=t), baseline, now=t)
    alerts = detector.evaluate("sda", _make_derived(latency=500.0, timestamp=110.0), baseline, now=110.0)
    latency_alerts = [a for a in alerts if a.metric == "avg_write_latency_ms"]
    assert len(latency_alerts) == 1
    alert = latency_alerts[0]
    assert alert.severity == "emergency"
    assert alert.zscore > 0
    assert alert.observed == 500.0
    assert "above" in alert.message


def test_cooldown_suppresses_repeat_alerts():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    # Three anomalous polls → alert at t=110.
    for t in (100.0, 105.0, 110.0):
        detector.evaluate("sda", _make_derived(latency=500.0, timestamp=t), baseline, now=t)
    # During cooldown, even three more anomalous polls should not produce another alert.
    new_alerts = []
    for t in (115.0, 120.0, 125.0):
        new_alerts.extend(
            detector.evaluate("sda", _make_derived(latency=500.0, timestamp=t), baseline, now=t)
        )
    assert [a for a in new_alerts if a.metric == "avg_write_latency_ms"] == []


def test_alert_fires_again_after_cooldown_expires():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    for t in (100.0, 105.0, 110.0):
        detector.evaluate("sda", _make_derived(latency=500.0, timestamp=t), baseline, now=t)
    # Past cooldown, three more consecutive polls should re-trigger.
    times = [500.0, 505.0, 510.0]
    fired = []
    for t in times:
        fired.extend(
            detector.evaluate("sda", _make_derived(latency=500.0, timestamp=t), baseline, now=t)
        )
    latency_alerts = [a for a in fired if a.metric == "avg_write_latency_ms"]
    assert len(latency_alerts) == 1


def test_normal_values_do_not_alert():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    for t in range(0, 30, 5):
        out = detector.evaluate(
            "sda", _make_derived(latency=4.0, timestamp=float(t)), baseline, now=float(t)
        )
        assert out == []


def test_consecutive_counter_resets_on_normal_poll():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=3, cooldown_seconds=300.0)
    # Two anomalous polls, then a normal one resets the counter.
    detector.evaluate("sda", _make_derived(latency=500.0, timestamp=0.0), baseline, now=0.0)
    detector.evaluate("sda", _make_derived(latency=500.0, timestamp=5.0), baseline, now=5.0)
    detector.evaluate("sda", _make_derived(latency=4.0, timestamp=10.0), baseline, now=10.0)
    # The next two anomalous polls should NOT alert (counter must rebuild to 3).
    a1 = detector.evaluate("sda", _make_derived(latency=500.0, timestamp=15.0), baseline, now=15.0)
    a2 = detector.evaluate("sda", _make_derived(latency=500.0, timestamp=20.0), baseline, now=20.0)
    assert [a for a in a1 + a2 if a.metric == "avg_write_latency_ms"] == []
    # A third one finally fires.
    a3 = detector.evaluate("sda", _make_derived(latency=500.0, timestamp=25.0), baseline, now=25.0)
    assert any(a.metric == "avg_write_latency_ms" for a in a3)


def test_alert_dict_contains_full_schema():
    baseline = _seeded_baseline()
    detector = AnomalyDetector(z_threshold=3.0, min_duration_polls=1, cooldown_seconds=300.0)
    alerts = detector.evaluate("sda", _make_derived(latency=500.0, timestamp=100.0), baseline, now=100.0)
    assert alerts, "expected at least one alert"
    d = alerts[0].to_dict()
    assert set(d) >= {
        "timestamp",
        "device",
        "metric",
        "observed",
        "baseline_mean",
        "baseline_stddev",
        "zscore",
        "severity",
        "message",
    }
