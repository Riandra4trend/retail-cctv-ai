"""Optional MLflow logging that degrades to a no-op when MLflow is not installed/configured."""

from __future__ import annotations

import contextlib
import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


@contextlib.contextmanager
def run(experiment: str, run_name: str | None = None, params: dict[str, Any] | None = None) -> Iterator[Any]:
    """Context manager yielding an object with ``log_metrics``, ``log_artifact`` and ``log_dict``."""
    try:
        import mlflow  # type: ignore[import-not-found]
    except ImportError:
        log.info("mlflow not installed; metrics are only written locally")
        yield _NullRun()
        return
    if os.environ.get("MLFLOW_TRACKING_URI") is None:
        log.info("MLFLOW_TRACKING_URI not set; using local ./mlruns")
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        if params:
            mlflow.log_params({k: _short(v) for k, v in params.items()})
        yield _MlflowRun(mlflow)


def _short(v: Any) -> Any:
    s = v if isinstance(v, (int, float, bool)) else str(v)
    return s[:250] if isinstance(s, str) else s


class _NullRun:
    def log_metrics(self, metrics: dict[str, float], step: int | None = None) -> None:
        log.info("metrics%s: %s", f" (step {step})" if step is not None else "", metrics)

    def log_artifact(self, path: str | Path) -> None:
        log.info("artifact: %s", path)

    def log_dict(self, data: dict[str, Any], name: str) -> None:
        log.info("%s: %s", name, json.dumps(data)[:500])


class _MlflowRun:
    def __init__(self, mlflow: Any) -> None:
        self._m = mlflow

    def log_metrics(self, metrics: dict[str, float], step: int | None = None) -> None:
        clean = {k: float(v) for k, v in metrics.items() if v is not None}
        self._m.log_metrics(clean, step=step)

    def log_artifact(self, path: str | Path) -> None:
        self._m.log_artifact(str(path))

    def log_dict(self, data: dict[str, Any], name: str) -> None:
        self._m.log_dict(data, name)
