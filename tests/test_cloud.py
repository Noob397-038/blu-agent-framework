"""Blu's cloud brain (Siam, 7 Nov 2026: OpenRouter, the model chosen per task in Settings › Blu's brain).

OpenRouter itself is not reached from tests: a stand-in server on this machine speaks the same API (BLU_OPENROUTER_BASE).
The engine is tested with its runners faked: a task given a cloud model goes to blu-cloud; when the cloud cannot answer,
the task's own local model answers and the reply says so; only the shell may change the table; gate 2's checks never
leave the box.
"""

import json
import os
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

from blu import paths
from blu.cloud import openrouter
from blu.cloud.service import Cloud
from blu.engine import catalogue
from blu.engine.manager import Manager
from blu.engine.service import Engine
from tests.support import Sandboxed
from tests.test_engine import FAKES, FakeRunner


class StandIn(BaseHTTPRequestHandler):
    """OpenRouter's API, as much of it as Blu uses."""
    seen: list = []

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.endswith("/models"):
            self._send(200, {"data": [
                {"id": "google/gemini-2.5-flash", "name": "Gemini 2.5 Flash", "context_length": 1048576,
                 "architecture": {"input_modalities": ["text", "image", "audio"]},
                 "pricing": {"prompt": "0.0000003", "completion": "0.0000025"}},
                {"id": "openai/gpt-4o-mini", "name": "GPT-4o mini", "architecture": {"input_modalities": ["text"]}}]})
        elif self.path.endswith("/key"):
            if self.headers.get("Authorization") == "Bearer good-key":
                self._send(200, {"data": {"label": "blu", "limit": None, "usage": 0.12}})
            else:
                self._send(401, {"error": {"message": "No auth credentials found"}})
        else:
            self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        StandIn.seen.append((self.headers.get("Authorization"), body))
        if self.headers.get("Authorization") != "Bearer good-key":
            self._send(401, {"error": {"message": "User not found."}})
            return
        content = body["messages"][-1]["content"]
        if isinstance(content, list):          # audio in
            self._send(200, {"model": body["model"], "choices": [{"message": {"content": "আজকের মিটিং শুরু হচ্ছে"}}]})
        else:
            self._send(200, {"model": body["model"], "choices": [{"message": {"content": "cloud: " + content}}],
                             "usage": {"total_tokens": 9}})


class CloudTests(Sandboxed):
    def setUp(self):
        super().setUp()
        StandIn.seen = []
        self.http = HTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        os.environ["BLU_OPENROUTER_BASE"] = f"http://127.0.0.1:{self.http.server_port}/api/v1"

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        os.environ.pop("BLU_OPENROUTER_BASE", None)
        super().tearDown()

    def wav(self) -> str:
        path = self.tmp / "piece.wav"
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1), out.setsampwidth(2), out.setframerate(16000)
            out.writeframes(b"\0\0" * 1600)
        return str(path)

    def test_openrouter_chat_audio_models_and_key(self):
        reply = openrouter.chat("good-key", "openai/gpt-4o-mini", [{"role": "user", "content": "hi"}], json_only=True)
        self.assertEqual((reply["text"], reply["model"]), ("cloud: hi", "openai/gpt-4o-mini"))
        self.assertEqual(StandIn.seen[-1][1]["response_format"], {"type": "json_object"})
        heard = openrouter.transcribe("good-key", "google/gemini-2.5-flash", b"RIFF", "bn")
        self.assertEqual(heard["text"], "আজকের মিটিং শুরু হচ্ছে")
        audio = StandIn.seen[-1][1]["messages"][0]["content"][1]
        self.assertEqual((audio["type"], audio["input_audio"]["format"]), ("input_audio", "wav"))
        models = openrouter.models()
        self.assertEqual(models[0]["input"], ["text", "image", "audio"])
        self.assertTrue(openrouter.key_info("good-key")["ok"])
        with self.assertRaises(openrouter.CloudError) as said:
            openrouter.chat("bad-key", "x/y", [{"role": "user", "content": "hi"}])
        self.assertIn("401", str(said.exception))
        with self.assertRaises(openrouter.CloudError):
            openrouter.chat("", "x/y", [])                          # no key: nothing is sent at all

    def test_only_the_engine_is_answered_and_the_key_comes_from_the_vault(self):
        cloud = Cloud(key=lambda: "good-key")
        self.assertEqual(cloud.handle({"op": "chat", "model": "a/b", "messages": []}, "blu-mind"),
                         {"ok": False, "error": "not-allowed"})
        reply = cloud.handle({"op": "chat", "model": "a/b", "messages": [{"role": "user", "content": "hi"}]},
                             "blu-engine")
        self.assertEqual(reply["text"], "cloud: hi")
        heard = cloud.handle({"op": "transcribe", "model": "g/f", "audio": self.wav(), "language": "bn"}, "blu-engine")
        self.assertTrue(heard["ok"])
        self.assertFalse(Cloud(key=lambda: "").handle({"op": "chat", "model": "a/b", "messages": []}, "blu-engine")["ok"])
        self.assertEqual(Cloud(key=lambda: "").handle({"op": "check"}, "blu-engine"), {"ok": True, "key": False})
        refused = Cloud(key=lambda: "bad-key").handle({"op": "check"}, "blu-engine")
        self.assertEqual((refused["ok"], refused["key"]), (False, True))       # a refused key is not "no key"
        self.assertIn("401", refused["error"])


