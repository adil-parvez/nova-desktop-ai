"""CPU, RAM and disk information for the Settings page and the first-run check."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path

import psutil
from pydantic import BaseModel


class HardwareInfo(BaseModel):
    os: str
    os_version: str
    cpu: str
    cpu_cores_physical: int | None
    cpu_cores_logical: int | None
    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    cpu_percent: float
    meets_minimum: bool
    notes: list[str]


MIN_RAM_GB = 8.0
RECOMMENDED_RAM_GB = 16.0
MIN_DISK_GB = 10.0


def _cpu_name() -> str:
    name = platform.processor()
    if not name and Path("/proc/cpuinfo").exists():
        for line in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return name or platform.machine()


def collect(data_dir: Path) -> HardwareInfo:
    vm = psutil.virtual_memory()
    probe = data_dir if data_dir.exists() else Path(os.path.abspath(os.sep))
    disk_free = shutil.disk_usage(probe).free / 1e9
    ram_total = vm.total / 1e9
    notes: list[str] = []
    if ram_total < MIN_RAM_GB:
        notes.append("Less than 8 GB RAM: use a smaller model such as qwen3:1.7b.")
    elif ram_total < RECOMMENDED_RAM_GB - 1:
        notes.append("Under 16 GB RAM: close other heavy apps while NOVA works.")
    if disk_free < MIN_DISK_GB:
        notes.append("Less than 10 GB free disk space: model downloads may fail.")
    return HardwareInfo(
        os=platform.system(),
        os_version=platform.version(),
        cpu=_cpu_name(),
        cpu_cores_physical=psutil.cpu_count(logical=False),
        cpu_cores_logical=psutil.cpu_count(logical=True),
        ram_total_gb=round(ram_total, 1),
        ram_available_gb=round(vm.available / 1e9, 1),
        disk_free_gb=round(disk_free, 1),
        cpu_percent=psutil.cpu_percent(interval=None),
        meets_minimum=ram_total >= MIN_RAM_GB and disk_free >= MIN_DISK_GB,
        notes=notes,
    )


def process_usage() -> dict:
    """RAM/CPU of this backend process and, if found, the Ollama runner processes."""
    me = psutil.Process()
    out = {"backend_rss_mb": round(me.memory_info().rss / 1e6, 1), "ollama_rss_mb": 0.0}
    for p in psutil.process_iter(["name", "memory_info"]):
        name = (p.info.get("name") or "").lower()
        if name.startswith("ollama") and p.info.get("memory_info"):
            out["ollama_rss_mb"] += round(p.info["memory_info"].rss / 1e6, 1)
    return out
