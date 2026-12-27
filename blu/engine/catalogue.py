"""What models Blu Engine knows, where each lives on the models volume, and which task each serves.

The models volume (BLU_MODELS) holds one folder per model package, named as the store names them
(common/VERSIONING.md section 9): <name and quantisation>-<OceanBlu package number>.
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from blu import paths

BIG_MB = 3000            # a model that needs this much memory or more is "big": only one is loaded at a time


@dataclass(frozen=True)
class Model:
    id: str
    kind: str                     # llm, whisper, detector, vad, live, voice
    folder: str                   # on the models volume
    files: dict = field(default_factory=dict)     # role -> file name inside the folder
    memory_mb: int = 0            # measured on the Dell where known (plan v1 section 4.3)
    licence: str = ""

    @property
    def cloud(self) -> bool:
        return self.id.startswith("cloud:")

    @property
    def big(self) -> bool:
        return self.memory_mb >= BIG_MB

    def path(self, role: str = "model") -> Path:
        return paths.models() / self.folder / self.files[role]

    def present(self) -> bool:
        return all((paths.models() / self.folder / name).exists() for name in self.files.values())


MODELS = {m.id: m for m in (
    Model("qwen3.5-4b", "llm", "Qwen3.5-4B-Q4_K_M-1", {"model": "Qwen3.5-4B-Q4_K_M.gguf"}, 4700, "Apache-2.0"),
    Model("qwen3.5-2b", "llm", "Qwen3.5-2B-Q4_K_M-1", {"model": "Qwen3.5-2B-Q4_K_M.gguf"}, 2200, "Apache-2.0"),
    Model("whisper-turbo", "whisper", "whisper-large-v3-turbo-q5_0-1",
          {"model": "ggml-large-v3-turbo-q5_0.bin"}, 950, "MIT"),
    # Bangla: a Bangla-tuned Whisper medium (Siam, 4 Nov 2026: 0.17 character error rate against turbo's 0.66-0.73 on
    # the 85.6 s Spoken Bangla Wikinews clip, at the same speed; ~/blu-plan/evidence/item10-speed). English stays on turbo.
    Model("whisper-bn", "whisper", "bengali-whisper-medium-q6_k-1", {"model": "ggml-model-q6_k.bin"}, 1100,
          "Apache-2.0 (SayedShaun/bengali-whisper-medium, from OpenAI Whisper medium: MIT)"),
    Model("injection-detector", "detector", "deberta-v3-base-prompt-injection-v2-1",
          {"model": "model.onnx", "tokenizer": "tokenizer.json"}, 900, "Apache-2.0"),
    Model("silero-vad", "vad", "silero-vad-v5-1", {"model": "silero_vad_v5.onnx"}, 30, "MIT"),
    Model("live-en", "live", "zipformer-streaming-en-20M-1",
          {"encoder": "encoder-epoch-99-avg-1.int8.onnx", "decoder": "decoder-epoch-99-avg-1.onnx",
           "joiner": "joiner-epoch-99-avg-1.int8.onnx", "tokens": "tokens.txt"}, 150, "Apache-2.0"),
    Model("voice-en", "voice", "piper-en_US-ljspeech-medium-1",
          {"model": "en_US-ljspeech-medium.onnx", "tokens": "tokens.txt", "data": "espeak-ng-data"}, 150,
          "MIT (Piper); LJ Speech: public domain"),
)}

# The task-to-model table (plan v1 section 4.2). The admin changes it in BLU_ROOT/engine/tasks.json.
DEFAULT_TASKS = {
    "plan": "qwen3.5-4b",
    "write": "qwen3.5-4b",
    "talk": "qwen3.5-4b",                  # talking to Blu, when it is real work (writing, planning, summing up)
    "chat": "qwen3.5-2b",                  # a short reply in conversation: the small model, for speed
    "summarise-meeting": "qwen3.5-4b",
    "review": "qwen3.5-2b",
    "route": "qwen3.5-2b",
    "answer-in-meeting": "qwen3.5-2b",      # live, during a meeting: the small model, for speed
    "sensitive": "qwen3.5-2b",
    "mail": "qwen3.5-4b",                   # writing a mail Blu sends (to the admin's order, on a schedule, from a meeting)
    "act": "qwen3.5-4b",                    # finding what the admin asks Blu to do (send, join, remind, add a task)
    "plan-live": "qwen3.5-4b",              # live, during a meeting: what has to be done, by whom, which mails to send
    "work": "qwen3.5-4b",                   # Blu's worker (blu/worker/): real work with tools; best on a cloud model
    "transcribe": "whisper-turbo",          # English (and any language but Bangla)
    "transcribe-live": "whisper-bn",        # live meeting speech (Bangla and English): local, or an audio cloud model
    "transcribe-bn": "whisper-bn",          # Bangla: the Bangla-tuned model, where it is on the machine
    "detect": "injection-detector",
    "vad": "silero-vad",
    "listen": "live-en",
    "speak": "voice-en",
}

CHAT_TASKS = {task for task, model in DEFAULT_TASKS.items() if MODELS[model].kind == "llm"}
# What the admin may give another model in Settings › Blu's brain (Siam, 7 Nov: per task, local or OpenRouter). Gate 2's
# own checks (review, route, sensitive, detect) always stay on the box: outside content is judged before anything leaves.
SETTABLE = ("chat", "talk", "work", "write", "mail", "act", "plan", "summarise-meeting", "plan-live",
            "answer-in-meeting", "transcribe-live")
CLOUD = "cloud:"                     # a cloud model: "cloud:<OpenRouter model id>", e.g. cloud:google/gemini-2.5-flash
_CLOUD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{1,118}$")


def cloud_model(value: str, kind: str) -> Model | None:
    """A cloud model as the engine names it, for a task of this kind (llm, or whisper for live speech); None if the
    name is not one."""
    if not isinstance(value, str) or not value.startswith(CLOUD) or kind not in ("llm", "whisper"):
        return None
    name = value[len(CLOUD):]
    return Model(value, kind, "", {}, 0, "OpenRouter") if _CLOUD_ID.fullmatch(name) else None


def valid(task: str, value: str) -> bool:
    if task not in SETTABLE or task not in DEFAULT_TASKS:
        return False
    kind = MODELS[DEFAULT_TASKS[task]].kind
    if cloud_model(value, kind) is not None:
        return True
    return value in MODELS and MODELS[value].kind == kind


def _override() -> dict:
    path = paths.root() / "engine" / "tasks.json"
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def tasks() -> dict:
    table = dict(DEFAULT_TASKS)
    for task, model in _override().items():
        if task in table and (valid(task, model) or (model in MODELS and MODELS[model].kind == MODELS[table[task]].kind)):
            table[task] = model
    return table


def set_tasks(changes: dict) -> dict:
    """The admin's choices (Settings › Blu's brain): {task: model} for the settable tasks; a task given "" goes back to
    its default. Returns the whole table as it now is; anything not valid is left as it was."""
    current = _override()
    for task, model in (changes or {}).items():
        if model == "" and task in SETTABLE:
            current.pop(task, None)
        elif valid(task, model):
            current[task] = model
    path = paths.root() / "engine" / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(current, indent=1, sort_keys=True))
    os.replace(temporary, path)
    return tasks()


def model_for(task: str) -> Model:
    table = tasks()
    if task not in table:
        raise KeyError(f"no such task: {task}")
    value = table[task]
    if value.startswith(CLOUD):
        model = cloud_model(value, MODELS[DEFAULT_TASKS[task]].kind)
        if model is not None:
            return model
        value = DEFAULT_TASKS[task]
    return MODELS[value]


def local_for(task: str) -> Model:
    """The task's own model on the box: where a task set to the cloud goes when the cloud cannot answer."""
    return MODELS[DEFAULT_TASKS[task]]


# The GPU build keeps each program in a folder of its own, with its ggml backends beside it (llama.cpp and whisper.cpp
# each carry their own ggml) and NVIDIA's CUDA libraries in BLU_BIN/cuda; the older processor-only build had the two
# programs alone in BLU_BIN.
FOLDERS = {"llama-server": "llama", "whisper-cli": "whisper"}


def binary(name: str) -> str:
    """llama-server or whisper-cli: BLU_BIN (default /opt/blu/bin)/<folder>/<name> or BLU_BIN/<name>, or a full path
    in BLU_<NAME>."""
    override = os.environ.get("BLU_" + name.upper().replace("-", "_"))
    if override:
        return override
    base = Path(os.environ.get("BLU_BIN", "/opt/blu/bin"))
    inside = base / FOLDERS.get(name, name) / name
    return str(inside if inside.is_file() else base / name)


def threads() -> int:
    return int(os.environ.get("BLU_THREADS", str(min(os.cpu_count() or 4, 4))))
