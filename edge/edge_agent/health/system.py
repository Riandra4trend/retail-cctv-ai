"""Device health: CPU / memory / disk (psutil), GPU (pynvml or ``nvidia-smi``), inference latency."""

from __future__ import annotations

import logging
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

log = logging.getLogger(__name__)

GPU_CACHE_SECONDS = 30.0


@dataclass(slots=True)
class SystemSample:
    cpu_pct: float | None = None
    mem_pct: float | None = None
    disk_free_gb: float | None = None
    gpu_util_pct: float | None = None
    gpu_mem_pct: float | None = None
    gpu_temp_c: float | None = None


class SystemMonitor:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self._gpu: tuple[float | None, float | None, float | None] = (None, None, None)
        self._gpu_t = -GPU_CACHE_SECONDS
        self._nvml = None
        self._nvml_handle = None
        self._smi = shutil.which("nvidia-smi")
        try:
            import pynvml  # optional

            pynvml.nvmlInit()
            self._nvml = pynvml
            self._nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            self._nvml = None
        psutil.cpu_percent(None)  # prime the counter (first call returns 0)

    def _gpu_sample(self) -> tuple[float | None, float | None, float | None]:
        now = time.monotonic()
        if now - self._gpu_t < GPU_CACHE_SECONDS:
            return self._gpu
        self._gpu_t = now
        try:
            if self._nvml is not None and self._nvml_handle is not None:
                util = self._nvml.nvmlDeviceGetUtilizationRates(self._nvml_handle)
                mem = self._nvml.nvmlDeviceGetMemoryInfo(self._nvml_handle)
                temp = self._nvml.nvmlDeviceGetTemperature(self._nvml_handle, 0)
                self._gpu = (float(util.gpu), 100.0 * mem.used / max(1, mem.total), float(temp))
            elif self._smi:
                out = subprocess.run(
                    [self._smi, "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                ).stdout.strip().splitlines()
                if out:
                    util, used, total, temp = (float(x) for x in out[0].split(",")[:4])
                    self._gpu = (util, 100.0 * used / max(1.0, total), temp)
        except Exception as exc:  # GPU telemetry is best effort
            log.debug("GPU telemetry unavailable: %s", exc)
            self._gpu = (None, None, None)
        return self._gpu

    def sample(self) -> SystemSample:
        try:
            disk = psutil.disk_usage(str(self.data_dir if self.data_dir.exists() else Path.cwd()))
            free = disk.free / 1e9
        except OSError:
            free = None
        gpu = self._gpu_sample()
        return SystemSample(
            cpu_pct=float(psutil.cpu_percent(None)),
            mem_pct=float(psutil.virtual_memory().percent),
            disk_free_gb=round(free, 2) if free is not None else None,
            gpu_util_pct=gpu[0],
            gpu_mem_pct=None if gpu[1] is None else round(gpu[1], 1),
            gpu_temp_c=gpu[2],
        )
