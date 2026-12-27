"""Audit: every decision and every action Blu takes on its own, one JSON line each, never rewritten.

BLU_ROOT/audit/audit.jsonl. Nothing secret is ever written here (no passcode, passphrase or password)."""

import json
import os
import threading
from datetime import datetime

from blu import paths

_lock = threading.Lock()


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(actor: str, action: str, **details) -> dict:
    entry = {"t": now(), "actor": actor, "action": action, **details}
    folder = paths.root() / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "audit.jsonl"
    with _lock:
        new = not path.exists()
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if new:
            try:
                os.chmod(path, 0o660)          # every Blu account appends to it (group blu-sockets)
            except OSError:
                pass
    return entry


def read(limit: int = 200) -> list[dict]:
    path = paths.root() / "audit" / "audit.jsonl"
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries
