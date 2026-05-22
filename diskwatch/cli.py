"""diskwatch CLI: monitor, status, report subcommands."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from collections import Counter as _Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .alertlog import AlertLog, read_alerts
from .baseline import DeviceBaseline
from .collector import Collector
from .config import Config, load_config
from .detector import AnomalyDetector
from .exporter import PromExporter
from .models import DerivedMetrics


def _split_csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diskwatch",
        description="Block device health monitor",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_mon = sub.add_parser("monitor", help="Start collection daemon")
    p_mon.add_argument("--config", default=None, help="Path to YAML config")
    p_mon.add_argument("--interval", type=float, dest="interval")
    p_mon.add_argument("--port", type=int, dest="port")
    p_mon.add_argument("--log", dest="log")
    p_mon.add_argument("--devices", help="Comma-separated device list")
    p_mon.add_argument("--exclude", help="Comma-separated device prefix exclusions")
    p_mon.add_argument("--z-threshold", type=float, dest="z_threshold")
    p_mon.add_argument("--window-days", type=float, dest="window_days")
    p_mon.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll and exit (used for smoke-testing).",
    )

    p_st = sub.add_parser("status", help="Print current metrics and exit")
    p_st.add_argument("--config", default=None)
    p_st.add_argument("--json", action="store_true", dest="as_json")
    p_st.add_argument(
        "--sample-interval",
        type=float,
        default=1.0,
        help="Seconds between the two snapshots used to compute deltas (default 1.0)",
    )

    p_rep = sub.add_parser("report", help="Summarize the alert log")
    p_rep.add_argument("--config", default=None)
    p_rep.add_argument("--since", default="24h")
    p_rep.add_argument("--device", default=None)
    p_rep.add_argument("--json", action="store_true", dest="as_json")

    return parser


def _config_from_args(args: argparse.Namespace) -> Config:
    overrides: dict[str, Any] = {}
    if getattr(args, "interval", None) is not None:
        overrides["collect_interval_seconds"] = args.interval
    if getattr(args, "port", None) is not None:
        overrides["prometheus_port"] = args.port
    if getattr(args, "log", None) is not None:
        overrides["alert_log_path"] = args.log
    devices = _split_csv(getattr(args, "devices", None))
    if devices is not None:
        overrides["devices"] = devices
    excludes = _split_csv(getattr(args, "exclude", None))
    if excludes is not None:
        overrides["exclude_device_prefixes"] = excludes
    if getattr(args, "z_threshold", None) is not None:
        overrides["z_threshold"] = args.z_threshold
    if getattr(args, "window_days", None) is not None:
        overrides["baseline_window_days"] = args.window_days
    return load_config(getattr(args, "config", None), overrides)


def parse_duration(s: str) -> timedelta:
    s = s.strip().lower()
    if not s:
        raise ValueError("empty duration")
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    unit = s[-1]
    if unit in units:
        return timedelta(seconds=float(s[:-1]) * units[unit])
    return timedelta(seconds=float(s))


def _parse_alert_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def run_monitor(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    collector = Collector(config)
    detector = AnomalyDetector(
        z_threshold=config.z_threshold,
        min_duration_polls=config.min_anomaly_duration_polls,
        cooldown_seconds=config.alert_cooldown_seconds,
    )
    alert_log = AlertLog(
        config.alert_log_path,
        max_bytes=config.alert_log_max_bytes,
        backup_count=config.alert_log_backup_count,
    )
    exporter = PromExporter(config.prometheus_port, host=config.prometheus_host)
    if not args.once:
        try:
            exporter.start()
        except OSError as e:
            print(
                f"diskwatch: failed to start Prometheus server on "
                f"{config.prometheus_host}:{config.prometheus_port}: {e}",
                file=sys.stderr,
            )
            return 2

    stop = threading.Event()

    def _handle_signal(signum, frame):
        stop.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    baselines: dict[str, DeviceBaseline] = {}

    print(
        f"diskwatch monitor: polling {config.diskstats_path} every "
        f"{config.collect_interval_seconds}s; exporter on "
        f"{config.prometheus_host}:{config.prometheus_port}; "
        f"alerts → {config.alert_log_path}",
        file=sys.stderr,
    )

    try:
        while not stop.is_set():
            tick = time.time()
            for stat, derived in collector.poll():
                if derived is None:
                    continue
                baseline = baselines.setdefault(
                    stat.device,
                    DeviceBaseline(
                        stat.device,
                        window_size=config.window_size,
                        min_observations=config.min_observations,
                    ),
                )
                baseline.update_many(derived.as_metrics())
                exporter.update(derived, baseline)
                if baseline.is_ready():
                    for alert in detector.evaluate(
                        stat.device, derived, baseline, stat.timestamp
                    ):
                        alert_log.write(alert)
                        exporter.record_alert(alert)
                        print(
                            f"[{alert.severity}] {alert.device} {alert.metric}: "
                            f"z={alert.zscore:.2f} observed={alert.observed:.3f} "
                            f"baseline_mean={alert.baseline_mean:.3f}",
                            file=sys.stderr,
                        )
            if args.once:
                break
            elapsed = time.time() - tick
            stop.wait(max(0.0, config.collect_interval_seconds - elapsed))
    except Exception as e:
        print(f"diskwatch: an error occurred: {e}", file=sys.stderr)
        return 1
    finally:
        alert_log.close()
        exporter.stop()
    return 0


def run_status(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    collector = Collector(config)
    collector.poll()
    time.sleep(max(0.05, args.sample_interval))
    snapshots = collector.poll()

    rows: list[dict[str, Any]] = []
    for stat, derived in snapshots:
        if derived is None:
            continue
        rows.append(
            {
                "device": stat.device,
                "read_iops": derived.read_iops,
                "write_iops": derived.write_iops,
                "read_kb_s": derived.read_throughput_kb,
                "write_kb_s": derived.write_throughput_kb,
                "io_util_pct": derived.io_utilization_pct,
                "avg_read_lat_ms": derived.avg_read_latency_ms,
                "avg_write_lat_ms": derived.avg_write_latency_ms,
                "queue_depth": derived.avg_queue_depth,
                "in_progress": stat.io_in_progress,
            }
        )

    if args.as_json:
        print(json.dumps({"devices": rows}, indent=2))
        return 0

    if not rows:
        print("No devices to report.")
        return 0

    headers = [
        ("device", "device"),
        ("read_iops", "r_iops"),
        ("write_iops", "w_iops"),
        ("read_kb_s", "r_kb/s"),
        ("write_kb_s", "w_kb/s"),
        ("io_util_pct", "util%"),
        ("avg_read_lat_ms", "r_lat_ms"),
        ("avg_write_lat_ms", "w_lat_ms"),
        ("queue_depth", "qdepth"),
        ("in_progress", "in_flight"),
    ]

    def fmt(key: str, row: dict[str, Any]) -> str:
        v = row[key]
        if isinstance(v, float):
            return f"{v:.2f}"
        return str(v)

    widths = {
        key: max(len(label), max(len(fmt(key, r)) for r in rows))
        for key, label in headers
    }
    header_line = "  ".join(label.ljust(widths[key]) for key, label in headers)
    print(header_line)
    print("-" * len(header_line))
    for r in rows:
        print("  ".join(fmt(key, r).ljust(widths[key]) for key, _ in headers))
    return 0


def run_report(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    try:
        since = parse_duration(args.since)
    except ValueError as e:
        print(f"diskwatch: invalid --since value {args.since!r}: {e}", file=sys.stderr)
        return 2
    cutoff = datetime.now(tz=timezone.utc) - since

    log_path = Path(config.alert_log_path)
    if not log_path.exists():
        print(f"No alert log at {log_path}.")
        return 0

    alerts: list[dict] = []
    for record in read_alerts(log_path):
        ts_raw = record.get("timestamp")
        if not ts_raw:
            continue
        try:
            ts = _parse_alert_ts(ts_raw)
        except ValueError:
            continue
        if ts < cutoff:
            continue
        if args.device and record.get("device") != args.device:
            continue
        alerts.append(record)

    if args.as_json:
        print(json.dumps({"since": args.since, "alerts": alerts}, indent=2))
        return 0

    if not alerts:
        print(f"No alerts in the last {args.since}.")
        return 0

    by_device_sev: _Counter = _Counter()
    by_metric: _Counter = _Counter()
    for a in alerts:
        by_device_sev[(a.get("device", "?"), a.get("severity", "?"))] += 1
        by_metric[a.get("metric", "?")] += 1

    print(f"diskwatch report — last {args.since} ({len(alerts)} alert(s))")
    print()
    print("Alerts by device and severity:")
    for (device, severity), count in sorted(by_device_sev.items()):
        print(f"  {device:<12} {severity:<10} {count}")

    print()
    print("Top anomalous metrics:")
    for metric, count in by_metric.most_common(10):
        print(f"  {metric:<28} {count}")

    print()
    print("Most recent alerts:")
    for a in sorted(alerts, key=lambda x: x.get("timestamp", ""))[-10:]:
        print(
            f"  {a.get('timestamp')}  {a.get('device','?'):<10} "
            f"{a.get('severity','?'):<10} {a.get('metric','?'):<24} "
            f"z={a.get('zscore', 0):.2f} observed={a.get('observed', 0):.3f}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "monitor":
        return run_monitor(args)
    if args.command == "status":
        return run_status(args)
    if args.command == "report":
        return run_report(args)
    parser.error(f"unknown command {args.command}")
    return 2
