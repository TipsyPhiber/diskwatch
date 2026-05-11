"""Config dataclass with layered loading: CLI flags > env (DISKWATCH_*) > YAML file > defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover - yaml is in requirements
    yaml = None


@dataclass
class Config:
    collect_interval_seconds: float = 5.0
    prometheus_port: int = 9090
    prometheus_host: str = "0.0.0.0"
    alert_log_path: str = "./alerts.jsonl"
    z_threshold: float = 3.0
    min_anomaly_duration_polls: int = 3
    alert_cooldown_seconds: float = 300.0
    baseline_window_days: float = 7.0
    min_observations: int = 288
    exclude_device_prefixes: list[str] = field(
        default_factory=lambda: ["loop", "ram", "sr"]
    )
    devices: list[str] = field(default_factory=list)
    diskstats_path: str = "/proc/diskstats"
    alert_log_max_bytes: int = 50 * 1024 * 1024
    alert_log_backup_count: int = 5

    @property
    def window_size(self) -> int:
        return max(
            1,
            int(self.baseline_window_days * 86400 / self.collect_interval_seconds),
        )


def _coerce(value: Any, target_type: type) -> Any:
    if value is None:
        return None
    if target_type is bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if target_type in (int, float):
        return target_type(value)
    if target_type is str:
        return str(value)
    if target_type is list or getattr(target_type, "__origin__", None) is list:
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return list(value)
    return value


def _field_type_map() -> dict[str, type]:
    return {f.name: f.type for f in fields(Config)}


def _resolve_type(raw: Any) -> type:
    """Map dataclass field annotations to a coercion target type."""
    if isinstance(raw, type):
        return raw
    # The annotations come through as strings under `from __future__ import annotations`.
    text = str(raw)
    if text.startswith("list"):
        return list
    if text == "int":
        return int
    if text == "float":
        return float
    if text == "bool":
        return bool
    return str


def load_yaml(path: str | os.PathLike[str]) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    if yaml is None:
        raise RuntimeError("PyYAML is required to load YAML configs")
    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Config file {path} must contain a mapping at the top level")
    return data


def load_env(prefix: str = "DISKWATCH_") -> dict[str, Any]:
    out: dict[str, Any] = {}
    names = {f.name for f in fields(Config)}
    for env_name, env_value in os.environ.items():
        if not env_name.startswith(prefix):
            continue
        key = env_name[len(prefix) :].lower()
        if key in names:
            out[key] = env_value
    return out


def load_config(
    yaml_path: str | os.PathLike[str] | None = None,
    cli_overrides: dict[str, Any] | None = None,
) -> Config:
    """Build a Config by layering YAML → env → CLI on top of defaults."""
    cfg = Config()
    type_map = {name: _resolve_type(t) for name, t in _field_type_map().items()}

    def apply(values: dict[str, Any]) -> None:
        for key, raw in values.items():
            if key not in type_map or raw is None:
                continue
            setattr(cfg, key, _coerce(raw, type_map[key]))

    if yaml_path is not None:
        apply(load_yaml(yaml_path))
    else:
        default_yaml = Path("diskwatch.yaml")
        if default_yaml.exists():
            apply(load_yaml(default_yaml))

    apply(load_env())

    if cli_overrides:
        apply(cli_overrides)

    return cfg