class BrainTests(Sandboxed):
    def setUp(self):
        super().setUp()
        FakeRunner.loads = []
        self.asked = []
        self.answer = {"ok": True, "text": "from the cloud", "model": "x"}
        self.engine = Engine(Manager(FAKES), limits={}, cloud=lambda r: self.asked.append(r) or dict(self.answer))

    def ask(self, task="talk", caller="blu-mind", **more):
        return self.engine.handle({"task": task, "messages": [{"role": "user", "content": "hi"}], **more}, caller)

    def test_only_the_shell_changes_the_brain_and_only_to_valid_models(self):
        self.assertEqual(self.engine.handle({"task": "set-brain", "tasks": {"talk": "cloud:a/b"}}, "blu-mind"),
                         {"ok": False, "error": "not-allowed"})
        brain = self.engine.handle({"task": "set-brain", "tasks": {
            "talk": "cloud:anthropic/claude-sonnet-4.5", "chat": "qwen3.5-4b", "review": "cloud:a/b",
            "transcribe-live": "cloud:google/gemini-2.5-flash", "mail": "whisper-turbo", "act": "cloud:bad name!"}}, "blu")
        self.assertEqual(brain["tasks"]["talk"], "cloud:anthropic/claude-sonnet-4.5")
        self.assertEqual(brain["tasks"]["chat"], "qwen3.5-4b")
        self.assertEqual(brain["tasks"]["review"], "qwen3.5-2b")          # gate 2 never leaves the box
        self.assertEqual(brain["tasks"]["transcribe-live"], "cloud:google/gemini-2.5-flash")
        self.assertEqual(brain["tasks"]["mail"], "qwen3.5-4b")            # not a model of its kind
        self.assertEqual(brain["tasks"]["act"], "qwen3.5-4b")
        back = self.engine.handle({"task": "set-brain", "tasks": {"talk": ""}}, "blu")
        self.assertEqual(back["tasks"]["talk"], "qwen3.5-4b")

    def test_a_cloud_task_goes_to_the_cloud_and_falls_back_to_the_box_saying_so(self):
        catalogue.set_tasks({"talk": "cloud:openai/gpt-4o-mini"})
        reply = self.ask()
        self.assertEqual((reply["text"], reply["model"]), ("from the cloud", "cloud:openai/gpt-4o-mini"))
        self.assertEqual(self.asked[-1]["model"], "openai/gpt-4o-mini")
        self.assertEqual(FakeRunner.loads, [])
        self.answer = {"ok": False, "error": "OpenRouter could not be reached: no network"}
        reply = self.ask()
        self.assertEqual((reply["model"], reply["text"]), ("qwen3.5-4b", "qwen3.5-4b: hi"))
        self.assertIn("could not be reached", reply["fallback"])

    def test_live_speech_in_the_cloud_and_on_the_box(self):
        catalogue.set_tasks({"transcribe-live": "cloud:google/gemini-2.5-flash"})
        self.answer = {"ok": True, "text": "আজকের মিটিং", "model": "x"}
        reply = self.engine.handle({"task": "transcribe-live", "audio": "/x.wav", "language": "bn", "seconds": 12.0},
                                   "blu-mind")
        self.assertEqual(reply["segments"], [{"start": 0.0, "end": 12.0, "text": "আজকের মিটিং"}])
        self.assertEqual(self.asked[-1]["op"], "transcribe")
