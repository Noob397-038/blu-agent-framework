"""Which models are loaded, and the rule that only one big model is loaded at a time.

A job takes a lease on its model (`with manager.lease(model) as runner:`). Loading a big model waits for the jobs on
the big model already loaded to finish, then unloads it: models are swapped only between jobs, never in one. Small
models load beside it, and are unloaded after IDLE_S unused.
"""

import threading
import time
from contextlib import contextmanager

from blu.engine import gpu, runners
from blu.engine.catalogue import Model

IDLE_S = 600

KINDS = {"llm": runners.LlamaRunner, "whisper": runners.WhisperRunner, "detector": runners.DetectorRunner,
         "voice": runners.VoiceRunner}


class Manager:
    def __init__(self, kinds: dict | None = None, idle_s: float = IDLE_S):
        self.kinds = kinds or KINDS
        self.idle_s = idle_s
        self.loaded: dict[str, object] = {}       # model id -> runner
        self.users: dict[str, int] = {}           # model id -> jobs running on it
        self.last_used: dict[str, float] = {}
        self.models: dict[str, Model] = {}
        self._cond = threading.Condition()
        self.swaps = 0

    def big_loaded(self) -> str | None:
        return next((mid for mid in self.loaded if self.models[mid].big), None)

    @contextmanager
    def lease(self, model: Model):
        runner = self._acquire(model)
        try:
            yield runner
        finally:
            with self._cond:
                self.users[model.id] -= 1
                self.last_used[model.id] = time.monotonic()
                self._cond.notify_all()

    def _acquire(self, model: Model):
        with self._cond:
            self.models[model.id] = model
            while True:
                if model.id in self.loaded:
                    self.users[model.id] = self.users.get(model.id, 0) + 1
                    return self.loaded[model.id]
                other = self.big_loaded() if model.big else None
                if other is None:
                    break
                if self.users.get(other, 0) == 0:
                    self._unload(other)
                    self.swaps += 1
                    break
                self._cond.wait()
            if model.big:
                # Memory first: small models nobody is using make room for the big one (they load in seconds).
                for mid in [m for m in self.loaded if m != model.id and not self.models[m].big
                            and self.users.get(m, 0) == 0]:
                    self._unload(mid)
            self.users[model.id] = 1          # held while loading, so nobody unloads it under us
            self.loaded[model.id] = None
        try:
            runner = self.kinds[model.kind](model)
        except Exception:
            with self._cond:
                self.loaded.pop(model.id, None)
                self.users.pop(model.id, None)
                self._cond.notify_all()
            raise
        with self._cond:
            self.loaded[model.id] = runner
            self._cond.notify_all()
            return runner

    def _unload(self, model_id: str) -> None:
        runner = self.loaded.pop(model_id, None)
        self.users.pop(model_id, None)
        if runner is not None and hasattr(runner, "stop"):
            runner.stop()

    def tidy(self) -> None:
        """Unload small models nobody has used for a while (the big one stays until another big one is needed)."""
        with self._cond:
            now = time.monotonic()
            for mid in [m for m in self.loaded if not self.models[m].big and self.users.get(m, 0) == 0
                        and now - self.last_used.get(m, now) > self.idle_s]:
                self._unload(mid)

    def stop(self) -> None:
        with self._cond:
            for mid in list(self.loaded):
                self._unload(mid)

    def status(self) -> dict:
        with self._cond:
            loaded = {m: r for m, r in self.loaded.items() if r is not None}
            return {"loaded": sorted(loaded), "busy": {m: n for m, n in self.users.items() if n}, "swaps": self.swaps,
                    "device": gpu.device(next((r.card for r in loaded.values() if getattr(r, "card", None)), None)
                                         or gpu.recent_card())}
