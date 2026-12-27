"""blu-engine: Blu Engine's one API (engine.sock). Run: python3 -m blu.engine.service

Requests (JSON lines; the caller's account comes from the socket):
    {"task": "<a chat task>", "messages": [...], "max_tokens": n, "temperature": t, "json": bool}
        -> {"ok", "text", "model", "timings"}
    {"task": "transcribe", "audio": path, "language": "bn"|"en", "beam": n}
        -> {"ok", "segments": [{"start","end","text"}], "text", "model", "seconds"}
    {"task": "detect", "texts": [...]}             -> {"ok", "scores": [P(injection) per text]}
    {"task": "speak", "text": ..., "out": path}    -> {"ok", "path", "seconds"}
    {"task": "listen", "ready": bool}  then lines {"audio": base64 of 16 kHz s16le mono} ... {"end": true}
        -> a stream of events: {"event": "piece", "start", "end", "audio": base64} (speech, silences skipped)
                               {"event": "text", "text", "final", "start", "end"} (the live English listener)
                               {"event": "done"}
    {"task": "status"} -> {"ok", "loaded", "busy", "swaps", "tasks", "usage"}
    {"task": "brain"}  -> {"ok", "tasks", "defaults", "settable", "local": [{"id", "kind", "present"}]}
    {"task": "set-brain", "tasks": {task: model}}   (the shell only: Settings › Blu's brain) -> as "brain"
    {"task": "cloud-models"} / {"task": "cloud-check"}  (the shell only)  -> blu-cloud's answer

A task the admin gave a cloud model ("cloud:<OpenRouter id>") is asked of blu-cloud (blu/cloud/service.py), the one of
Blu's services with the internet; when the cloud cannot answer, the task's own local model answers instead and the
reply says so ("model" is then the local one, "fallback" says why). The engine itself has no network.

Limits: each caller has model time a day (LIMITS, seconds); a call over it is refused with the reason.
"""

import array
import base64
import json
import os
import threading
import time
from datetime import date

from blu import audit, paths, wire
from blu.engine import catalogue, runners
from blu.engine.manager import Manager

# Model time a day for each caller account, in seconds. Unknown callers get DEFAULT_LIMIT.
LIMITS = {"blu-mind": 8 * 3600, "blu-gate": 20 * 3600, "blu": 2 * 3600, "blu-worker": 6 * 3600}
DEFAULT_LIMIT = 3600


def worker_account() -> str:
    """Blu's worker (blu/worker/, a separate service): the only caller of "complete"."""
    return os.environ.get("BLU_WORKER_ACCOUNT", "blu-worker")


def shell_account() -> str:
    """Blu AOS's shell (Settings › Blu's brain): the only caller that may change which model does what."""
    return os.environ.get("BLU_SHELL_ACCOUNT", "blu")


def cloud_call(request: dict) -> dict:
    return wire.call(paths.socket("cloud"), request, timeout=180)


