"""The runners: each kind of model, run the way that suits it. They know nothing of tasks or callers.

    LlamaRunner      llama.cpp's llama-server, one process for each loaded language model, on 127.0.0.1 inside
                     the engine's own network namespace (which has nothing else in it)
    WhisperRunner    whisper.cpp's whisper-cli, one run for each piece of speech
    DetectorRunner   the injection detector on ONNX Runtime
    VadRunner        Silero's voice detector (sherpa-onnx, ONNX Runtime): speech pieces out of a stream
    LiveRunner       the live English listener (a streaming zipformer, sherpa-onnx)
    VoiceRunner      Blu's English voice (Piper, through sherpa-onnx)
"""

import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

from blu.engine import gpu
from blu.engine.catalogue import Model, binary, threads

SAMPLE_RATE = 16000


class RunnerError(Exception):
    pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LlamaRunner:
    CONTEXT = 16384

    def __init__(self, model: Model, context: int = CONTEXT):
        self.model = model
        self.port = free_port()
        self.card = gpu.card()                  # on the graphics card when there is one (blu/engine/gpu.py)
        self.process = subprocess.Popen(
            [binary("llama-server"), "-m", str(model.path()), "-t", str(threads()), "-c", str(context),
             "--host", "127.0.0.1", "--port", str(self.port), "--no-mmproj", "--jinja", *gpu.llama_args(self.card)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._wait_ready()

    def _wait_ready(self, timeout: float = 300) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.process.poll() is not None:
                raise RunnerError(f"llama-server ended ({self.process.returncode}) loading {self.model.id}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as reply:
                    if json.loads(reply.read()).get("status") == "ok":
                        return
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(0.5)
        self.stop()
        raise RunnerError(f"{self.model.id} did not load in {timeout:.0f} s")

    def chat(self, messages: list, max_tokens: int = 512, temperature: float = 0.2, json_only: bool = False) -> dict:
        body = {"messages": messages, "max_tokens": max_tokens, "temperature": temperature,
                "chat_template_kwargs": {"enable_thinking": False}}
        if json_only:
            body["response_format"] = {"type": "json_object"}
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/chat/completions",
                                         data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=3600) as reply:
            data = json.loads(reply.read())
        timings = data.get("timings", {})
        return {"text": data["choices"][0]["message"].get("content") or "",
                "timings": {k: timings.get(k) for k in ("prompt_n", "prompt_per_second", "predicted_n",
                                                         "predicted_per_second", "prompt_ms", "predicted_ms")}}

    def complete(self, body: dict) -> dict:
        """OpenAI's chat completion as asked (tools included: llama-server's --jinja templates), answered whole."""
        clean = {k: body[k] for k in ("messages", "tools", "tool_choice", "max_tokens", "temperature", "top_p", "stop",
                                      "response_format", "parallel_tool_calls") if k in body}
        clean["stream"] = False
        clean.setdefault("chat_template_kwargs", {"enable_thinking": False})
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/chat/completions",
                                         data=json.dumps(clean).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=3600) as reply:
            return json.loads(reply.read())

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()


def speech_setting(name: str, default: int) -> int:
    """A speech setting the admin may change without a new build: BLU_ROOT/engine/speech.json, e.g. {"beam_bn": 5}."""
    from blu import paths
    try:
        value = json.loads((paths.root() / "engine" / "speech.json").read_text()).get(name, default)
        return int(value) if 1 <= int(value) <= 8 else default
    except (OSError, ValueError, TypeError):
        return default


class WhisperRunner:
    """whisper-cli for each piece. Bangla is decoded with one beam (decided 30 Oct), English with five."""

    def __init__(self, model: Model):
        self.model = model
        self.card = gpu.card()

    def transcribe(self, audio: str, language: str = "bn", beam: int | None = None, vad: str | None = None) -> dict:
        beam = beam if beam is not None else speech_setting(f"beam_{language}", 1 if language == "bn" else 5)
        with tempfile.TemporaryDirectory(prefix="blu-whisper-") as work:
            out = Path(work) / "out"
            command = [binary("whisper-cli"), "-m", str(self.model.path()), "-f", str(audio), "-l", language,
                       "-t", str(threads()), "-bs", str(beam), "-bo", str(beam), "-oj", "-of", str(out), "-np",
                       *gpu.whisper_args(self.card)]
            if vad:
                command += ["--vad", "-vm", vad]
            started = time.monotonic()
            done = subprocess.run(command, capture_output=True, timeout=3600)
            if done.returncode != 0:
                raise RunnerError(f"whisper-cli: {done.stderr.decode(errors='replace').strip()[-300:]}")
            # Whisper's pieces of text can end in the middle of a letter (Bengali letters are 3 bytes); the bytes
            # are read as they are, and a letter cut in two is put back together across the two segments.
            raw = out.with_suffix(".json").read_bytes().decode("utf-8", errors="surrogateescape")
            data = json.loads(raw)
        segments = []
        carry = ""
        for s in data.get("transcription", []):
            text = carry + s["text"]
            whole = len(text)
            while whole and "\udc80" <= text[whole - 1] <= "\udcff":
                whole -= 1
            text, carry = text[:whole], text[whole:]
            text = text.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace").strip()
            segments.append({"start": s["offsets"]["from"] / 1000, "end": s["offsets"]["to"] / 1000, "text": text})
        return {"segments": segments, "text": " ".join(s["text"] for s in segments).strip(),
                "seconds": round(time.monotonic() - started, 2), "beam": beam}


class DetectorRunner:
    """ProtectAI's deberta-v3 prompt-injection-v2: P(injection) for each text (512 tokens at most; English only)."""

    def __init__(self, model: Model):
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer
        self._np = numpy
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = onnxruntime.InferenceSession(str(model.path()), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(model.path("tokenizer")))
        self.tokenizer.enable_truncation(512)
        self.inputs = {i.name for i in self.session.get_inputs()}

    def score(self, texts: list[str]) -> list[float]:
        np = self._np
        scores = []
        for text in texts:
            encoded = self.tokenizer.encode(text)
            feed = {"input_ids": np.array([encoded.ids], dtype=np.int64),
                    "attention_mask": np.array([encoded.attention_mask], dtype=np.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            logits = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0][0]
            exp = np.exp(logits - logits.max())
            scores.append(float(exp[1] / exp.sum()))
        return scores


class VadRunner:
    """Cuts speech out of a stream: feed 16 kHz samples (floats), take pieces (start s, end s, samples)."""

    WINDOW = 512

    def __init__(self, model: Model, max_piece: float = 20.0):
        import sherpa_onnx
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model.path())
        config.silero_vad.min_silence_duration = 0.6
        config.silero_vad.min_speech_duration = 0.3
        config.silero_vad.threshold = 0.5
        config.silero_vad.max_speech_duration = max_piece
        config.sample_rate = SAMPLE_RATE
        config.num_threads = 1
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=120)
        self._pending: list[float] = []

    def feed(self, samples) -> list[tuple[float, float, list]]:
        self._pending.extend(samples)
        while len(self._pending) >= self.WINDOW:
            self.vad.accept_waveform(self._pending[:self.WINDOW])
            del self._pending[:self.WINDOW]
        return self._take()

    def flush(self) -> list[tuple[float, float, list]]:
        if self._pending:
            self.vad.accept_waveform(self._pending)
            self._pending = []
        self.vad.flush()
        return self._take()

    def speaking(self) -> bool:
        return self.vad.is_speech_detected()

    def _take(self):
        pieces = []
        while not self.vad.empty():
            segment = self.vad.front
            samples = list(segment.samples)
            start = segment.start / SAMPLE_RATE
            pieces.append((start, start + len(samples) / SAMPLE_RATE, samples))
            self.vad.pop()
        return pieces


