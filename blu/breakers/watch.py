"""The breakers, watch-only: each circuit's traffic measured and logged; nothing is ever tripped or cut.

A circuit's traffic is the sum of its systemd units' IP accounting (IPAccounting=yes on each unit; `systemctl show
-p IPIngressBytes,IPEgressBytes`, readable without privileges). "Everything else" is what the machine's network
interfaces carried (/proc/net/dev) less what the other circuits did.

BLU_ROOT/breakers/state.json   the circuits now (the Security app shows it)
BLU_ROOT/breakers/log.jsonl    a line a circuit a minute, and a line whenever a circuit goes over the highest rate
                               it has had so far ("would have tripped": the 2 learning weeks' material)
"""

import json
import subprocess
import threading
import time
from pathlib import Path

from blu import paths
from blu.audit import now

# (id, name, systemd units). Units that do not exist yet measure 0.
CIRCUITS = [
    ("meetings", "Meetings", []),                         # online meetings run in the session's browser this build
    ("downloads", "Downloads and updates", ["bluaos-update.service"]),
    ("mail", "Mail and messages", ["blu-reach.service"]),
    ("browser", "Browser agent", ["bluaos.service"]),
    ("models", "Model downloads", []),
    ("cloud", "Cloud brain", ["blu-cloud.service"]),  # OpenRouter, for the tasks the admin gave a cloud model
    ("worker", "Blu's worker", ["blu-worker.service"]),  # the worker's web tools (a third-party framework underneath Blu)
    ("else", "Everything else", None),
]
SAMPLE_S = 10
LOG_S = 60


def unit_bytes(unit: str) -> tuple[int, int]:
    done = subprocess.run(["systemctl", "show", "-p", "IPIngressBytes", "-p", "IPEgressBytes", unit],
                          capture_output=True, text=True)
    values = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)

    def number(key):
        try:
            value = int(values.get(key, "0"))
        except ValueError:
            return 0
        return 0 if value >= 2 ** 63 else value          # systemd says "[not set]" or UINT64_MAX when off
    return number("IPIngressBytes"), number("IPEgressBytes")


def interface_bytes(path: str | None = None) -> tuple[int, int]:
    """What the machine's own network interfaces carried. blu-gate has no network of its own (PrivateNetwork), so
    its /proc/net/dev shows only its loopback: the machine's are read through PID 1's namespace."""
    if path is None:
        path = "/proc/1/net/dev" if Path("/proc/1/net/dev").exists() else "/proc/net/dev"
    received = sent = 0
    for line in Path(path).read_text().splitlines()[2:]:
        name, _, data = line.partition(":")
        if name.strip() == "lo":
            continue
        fields = data.split()
        received += int(fields[0])
        sent += int(fields[8])
    return received, sent


class Watch:
    def __init__(self, units=unit_bytes, interfaces=interface_bytes, sample_s: float = SAMPLE_S, log_s: float = LOG_S):
        self.units, self.interfaces = units, interfaces
        self.sample_s, self.log_s = sample_s, log_s
        self.folder = paths.root() / "breakers"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.since = now()
        self.last: dict[str, tuple[int, int, float]] = {}
        self.peaks: dict[str, float] = {}
        self._logged = 0.0

    def sample(self) -> dict:
        moment = time.monotonic()
        totals = {}
        for cid, _name, units in CIRCUITS:
            if units is not None:
                pairs = [self.units(u) for u in units]
                totals[cid] = (sum(p[0] for p in pairs), sum(p[1] for p in pairs))
        machine = self.interfaces()
        known_in = sum(v[0] for v in totals.values())
        known_out = sum(v[1] for v in totals.values())
        totals["else"] = (max(0, machine[0] - known_in), max(0, machine[1] - known_out))
        circuits, lines = [], []
        log_now = moment - self._logged >= self.log_s
        for cid, name, units in CIRCUITS:
            got_in, got_out = totals[cid]
            before = self.last.get(cid)
            in_bps = out_bps = 0.0
            if before and moment > before[2]:
                span = moment - before[2]
                in_bps = max(0.0, (got_in - before[0]) / span)
                out_bps = max(0.0, (got_out - before[1]) / span)
            self.last[cid] = (got_in, got_out, moment)
            peak = self.peaks.get(cid, 0.0)
            note = ""
            if before and out_bps > peak and peak > 0:
                note = f"new highest sending rate ({out_bps:.0f} B/s): would be checked once the breakers are armed"
            self.peaks[cid] = max(peak, out_bps)
            circuits.append({"id": cid, "name": name, "units": units or [], "in_bps": round(in_bps),
                             "out_bps": round(out_bps), "in_bytes": got_in, "out_bytes": got_out,
                             "peak_out_bps": round(self.peaks[cid]), "updated": now()})
            if log_now or note:
                lines.append({"t": now(), "circuit": cid, "in_bps": round(in_bps), "out_bps": round(out_bps),
                              "note": note})
        state = {"mode": "watch-only", "since": self.since, "circuits": circuits}
        temp = self.folder / "state.json.part"
        temp.write_text(json.dumps(state, indent=1))
        temp.chmod(0o644)                      # the Security app (the shell's account) reads it
        temp.replace(self.folder / "state.json")
        if lines:
            with open(self.folder / "log.jsonl", "a") as out:
                for line in lines:
                    out.write(json.dumps(line) + "\n")
            (self.folder / "log.jsonl").chmod(0o644)
        if log_now:
            self._logged = moment
        return state

    def start(self) -> threading.Thread:
        def loop():
            while True:
                try:
                    self.sample()
                except Exception:
                    pass                    # watching must never take anything down
                time.sleep(self.sample_s)
        thread = threading.Thread(target=loop, daemon=True, name="breakers")
        thread.start()
        return thread