class Engine:
    def __init__(self, manager: Manager | None = None, limits: dict | None = None, cloud=None):
        self.cloud_call = cloud or cloud_call
        self.manager = manager or Manager()
        self.limits = LIMITS if limits is None else limits
        self.usage: dict[str, float] = {}
        self._day = date.today()
        self._lock = threading.Lock()

    # --- limits ------------------------------------------------------------------------------------------------

    def _check(self, caller: str) -> str | None:
        with self._lock:
            if date.today() != self._day:
                self._day, self.usage = date.today(), {}
            used, limit = self.usage.get(caller, 0.0), self.limits.get(caller, DEFAULT_LIMIT)
        if used >= limit:
            return f"{caller} has used its model time for today ({limit // 60} min)"
        return None

    def _spent(self, caller: str, seconds: float) -> None:
        with self._lock:
            self.usage[caller] = self.usage.get(caller, 0.0) + seconds

    # --- one request -------------------------------------------------------------------------------------------

    def brain(self) -> dict:
        return {"ok": True, "tasks": catalogue.tasks(), "defaults": dict(catalogue.DEFAULT_TASKS),
                "settable": list(catalogue.SETTABLE),
                "local": [{"id": m.id, "kind": m.kind, "present": m.present()} for m in catalogue.MODELS.values()
                          if m.kind in ("llm", "whisper")]}

    def cloud(self, request: dict) -> dict:
        try:
            return self.cloud_call(request)
        except (OSError, wire.WireError) as error:
            return {"ok": False, "error": f"the cloud brain is not running ({error})"}

    def handle(self, request: dict, caller: str) -> dict:
        task = request.get("task")
        if task == "status":
            return {"ok": True, **self.manager.status(), "tasks": catalogue.tasks(), "usage": self.usage}
        if task == "brain":
            return self.brain()
        if task in ("set-brain", "cloud-models", "cloud-check"):
            if caller != shell_account():
                return {"ok": False, "error": "not-allowed"}
            if task == "set-brain":
                catalogue.set_tasks(request.get("tasks") or {})
                audit.log(caller, "Blu's brain changed", tasks=catalogue.tasks())
                return self.brain()
            return self.cloud({"op": "models" if task == "cloud-models" else "check"})
        refused = self._check(caller)
        if refused:
            return {"ok": False, "error": refused}
        if task == "complete":
            return self.complete(request, caller)
        try:
            model = catalogue.model_for(task)
        except KeyError:
            return {"ok": False, "error": f"no such task: {task}"}
        if task == "transcribe" and request.get("language", "bn") == "bn":
            bangla = catalogue.model_for("transcribe-bn")
            if bangla.present():                         # else turbo, as before
                model = bangla
        if task == "transcribe-live" and not model.cloud:
            bangla = catalogue.model_for("transcribe-bn")
            model = bangla if request.get("language", "bn") == "bn" and bangla.present() \
                else catalogue.model_for("transcribe")
        started = time.monotonic()
        fallback = ""
        if model.cloud:
            try:
                reply = self._cloud_task(task, model, request)
            finally:
                self._spent(caller, time.monotonic() - started)
            if reply.get("ok"):
                return reply
            fallback = str(reply.get("error", "the cloud did not answer"))[:200]
            model = catalogue.local_for(task)
            if task == "transcribe-live":
                bangla = catalogue.model_for("transcribe-bn")
                model = bangla if request.get("language", "bn") == "bn" and bangla.present() \
                    else catalogue.model_for("transcribe")
            started = time.monotonic()
        try:
            with self.manager.lease(model) as runner:
                if model.kind == "llm":
                    reply = runner.chat(request.get("messages", []), int(request.get("max_tokens", 512)),
                                        float(request.get("temperature", 0.2)), bool(request.get("json")))
                elif task in ("transcribe", "transcribe-live"):
                    reply = runner.transcribe(request["audio"], request.get("language", "bn"), request.get("beam"))
                elif task == "detect":
                    reply = {"scores": runner.score([str(t) for t in request.get("texts", [])])}
                elif task == "speak":
                    reply = runner.speak(str(request["text"])[:1000], request["out"], float(request.get("speed", 1.0)))
                else:
                    return {"ok": False, "error": f"{task} is a stream: use listen"}
        except (runners.RunnerError, OSError, KeyError) as error:
            return {"ok": False, "error": str(error), "model": model.id}
        finally:
            self._spent(caller, time.monotonic() - started)
        reply = {"ok": True, "model": model.id, **reply}
        if fallback:
            reply["fallback"] = fallback
        return reply

    def complete(self, request: dict, caller: str) -> dict:
        """Blu's worker's model calls (OpenAI's chat format, tools and all), to the model the admin gave "work": an
        OpenRouter model through blu-cloud, or the local one (also when the cloud cannot answer). Only the worker."""
        if caller != worker_account():
            return {"ok": False, "error": "not-allowed"}
        body = request.get("body")
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return {"ok": False, "error": "no body"}
        model = catalogue.model_for("work")
        started = time.monotonic()
        fallback = ""
        if model.cloud:
            try:
                reply = self.cloud({"op": "complete", "body": {**body, "model": model.id[len(catalogue.CLOUD):]}})
            finally:
                self._spent(caller, time.monotonic() - started)
            if reply.get("ok"):
                return {"ok": True, "model": model.id, "reply": reply["reply"]}
            fallback = str(reply.get("error", "the cloud did not answer"))[:200]
            model = catalogue.local_for("work")
            started = time.monotonic()
        try:
            with self.manager.lease(model) as runner:
                answer = runner.complete(body)
        except (runners.RunnerError, OSError, KeyError, ValueError) as error:
            return {"ok": False, "error": str(error)[:300], "model": model.id}
        finally:
            self._spent(caller, time.monotonic() - started)
        reply = {"ok": True, "model": model.id, "reply": answer}
        if fallback:
            reply["fallback"] = fallback
        return reply

    def _cloud_task(self, task: str, model, request: dict) -> dict:
        name = model.id[len(catalogue.CLOUD):]
        if model.kind == "llm":
            reply = self.cloud({"op": "chat", "model": name, "messages": request.get("messages", []),
                                "max_tokens": int(request.get("max_tokens", 512)),
                                "temperature": float(request.get("temperature", 0.2)), "json": bool(request.get("json"))})
        elif task == "transcribe-live":
            reply = self.cloud({"op": "transcribe", "model": name, "audio": str(request.get("audio", "")),
                                "language": request.get("language", "bn")})
            if reply.get("ok"):
                reply["segments"] = [{"start": 0.0, "end": float(request.get("seconds", 0.0)), "text": reply["text"]}]
        else:
            return {"ok": False, "error": f"{task} cannot use a cloud model"}
        if reply.get("ok"):
            reply["model"] = model.id
        return reply

    # --- the live stream ---------------------------------------------------------------------------------------

    def listen(self, conn: wire.Connection, caller: str, counted: bool = True) -> None:
        """Speech pieces (silences skipped) and the live English listener's text, as the audio arrives."""
        vad = runners.VadRunner(catalogue.model_for("vad"))
        live_model = catalogue.model_for("listen")
        live = runners.LiveRunner(live_model) if live_model.present() else None
        started = time.monotonic()

        def piece_events(pieces):
            for start, end, samples in pieces:
                pcm = array.array("h", (max(-32768, min(32767, int(s * 32767))) for s in samples))
                conn.send({"event": "piece", "start": round(start, 2), "end": round(end, 2),
                           "audio": base64.b64encode(pcm.tobytes()).decode()})

        try:
            for message in conn.messages():
                if message.get("end"):
                    break
                raw = base64.b64decode(message.get("audio", ""))
                pcm = array.array("h")
                pcm.frombytes(raw[: len(raw) // 2 * 2])
                samples = [s / 32768 for s in pcm]
                piece_events(vad.feed(samples))
                if live is not None:
                    for event in live.feed(samples):
                        conn.send({"event": "text", **event})
            piece_events(vad.flush())
            conn.send({"event": "done"})
        finally:
            # Blu always ready listens all day for its name: only what it then transcribes counts, not the waiting.
            if counted:
                self._spent(caller, time.monotonic() - started)

    def connection(self, conn: wire.Connection, caller: str) -> None:
        for request in conn.messages():
            if request.get("task") == "listen":
                refused = self._check(caller)
                if refused:
                    conn.send({"event": "error", "error": refused})
                    return
                self.listen(conn, caller, counted=not request.get("ready"))
                return
            try:
                reply = self.handle(request, caller)
            except Exception as error:
                reply = {"ok": False, "error": f"{type(error).__name__}: {error}"}
            conn.send(reply)


def main() -> None:
    engine = Engine()
    server = wire.serve(paths.socket("engine"), engine.connection, mode=0o660)
    try:
        while True:
            time.sleep(60)
            engine.manager.tidy()
    except KeyboardInterrupt:
        server.shutdown()
        engine.manager.stop()


if __name__ == "__main__":
    main()
