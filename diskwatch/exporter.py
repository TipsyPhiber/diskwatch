"""Prometheus HTTP exporter exposing per-device gauges and alert counters."""

from __future__ import annotations

import math

from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server

from .baseline import DeviceBaseline
from .detector import Alert
from .models import DerivedMetrics


class PromExporter:
    def __init__(self, port: int, host: str = "0.0.0.0"):
        self.port = port
        self.host = host
        self.registry = CollectorRegistry()
        g = lambda name, doc, labels=("device",): Gauge(
            name, doc, list(labels), registry=self.registry
        )
        self.read_iops = g("diskwatch_read_iops", "Current read IOPS")
        self.write_iops = g("diskwatch_write_iops", "Current write IOPS")
        self.read_throughput_kb = g(
            "diskwatch_read_throughput_kb", "Read throughput KB/s"
        )
        self.write_throughput_kb = g(
            "diskwatch_write_throughput_kb", "Write throughput KB/s"
        )
        self.io_utilization_pct = g(
            "diskwatch_io_utilization_pct", "I/O utilization %"
        )
        self.avg_read_latency_ms = g(
            "diskwatch_avg_read_latency_ms", "Average read latency ms"
        )
        self.avg_write_latency_ms = g(
            "diskwatch_avg_write_latency_ms", "Average write latency ms"
        )
        self.anomaly_zscore = g(
            "diskwatch_anomaly_zscore",
            "Current z-score per metric",
            labels=("device", "metric"),
        )
        self.baseline_ready = g(
            "diskwatch_baseline_ready", "1 if baseline is warmed up"
        )
        self.alerts_total = Counter(
            "diskwatch_alerts_total",
            "Total alerts emitted",
            ["device", "severity"],
            registry=self.registry,
        )
        self._server = None

    def start(self) -> None:
        if self._server is not None:
            return
        self._server, _ = start_http_server(
            self.port, addr=self.host, registry=self.registry
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None

    def update(self, derived: DerivedMetrics, baseline: DeviceBaseline) -> None:
        d = derived.device
        self.read_iops.labels(device=d).set(derived.read_iops)
        self.write_iops.labels(device=d).set(derived.write_iops)
        self.read_throughput_kb.labels(device=d).set(derived.read_throughput_kb)
        self.write_throughput_kb.labels(device=d).set(derived.write_throughput_kb)
        self.io_utilization_pct.labels(device=d).set(derived.io_utilization_pct)
        self.avg_read_latency_ms.labels(device=d).set(derived.avg_read_latency_ms)
        self.avg_write_latency_ms.labels(device=d).set(derived.avg_write_latency_ms)
        self.baseline_ready.labels(device=d).set(1.0 if baseline.is_ready() else 0.0)
        if baseline.is_ready():
            for metric, value in derived.as_metrics().items():
                z = baseline.zscore(metric, value)
                if z is None or not math.isfinite(z):
                    continue
                self.anomaly_zscore.labels(device=d, metric=metric).set(z)

    def record_alert(self, alert: Alert) -> None:
        self.alerts_total.labels(device=alert.device, severity=alert.severity).inc()
