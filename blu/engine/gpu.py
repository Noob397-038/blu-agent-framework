"""Blu Engine on the graphics card: whether there is an NVIDIA card Blu's models can run on, and what it has.

Blu Engine's llama-server and whisper-cli are built with every processor variant and CUDA as backends loaded at run
time (ggml's backend loader, ~/blu-bench/build-cuda.sh): where NVIDIA's driver runs a card of the GeForce 16/20 series
or newer (compute capability 7.5 and up, what CUDA 13 serves), the models run on it; anywhere else the same binaries
run on the processor. llama-server fits the model into the card's free memory by itself (its --fit), so this module
only says whether there is a card, for the runners' choices, and what it is, for Blu's status.

    BLU_GPU=off     never use the card (the runners are told so: -ngl 0 --device none, whisper-cli -ng)
    BLU_GPU=auto    (the default) use it when there is one

Nothing here needs more than reading: NVIDIA's /proc entry says whether its driver is loaded, and nvidia-smi (Blu AOS's
image carries it with the driver) says the card's name, memory and compute capability.
"""

import os
import subprocess
import time
from pathlib import Path

PROC = Path("/proc/driver/nvidia/version")
QUERY = "name,memory.total,memory.free,driver_version,compute_cap"
LOWEST = (7, 5)                                 # Turing: the oldest cards CUDA 13 serves


def wanted() -> bool:
    return os.environ.get("BLU_GPU", "auto").strip().lower() not in ("off", "no", "0", "cpu")


def _smi() -> str:
    return os.environ.get("BLU_NVIDIA_SMI", "nvidia-smi")


def card(proc: Path | None = None) -> dict | None:
    """The first NVIDIA card Blu's models can run on: {"name", "memory_mib", "free_mib", "driver", "compute"};
    None when there is none (no card, NVIDIA's driver not loaded, a card too old, or BLU_GPU=off)."""
    if not wanted():
        return None
    proc = proc or Path(os.environ.get("BLU_NVIDIA_PROC", str(PROC)))
    if not proc.exists():
        return None
    try:
        done = subprocess.run([_smi(), f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 5:
            continue
        name, total, free, driver, compute = parts
        try:
            major, minor = (int(x) for x in compute.split(".", 1))
            memory, available = int(float(total)), int(float(free))
        except ValueError:
            continue
        if (major, minor) < LOWEST:
            continue
        return {"name": name, "memory_mib": memory, "free_mib": available, "driver": driver,
                "compute": f"{major}.{minor}"}
    return None


_recent: tuple[float, dict | None] = (float("-inf"), None)


def recent_card(seconds: float = 60.0) -> dict | None:
    """card(), asked at most once a minute (for the status, which is asked often)."""
    global _recent
    if time.monotonic() - _recent[0] > seconds:
        _recent = (time.monotonic(), card())
    return _recent[1]


def llama_args(found: dict | None) -> list[str]:
    """llama-server's device arguments: with a card, its own defaults (all layers that fit, flash attention where
    the card has it); without one, nothing on any card."""
    return [] if found else ["-ngl", "0", "--device", "none"]


def whisper_args(found: dict | None) -> list[str]:
    return [] if found else ["-ng"]


def device(found: dict | None) -> dict:
    """What Blu's status says it runs on."""
    if found:
        return {"kind": "gpu", "name": found["name"], "memory_mib": found["memory_mib"], "driver": found["driver"]}
    return {"kind": "cpu", "name": "", "memory_mib": 0, "driver": ""}
