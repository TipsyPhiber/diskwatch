# DiskWatch

DiskWatch is a tool designed to monitor disk usage and performance metrics, detect anomalies, and log alerts.

## Overview

The `diskwatch` project consists of several modules that work together to achieve its monitoring goals:

1. **Collector**: Reads `/proc/diskstats` and produces (DiskStat, DerivedMetrics | None) tuples.
2. **Baseline**: Maintains a rolling window for each tracked metric and calculates z-scores to detect anomalies.
3. **Detector**: Generates Alert objects when a metric's z-score crosses the threshold.
4. **AlertLog**: Logs alerts to files with rotation based on file size.
5. **Exporter**: Exports metrics to Prometheus.
6. **CLI**: Provides command-line interface for running different monitoring tasks.

## Modules

### diskwatch/collector.py
- Reads `/proc/diskstats` and computes derived metrics like IOPS, throughput, etc.
- Filters devices based on configuration.

### diskwatch/baseline.py
- Maintains a rolling window of metric values for each device.
- Calculates mean, standard deviation, and z-scores to detect anomalies.
- Provides methods to update metrics and check if the baseline is ready.

### diskwatch/detector.py
- Detects anomalies based on z-scores and generates Alert objects.
- Implements suppression rules to avoid false positives.

### diskwatch/alertlog.py
- Logs alerts to files with rotation when the file size reaches a certain limit.
- Provides methods to write alerts, rotate logs, and close log files.

### diskwatch/exporter.py
- Exports metrics to Prometheus for visualization and alerting.
- Updates Prometheus gauges with current metric values and records alerts.

### diskwatch/cli.py
- Provides command-line interface for running different monitoring tasks.
- Parses configuration from YAML, environment variables, and CLI arguments.

## Usage

To run the DiskWatch tool, use the following commands:

```bash
python -m diskwatch monitor --config path/to/config.yaml
python -m diskwatch status --config path/to/config.yaml
python -m diskwatch report --config path/to/config.yaml
```

## Configuration

The configuration can be specified in a YAML file or through environment variables. The CLI arguments will override the other sources.

## Testing

Unit tests are located in the `diskwatch/tests` directory. To run the tests, use:

```bash
pytest diskwatch/tests/
```

## Grafana dashboard

A ready-to-import dashboard lives at [`grafana/diskwatch-dashboard.json`](grafana/diskwatch-dashboard.json). It expects a Prometheus datasource scraping the exporter (default `:9090`) and provides:

- IOPS, throughput, latency, and I/O utilization per device
- Z-score per metric with threshold lines at 2 and 3
- Alert rate, max |z|, and a per-device/severity alert table
- A `device` template variable populated from `diskwatch_baseline_ready`
- Annotations on the alert counter so each alert appears as a marker on every panel

Import via **Grafana → Dashboards → New → Import** and paste the JSON, or provision it by dropping the file into your Grafana provisioning directory.

## Contributing

Contributions to DiskWatch are welcome! Please fork the repository and submit a pull request with your changes.
