"""Where Blu keeps everything. One place, so a test (or a developer's laptop) can move all of it with three variables:

    BLU_ROOT     Blu's state (default /var/lib/blu, on Blu AOS's State volume)
    BLU_RUN      its sockets (default /run/blu)
    BLU_MODELS   the models volume (default /var/lib/bluaos/models, read-only but for the model installer)

The room's folders (plan v1 section 1.3) are under BLU_ROOT/room:

    quarantine/   what readers bring in, unchecked; Blu never reads it
    in/           fixed forms gate 2 made from it; the only outside content Blu reads
    rejected/     what gate 2 refused, with why
    out/          what Blu made (notes, approval cards, voice)
    handoff/      a doer's fixed request, from Blu, waiting for its doer
    jobs/         Blu's job records, so a power cut loses nothing
    memory/       Blu's memory, filled only from fixed forms
"""

import os
from pathlib import Path

ROOM_FOLDERS = ("quarantine", "in", "out", "handoff", "rejected", "jobs", "memory")


def root() -> Path:
    return Path(os.environ.get("BLU_ROOT", "/var/lib/blu"))


def run() -> Path:
    return Path(os.environ.get("BLU_RUN", "/run/blu"))


def models() -> Path:
    return Path(os.environ.get("BLU_MODELS", "/var/lib/bluaos/models"))


def room(folder: str = "") -> Path:
    if folder and folder.split("/")[0] not in ROOM_FOLDERS:
        raise ValueError(f"not a room folder: {folder}")
    return root() / "room" / folder if folder else root() / "room"


def socket(name: str) -> Path:
    """engine, run, vault, link, gate, live, reach"""
    return run() / f"{name}.sock"


def ensure_room() -> None:
    """Make the room's folders (on Blu AOS, systemd-tmpfiles makes them with their owners: packaging/tmpfiles.conf)."""
    for folder in ROOM_FOLDERS:
        room(folder).mkdir(parents=True, exist_ok=True)
    run().mkdir(parents=True, exist_ok=True)
