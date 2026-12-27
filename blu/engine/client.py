"""How a caller asks Blu Engine for something: a task, never a model."""

import base64
from pathlib import Path

from blu import paths, wire


class EngineError(Exception):
    pass


def ask(task: str, timeout: float = 3600, **fields) -> dict:
    reply = wire.call(paths.socket("engine"), {"task": task, **fields}, timeout=timeout)
    if not reply.get("ok"):
        raise EngineError(reply.get("error", "failed"))
    return reply


def chat(task: str, system: str, user: str, max_tokens: int = 512, temperature: float = 0.2, json_only=False) -> str:
    return chat_reply(task, system, user, max_tokens, temperature, json_only)["text"]


def chat_reply(task: str, system: str, user: str, max_tokens: int = 512, temperature: float = 0.2,
               json_only=False) -> dict:
    """The engine's whole answer: "text", and "model" (which model answered: a local id or "cloud:<OpenRouter id>"),
    and "fallback" when the cloud model given the task could not answer and the local one did."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    return ask(task, messages=messages, max_tokens=max_tokens, temperature=temperature, json=json_only)


def transcribe_live(audio: Path | str, language: str, seconds: float = 0.0) -> dict:
    """A piece of a meeting, heard by the model the admin gave live listening (the cloud, or Whisper on the box)."""
    return ask("transcribe-live", audio=str(audio), language=language, seconds=seconds, timeout=600)


def transcribe(audio: Path | str, language: str, beam: int | None = None) -> dict:
    return ask("transcribe", audio=str(audio), language=language, beam=beam)


def detect(texts: list[str]) -> list[float]:
    return ask("detect", texts=texts)["scores"]


def speak(text: str, out: Path | str) -> dict:
    return ask("speak", text=text, out=str(out))


class Listening:
    """A live stream: send() 16 kHz s16le mono audio; events() yields the engine's events, until "done"."""

    def __init__(self, ready: bool = False):
        self.conn = wire.connect(paths.socket("engine"), timeout=None)
        self.conn.send({"task": "listen", "ready": bool(ready)})

    def send(self, pcm: bytes) -> None:
        self.conn.send({"audio": base64.b64encode(pcm).decode()})

    def end(self) -> None:
        self.conn.send({"end": True})

    def events(self):
        for event in self.conn.messages():
            yield event
            if event.get("event") in ("done", "error"):
                return

    def close(self) -> None:
        self.conn.close()
