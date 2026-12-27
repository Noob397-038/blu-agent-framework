"""blu-cloud: the cloud brain's one door (cloud.sock). Run: python3 -m blu.cloud.service

Only Blu Engine is answered (the caller's account comes from the socket): Blu, the gate and the shell ask the engine,
which routes a task the admin gave a cloud model here (blu/engine/service.py). Its key is Blu's vault's
`account:openrouter:key` (typed by the admin in Settings › Blu's brain; this service is its one reader), read for each
call and never written anywhere. Its traffic is the Security app's "Cloud brain" circuit (IPAccounting).

    {"op": "chat", "model", "messages", "max_tokens", "temperature", "json"} -> {"ok", "text", "model", "usage"}
    {"op": "transcribe", "model", "audio": path of a WAV, "language"}          -> {"ok", "text", "model"}
    {"op": "complete", "body": OpenAI chat body (tools allowed)}              -> {"ok", "reply": OpenRouter's answer}
    {"op": "models"}                                                          -> {"ok", "models": [...]}
    {"op": "check"}                                                           -> {"ok", "key": bool, "label", ...}
"""

import os
import threading
import time
from pathlib import Path

from blu import audit, paths, wire
from blu.cloud import openrouter

KEY_NAME = "account:openrouter:key"
MODELS_KEEP_S = 6 * 3600
AUDIO_MAX = 25 * 1024 * 1024


def engine_account() -> str:
    return os.environ.get("BLU_ENGINE_ACCOUNT", "blu-engine")


def vault_key(ask=None) -> str:
    try:
        if ask is not None:
            reply = ask({"op": "get", "name": KEY_NAME})
        else:
            reply = wire.call(paths.socket("vault"), {"op": "get", "name": KEY_NAME}, timeout=15)
    except OSError:
        return ""
    return str(reply.get("value", "")) if reply.get("ok") else ""


class Cloud:
    def __init__(self, key=vault_key, api=openrouter):
        self._key = key
        self.api = api
        self._models: tuple[float, list] = (0.0, [])
        self._lock = threading.Lock()

    def handle(self, request: dict, caller: str) -> dict:
        if caller != engine_account():
            return {"ok": False, "error": "not-allowed"}
        op = request.get("op")
        try:
            if op == "models":
                with self._lock:
                    made, found = self._models
                    if not found or time.monotonic() - made > MODELS_KEEP_S:
                        found = self.api.models()
                        self._models = (time.monotonic(), found)
                return {"ok": True, "models": found}
            key = self._key()
            if op == "check":
                if not key:
                    return {"ok": True, "key": False}
                try:
                    return {"key": True, **self.api.key_info(key)}
                except openrouter.CloudError as error:
                    # A key is there and OpenRouter refused it: said as that, never as "no key" (VM, 7 Nov).
                    return {"ok": False, "key": True, "error": str(error)}
            if op == "chat":
                reply = self.api.chat(key, str(request.get("model", "")), request.get("messages") or [],
                                      int(request.get("max_tokens", 512)), float(request.get("temperature", 0.2)),
                                      bool(request.get("json")))
                return {"ok": True, **reply}
            if op == "complete":
                body = request.get("body")
                if not isinstance(body, dict):
                    return {"ok": False, "error": "no body"}
                return {"ok": True, "reply": self.api.complete(key, body)}
            if op == "transcribe":
                path = Path(str(request.get("audio", "")))
                if not path.is_file() or path.stat().st_size > AUDIO_MAX:
                    return {"ok": False, "error": "no audio"}
                reply = self.api.transcribe(key, str(request.get("model", "")), path.read_bytes(),
                                            str(request.get("language", "bn")))
                return {"ok": True, **reply}
        except openrouter.CloudError as error:
            audit.log("blu-cloud", "the cloud did not answer", op=str(op), error=str(error)[:200])
            return {"ok": False, "error": str(error)}
        return {"ok": False, "error": "unknown"}


def main() -> None:
    cloud = Cloud()
    wire.serve(paths.socket("cloud"), wire.answer_each(cloud.handle), mode=0o660)
    threading.Event().wait()


if __name__ == "__main__":
    main()
