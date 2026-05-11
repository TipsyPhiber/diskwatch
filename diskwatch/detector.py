"""Z-score anomaly detector with consecutive-poll suppression and per-key cooldown."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .baseline import DeviceBaseline
from .models import DerivedMetrics


@dataclass
class Alert:
    timestamp: str
    device: str
    metric: str
    observed: float
    baseline_mean: float
    baseline_stddev: float
    zscore: float
    severity: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def classify_severity(z: float) -> str:
    az = abs(z)
    if az >= 10.0:
        return "emergency"
    if az >= 5.0:
        return "critical"
    return "warning"


def _format_zscore(z: float) -> str:
    if math.isinf(z):
        return "infinite"
    return f"{abs(z):.1f}"


def _iso(ts: float) -> str:
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


class AnomalyDetector:
    """Generates Alert objects when a metric's z-score crosses the threshold.

    Suppression rules:
      * A metric must remain anomalous for `min_duration_polls` consecutive polls
        before any alert is emitted (single-spike protection).
      * After firing, a (device, metric) pair is silent for `cooldown_seconds`,
        and the consecutive-poll counter is reset.
    """

    def __init__(
        self,
        z_threshold: float,
        min_duration_polls: int,
        cooldown_seconds: float,
    ):
        self.z_threshold = z_threshold
        self.min_duration_polls = max(1, int(min_duration_polls))
        self.cooldown_seconds = cooldown_seconds
        self._consec: dict[tuple[str, str], int] = {}
        self._last_alert: dict[tuple[str, str], float] = {}

    def evaluate(
        self,
        device: str,
        derived: DerivedMetrics,
        baseline: DeviceBaseline,
        now: float,
    ) -> list[Alert]:
        alerts: list[Alert] = []
        for metric, value in derived.as_metrics().items():
            key = (device, metric)
            z = baseline.zscore(metric, value)
            if z is None:
                continue

            if abs(z) >= self.z_threshold:
                self._consec[key] = self._consec.get(key, 0) + 1
                if self._consec[key] < self.min_duration_polls:
                    continue
                last = self._last_alert.get(key)
                if last is not None and (now - last) < self.cooldown_seconds:
                    continue
                direction = "above" if z >= 0 else "below"
                alerts.append(
                    Alert(
                        timestamp=_iso(now),
                        device=device,
                        metric=metric,
                        observed=value,
                        baseline_mean=baseline.mean(metric),
                        baseline_stddev=baseline.stddev(metric),
                        zscore=z,
                        severity=classify_severity(z),
                        message=(
                            f"{metric} on {device} is {_format_zscore(z)} "
                            f"standard deviations {direction} baseline"
                        ),
                    )
                )
                self._last_alert[key] = now
                self._consec[key] = 0
            else:
                self._consec[key] = 0
        return alerts