class LiveRunner:
    """The live English listener: text as it is spoken, and each finished utterance."""

    def __init__(self, model: Model):
        import sherpa_onnx
        self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(model.path("tokens")), encoder=str(model.path("encoder")),
            decoder=str(model.path("decoder")), joiner=str(model.path("joiner")),
            num_threads=1, sample_rate=SAMPLE_RATE, feature_dim=80, decoding_method="greedy_search",
            enable_endpoint_detection=True, rule1_min_trailing_silence=2.0, rule2_min_trailing_silence=0.9,
            rule3_min_utterance_length=25)
        self.stream = self.recognizer.create_stream()
        self.heard = 0.0                 # seconds of audio taken
        self._began = 0.0

    def feed(self, samples) -> list[dict]:
        """Events: {"text", "final", "start", "end"}; a final one for each finished utterance."""
        self.stream.accept_waveform(SAMPLE_RATE, samples)
        self.heard += len(samples) / SAMPLE_RATE
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        events = []
        text = self.recognizer.get_result(self.stream).strip()
        if self.recognizer.is_endpoint(self.stream):
            if text:
                events.append({"text": text, "final": True, "start": round(self._began, 2), "end": round(self.heard, 2)})
            self.recognizer.reset(self.stream)
            self._began = self.heard
        elif text:
            events.append({"text": text, "final": False, "start": round(self._began, 2), "end": round(self.heard, 2)})
        return events


