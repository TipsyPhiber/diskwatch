# diskwatch

A block-device health monitor that reads I/O metrics from `/proc/diskstats`,
builds a statistical baseline per device, and flags anomalous patterns that
historically precede drive failures. Metrics are exposed as a Prometheus
endpoint and alerts are written to a JSONL log.

* Pure Python 3.11+. No third-party disk libraries.
* One Linux host. No remote agents, no databases.
* Detects anomalies via z-score against a rolling baseline.

## Architecture

```
┌─────────────────────────────────────────────────────┐
│                      CLI Layer                      │
│         monitor | status | report | --help          │
└────────────────────────┬────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────┐
│                   Collector                         │
│        Reads /proc/diskstats on interval            │
│        Parses fields into DiskStat dataclass        │
└────────────────────────┬────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────┐
│                 Baseline Engine                     │
│     Maintains rolling window of observations        │
│     Computes mean, stddev per metric per device     │
└──────────────┬─────────────────────┬────────────────┘
               │                     │
┌──────────────▼──────┐   ┌──────────▼──────────────┐
│  Anomaly Detector   │   │   Prometheus Exporter   │
│  Z-score per metric │   │  HTTP server on :9090   │
│  Writes JSON alerts │   │  /metrics endpoint      │
└─────────────────────┘   └─────────────────────────┘
```

## Install

```bash
git clone https://github.com/TipsyPhiber/diskwatch
cd diskwatch
pip install -r requirements.txt
```

Requires Linux with `/proc/diskstats` (kernel 4.18+).

## Quick start

```bash
# Run the monitor daemon
python -m diskwatch monitor

# In another terminal, scrape Prometheus
curl localhost:9090/metrics | grep diskwatch_

# Quick snapshot of current I/O
python -m diskwatch status

# Summarise alerts emitted in the last 24h
python -m diskwatch report --since 24h
```

The daemon polls `/proc/diskstats` every 5 seconds by default, builds a
per-device baseline over 7 days, and starts alerting once 24h of warmup data
is collected. During the warmup period no alerts are emitted but Prometheus
gauges are live.

## Subcommands

### `monitor`

Long-running daemon. Polls, updates the baseline, scores metrics, writes
alerts, and serves the Prometheus exporter.

```
python -m diskwatch monitor [--interval 5] [--port 9090] [--log ./alerts.jsonl]
                            [--devices sda,sdb] [--exclude loop,ram]
                            [--z-threshold 3.0] [--window-days 7]
                            [--config diskwatch.yaml]
```

### `status`

Polls `/proc/diskstats` twice (default 1s apart) and prints derived per-device
metrics. Pass `--json` for machine-readable output. Note that baseline state
lives in-memory in the daemon, so `status` only reports the current snapshot.

```
python -m diskwatch status [--json] [--sample-interval 1.0]
```

### `report`

Reads `alerts.jsonl`, filters by `--since` and `--device`, and prints alert
counts by device/severity, top anomalous metrics, and the most recent alerts.

```
python -m diskwatch report [--since 24h] [--device sda] [--json]
```

`--since` accepts a number followed by `s`, `m`, `h`, or `d` (e.g. `90m`,
`3d`, `7200s`).

## Derived metrics

Per-poll deltas computed from the cumulative kernel counters:

| Metric                  | How it is computed                                                |
| ----------------------- | ----------------------------------------------------------------- |
| `read_iops`             | Δ reads_completed / interval seconds                              |
| `write_iops`            | Δ writes_completed / interval seconds                             |
| `read_throughput_kb`    | (Δ sectors_read × 512) / 1024 / interval seconds                  |
| `write_throughput_kb`   | (Δ sectors_written × 512) / 1024 / interval seconds               |
| `io_utilization_pct`    | Δ time_doing_io_ms / (interval × 1000) × 100                      |
| `avg_queue_depth`       | Δ weighted_io_time_ms / Δ time_doing_io_ms                        |
| `avg_read_latency_ms`   | Δ time_reading_ms / Δ reads_completed                             |
| `avg_write_latency_ms`  | Δ time_writing_ms / Δ writes_completed                            |

Negative counter deltas (device reset / hot-removal) are clamped to zero.

## Prometheus metrics

All metrics use the `device` label; some add a `metric` or `severity` label.

| Name                              | Type    | Labels             |
| --------------------------------- | ------- | ------------------ |
| `diskwatch_read_iops`             | Gauge   | device             |
| `diskwatch_write_iops`            | Gauge   | device             |
| `diskwatch_read_throughput_kb`    | Gauge   | device             |
| `diskwatch_write_throughput_kb`   | Gauge   | device             |
| `diskwatch_io_utilization_pct`    | Gauge   | device             |
| `diskwatch_avg_read_latency_ms`   | Gauge   | device             |
| `diskwatch_avg_write_latency_ms`  | Gauge   | device             |
| `diskwatch_anomaly_zscore`        | Gauge   | device, metric     |
| `diskwatch_alerts_total`          | Counter | device, severity   |
| `diskwatch_baseline_ready`        | Gauge   | device             |

## Alert schema

One JSON object per line, appended to `alerts.jsonl`:

```json
{
  "timestamp": "2025-11-01T14:23:01Z",
  "device": "sda",
  "metric": "avg_write_latency_ms",
  "observed": 142.7,
  "baseline_mean": 4.3,
  "baseline_stddev": 1.1,
  "zscore": 125.8,
  "severity": "warning",
  "message": "avg_write_latency_ms on sda is 125.8 standard deviations above baseline"
}
```

Severity is assigned by `|zscore|`:

| Range       | Severity   |
| ----------- | ---------- |
| 3.0 – 5.0   | warning    |
| 5.0 – 10.0  | critical   |
| ≥ 10.0      | emergency  |

The log rotates at 50 MiB and retains the last 5 rotated files.

## Suppression rules

Two safeguards keep alert volume tame:

* **Sliding window** — a metric must exceed `z_threshold` on
  `min_anomaly_duration_polls` consecutive polls before an alert is emitted
  (default 3 polls = 15s at the default interval). One-poll spikes are
  ignored.
* **Cooldown** — once an alert fires for `(device, metric)`, the pair is
  silent for `alert_cooldown_seconds` (default 300s) and the consecutive-poll
  counter resets.

## Configuration

Settings are loaded in priority order: **CLI flags > `DISKWATCH_*` env vars >
`diskwatch.yaml` in the working directory > built-in defaults**.

See `diskwatch.yaml` in this repo for a sample with every setting documented.

## Tests

```bash
python -m pytest diskwatch/tests/ -v
```
