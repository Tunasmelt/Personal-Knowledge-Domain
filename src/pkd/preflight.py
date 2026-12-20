"""Checks before a scheduled run: on AC power, local model server up, GPU present (warning only)."""
from __future__ import annotations

import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path


def on_ac_power() -> bool | None:
    """True/False when it can tell, None when it can't (desktops usually report nothing)."""
    system = platform.system()
    try:
        if system == "Linux":
            supplies = list(Path("/sys/class/power_supply").glob("*"))
            mains = [p for p in supplies if (p / "type").exists() and (p / "type").read_text().strip() == "Mains"]
            if not mains:
                return None
            return any((p / "online").read_text().strip() == "1" for p in mains)
        if system == "Darwin":
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
            return "AC Power" in out if out else None
        if system == "Windows":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                            ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            s = Status()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
                return {0: False, 1: True}.get(s.ACLineStatus)
    except Exception:
        return None
    return None


def has_gpu() -> bool:
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return True   # Apple silicon: Metal
    return shutil.which("nvidia-smi") is not None or Path("/dev/kfd").exists()


def local_llm_up(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/version", timeout=3):  # noqa: S310
            return True
    except Exception:
        return False


def preflight(base_url: str) -> tuple[list[str], list[str]]:
    """Return (blocking problems, warnings)."""
    blocking, warnings = [], []
    if on_ac_power() is False:
        blocking.append("running on battery")
    if not local_llm_up(base_url):
        blocking.append(f"local model server not reachable at {base_url}")
    if not has_gpu():
        warnings.append("no GPU found; local filtering and summarising will be slow")
    return blocking, warnings