class VoiceRunner:
    """Blu's English voice: text to a WAV file. Piper's voice on ONNX Runtime (sherpa-onnx); the words are turned
    into phonemes by espeak-ng, run as a program of its own (BLU_ESPEAK, default /usr/bin/espeak-ng)."""

    CLAUSE = re.compile(r"([^,;:.!?]+)([,;:.!?]*)")

    def __init__(self, model: Model):
        import sherpa_onnx
        self._sherpa = sherpa_onnx
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(model=str(model.path()), lexicon="",
                                                           tokens=str(model.path("tokens")), data_dir=""),
                num_threads=2),
            max_num_sentences=1)
        self.tts = sherpa_onnx.OfflineTts(config)
        self._lock = threading.Lock()

    @staticmethod
    def phonemes(text: str) -> list[str]:
        """Sentences of phonemes, the punctuation kept (Piper reads it as pauses)."""
        espeak = os.environ.get("BLU_ESPEAK", "/usr/bin/espeak-ng")
        sentences, current = [], ""
        for words, marks in VoiceRunner.CLAUSE.findall(text.replace("\n", " ")):
            if not words.strip():
                continue
            done = subprocess.run([espeak, "-q", "--ipa", "-v", "en-us", words.strip()], capture_output=True,
                                  text=True, timeout=30)
            if done.returncode != 0:
                raise RunnerError(f"espeak-ng: {done.stderr.strip()[-200:]}")
            ipa = " ".join(done.stdout.split())
            current += ipa + (marks[:1] or "") + " "
            if marks[:1] in (".", "!", "?"):
                sentences.append(current.strip())
                current = ""
        if current.strip():
            sentences.append(current.strip())
        return sentences

    def speak(self, text: str, out: str, speed: float = 1.0) -> dict:
        sentences = self.phonemes(text)
        if not sentences:
            raise RunnerError("nothing to say")
        config = self._sherpa.GenerationConfig()
        config.phoneme_codepoints = [[ord(c) for c in sentence] for sentence in sentences]
        config.speed = speed
        with self._lock:
            audio = self.tts.generate(text, config)
        if not audio.sample_rate or not len(audio.samples):
            raise RunnerError("the voice made no sound")
        write_wav(out, audio.samples, audio.sample_rate)
        return {"path": str(out), "seconds": round(len(audio.samples) / audio.sample_rate, 2)}


def write_wav(path, samples, rate: int) -> None:
    """Float samples (-1..1) as a 16-bit mono WAV."""
    import array
    pcm = array.array("h", (max(-32768, min(32767, int(s * 32767))) for s in samples))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())
    os.chmod(path, 0o644)                      # Blu's voice is played by the shell, under its own account


def read_wav(path) -> tuple[list[float], int]:
    import array
    with wave.open(str(path), "rb") as source:
        if source.getsampwidth() != 2 or source.getnchannels() != 1:
            raise RunnerError("a 16-bit mono WAV is needed")
        rate = source.getframerate()
        pcm = array.array("h", source.readframes(source.getnframes()))
    return [s / 32768 for s in pcm], rate
