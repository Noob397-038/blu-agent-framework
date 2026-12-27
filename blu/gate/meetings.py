"""A meeting, as gate 2 takes it in (plan v1 v1.1 item 5; DECISIONS 30 Oct, "meetings").

While the meeting runs:
    - the recorder streams its audio here; Blu Engine's voice detector cuts out the speech (silences skipped) and its
      live English listener follows what is said;
    - the recording itself is cut into chunks of up to 30 s at the ends of speech (Whisper reads 30 s a pass, so a
      chunk costs one pass; long silences between chunks are skipped, but Whisper always hears the real audio,
      never pieces glued together) and transcribed chunk by chunk, in the meeting's language, one beam for Bangla;
    - each batch's text is checked at once (rules, then the detector or, for Bangla, always the 2B review), so little
      is left when the meeting ends;
    - when the live listener hears "Blu", the words go to Blu as a fixed form (meeting-question).
When it ends, the rest is transcribed and checked, and the transcript goes to Blu as one fixed form
(meeting-transcript). Blu never sees audio, nor anything unchecked.

Files: quarantine/meet/<id>/ (chunks/, transcript.jsonl, live.jsonl), rejected/meet/<id>/,
in/meet/<id>/ (questions/, transcript.json, progress.json).
"""

import array
import json
import queue
import re
import threading
import time
import wave
from pathlib import Path

from blu import audit, forms, paths
from blu.engine import client
from blu.gate import orders, review, rules

BATCH_S = 25.0          # a chunk is cut once it holds this much of the meeting (Whisper reads 30 s a pass)
CLOUD_BATCH_S = 10.0    # with a cloud model listening live (Siam, 7 Nov): shorter chunks, so Blu hears sooner
CLOUD_WAIT_S = 14.0
MAX_CHUNK_S = 30.0      # and before it would grow past one pass, at the end of the speech before
WAIT_S = 45.0           # a chunk with speech in it never waits longer than this to be cut
PAD_S = 0.3             # kept before and after the speech, so no word is clipped
KEEP_S = 120.0          # recording kept while nobody speaks: the voice detector may lag on a busy machine
RATE = 16000

# "Blu", as the live listener writes it ("BLUE", "BLEW", ...), also run into the next word ("BLUESCEND"); never
# Bluetooth, a blueprint, the blues and other words that only begin the same way.
NAME_STARTS = ("BLU", "BLEW", "BLOO")
NOT_NAME = ("BLUETOOTH", "BLUEPRINT", "BLUEBERR", "BLUEBIRD", "BLUISH", "BLUNT", "BLUR", "BLUSH", "BLUFF", "BLUNDER")


def name_at(words: list[str]) -> int | None:
    """Where Blu is named among these words, or None."""
    for i, word in enumerate(words):
        word = word.upper().strip(".,?!'\"")
        if word.startswith(NAME_STARTS) and word != "BLUES" and not word.startswith(NOT_NAME):
            return i
    return None
ASKING = re.compile(r"\b(WHAT|WHEN|WHERE|WHO|WHY|HOW|WHICH|CAN|COULD|WOULD|WILL|DO|DOES|DID|IS|ARE|WAS|SHOULD|"
                    r"TELL|EXPLAIN|REMIND|SUMMARI[SZ]E|GIVE|SHOW|LIST|ANY)\b", re.IGNORECASE)
FLOOR = re.compile(r"\b(GO AHEAD|YOUR TURN|OVER TO YOU|YES BLUE?|PLEASE SPEAK|YOU MAY SPEAK|GO ON)\b", re.IGNORECASE)


def write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm)


class Intake:
    def __init__(self, meeting: str, language: str = "bn", kind: str = "offline", check=None, transcribe=None,
                 batch_s: float = BATCH_S, wait_s: float = WAIT_S):
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,40}", meeting):
            raise ValueError("bad meeting id")
        self.meeting, self.language, self.kind = meeting, language, kind
        self.quarantine = paths.room("quarantine") / "meet" / meeting
        self.inbox = paths.room("in") / "meet" / meeting
        self.rejected = paths.room("rejected") / "meet" / meeting
        for folder in (self.quarantine / "chunks", self.inbox / "questions"):
            folder.mkdir(parents=True, exist_ok=True)
        self._check = check or review.check_chunk
        self.cloud = False
        if transcribe is None:
            # Live listening is the model the admin chose for it (Settings › Blu's brain): an audio cloud model hears
            # each chunk within seconds; Whisper on the box is the fallback (the engine falls back by itself).
            transcribe = client.transcribe_live
            try:
                self.cloud = str(client.ask("status", timeout=5).get("tasks", {}).get("transcribe-live", "")).startswith("cloud:")
            except Exception:
                self.cloud = False
            if self.cloud:
                batch_s, wait_s = min(batch_s, CLOUD_BATCH_S), min(wait_s, CLOUD_WAIT_S)
        self._transcribe = transcribe
        self.batch_s, self.wait_s = batch_s, wait_s
        self._pieces: queue.Queue = queue.Queue()
        self.counts = {"pieces": 0, "transcribed": 0, "speech_s": 0.0, "rejected": 0, "reviewed": 0,
                       "whisper_s": 0.0}
        self.checked: list[dict] = []
        self.live: list[dict] = []
        self.raw = bytearray()               # the recording not yet cut, from raw_start (s) on
        self.raw_start = 0.0
        self.heard_s = 0.0                   # how much of the meeting has arrived
        self.chunk_start: float | None = None
        self.chunk_end = 0.0                 # where the speech in the open chunk ends so far
        self.chunk_since = 0.0
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._work, daemon=True, name=f"transcribe {meeting}")
        self._worker.start()
        self._progress("listening")

    # --- from the engine's live stream -------------------------------------------------------------------------

    def audio(self, pcm: bytes) -> None:
        """The recording as it arrives (16 kHz s16le mono): kept until it is cut into chunks; silence nobody is
        waiting on is dropped."""
        with self._lock:
            self.raw += pcm
            self.heard_s += len(pcm) / 2 / RATE
            keep_from = self.chunk_start if self.chunk_start is not None else self.heard_s - KEEP_S
            if keep_from - self.raw_start > 1.0:
                drop = int((keep_from - self.raw_start) * RATE) * 2
                del self.raw[:drop]
                self.raw_start += drop / 2 / RATE

    def piece(self, start: float, end: float, pcm: bytes = b"") -> None:
        """Speech the voice detector found, from start to end (s from the meeting's start)."""
        with self._lock:
            self.counts["pieces"] += 1
            self.counts["speech_s"] += end - start
            if self.chunk_start is None:
                self.chunk_start, self.chunk_since = max(self.raw_start, start - PAD_S), time.monotonic()
            elif end - self.chunk_start > MAX_CHUNK_S and self.chunk_end > self.chunk_start:
                self._cut(self.chunk_end + PAD_S)
                self.chunk_start, self.chunk_since = max(self.raw_start, start - PAD_S), time.monotonic()
            self.chunk_end = end
            if end - self.chunk_start >= self.batch_s:
                self._cut(end + PAD_S)

    def _cut(self, until: float) -> None:
        """The open chunk, from chunk_start to until, to Whisper (called with the lock held)."""
        begin = int((self.chunk_start - self.raw_start) * RATE) * 2
        stop = int((min(until, self.heard_s) - self.raw_start) * RATE) * 2
        if stop > begin:
            self._pieces.put((self.chunk_start, bytes(self.raw[max(0, begin):stop])))
        self.chunk_start = None

    def heard(self, event: dict) -> dict | None:
        """A finished utterance from the live listener: a question form for Blu if it names Blu."""
        if not event.get("final"):
            return None
        text, notes = rules.clean(str(event.get("text", "")), limit=500)
        # Everything the live listener heard is kept with the meeting's audio pieces (the quarantine), never for Blu.
        with open(self.quarantine / "live.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps({"start": event.get("start"), "end": event.get("end"), "text": text},
                                 ensure_ascii=False) + "\n")
        self._heard(text, float(event.get("start", 0.0)), float(event.get("end", 0.0)))
        words = text.split()
        at = name_at(words)
        if at is None:
            return None
        found = orders.hits(text)
        if found:
            notes.append("order-like words: " + "; ".join(found))
        try:
            score = client.detect([text])[0]
            if score > review.THRESHOLD:
                notes.append(f"detector {score:.2f}: orders to an AI")
        except Exception:                      # the detector missing never stops Blu hearing its name
            notes.append("detector not reached")
        after = " ".join(words[at + 1:])
        direct = bool(ASKING.search(after)) or bool(ASKING.search(words[0]))
        form = forms.make("meeting-question", meeting=self.meeting, time=float(event.get("start", 0.0)),
                          text=text.lower(), direct=direct, floor=bool(FLOOR.search(text)), notes=notes)
        forms.write(self.inbox / "questions" / f"{time.time_ns()}.json", form)
        return form

    def _heard(self, text: str, start: float, end: float) -> None:
        """What the live listener heard, for Blu to answer from while Whisper's accurate transcript catches up: rough,
        English only, and checked like everything else (an order-like line is left out)."""
        if not text.strip() or orders.hits(text):
            return
        with self._lock:
            self.live.append({"start": round(start, 2), "end": round(end, 2), "text": text.lower(), "reviewed": False})
            pieces = list(self.live[-400:])
        forms.write(self.inbox / "heard.json", forms.make(
            "meeting-transcript", meeting=self.meeting, language="en", pieces=pieces,
            notes=["rough: the live English listener, while the meeting runs"], source="live English listener"))

    # --- the end -------------------------------------------------------------------------------------------------

    def end(self) -> dict:
        """Transcribe and check what is left, then hand Blu the whole transcript."""
        with self._lock:
            if self.chunk_start is not None:
                self._cut(self.chunk_end + PAD_S)
        self._pieces.put(None)
        self._worker.join()
        pieces = sorted(self.checked, key=lambda p: p["start"])
        notes = [f"{self.counts['pieces']} speech pieces, {self.counts['speech_s']:.0f} s of speech, "
                 f"{self.counts['transcribed']} chunks for Whisper",
                 f"{self.counts['reviewed']} checks by the 2B review", f"{self.counts['rejected']} parts removed"]
        form = forms.make("meeting-transcript", meeting=self.meeting, language=self.language,
                          pieces=[{k: p[k] for k in ("start", "end", "text", "reviewed")} for p in pieces],
                          notes=notes, source=f"{self.kind} meeting, recorded on this box")
        forms.write(self.inbox / "transcript.json", form)
        self._progress("transcribed")
        audit.log("blu-gate", "meeting transcript checked", meeting=self.meeting, **self.counts)
        return form

    # --- the worker: chunks -> Whisper -> checks -------------------------------------------------------------------

    def _work(self) -> None:
        number = 0
        while True:
            try:
                item = self._pieces.get(timeout=1.0)
            except queue.Empty:
                with self._lock:                 # speech that has waited long enough goes now
                    if self.chunk_start is not None and time.monotonic() - self.chunk_since > self.wait_s:
                        self._cut(self.chunk_end + PAD_S)
                continue
            if item is None:
                return
            number += 1
            self._chunk(number, *item)

    def _chunk(self, number: int, start: float, pcm: bytes) -> None:
        audio = self.quarantine / "chunks" / f"{number:05d}.wav"
        write_wav(audio, pcm)
        self._progress("transcribing")
        try:
            if self._transcribe is client.transcribe_live:
                result = self._transcribe(audio, self.language, len(pcm) / 2 / RATE)
            else:
                result = self._transcribe(audio, self.language)
        except Exception as error:
            audit.log("blu-gate", "transcription failed", meeting=self.meeting, chunk=number, error=str(error))
            return
        with self._lock:
            self.counts["whisper_s"] += float(result.get("seconds", 0.0))
            self.model = str(result.get("model", "")) + (" (fell back)" if result.get("fallback") else "")
        for segment in result.get("segments", []):
            text, notes = rules.clean(segment["text"])
            if not text.strip():
                continue
            entry = {"start": round(start + segment["start"], 2), "end": round(start + segment["end"], 2),
                     "text": text, "notes": notes}
            with open(self.quarantine / "transcript.jsonl", "a", encoding="utf-8") as out:
                out.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._check_entry(entry)
        with self._lock:
            self.counts["transcribed"] = number
            so_far = sorted(self.checked, key=lambda p: p["start"])
        # What is checked so far, for Blu to answer from while the meeting runs.
        forms.write(self.inbox / "so-far.json", forms.make(
            "meeting-transcript", meeting=self.meeting, language=self.language,
            pieces=[{k: p[k] for k in ("start", "end", "text", "reviewed")} for p in so_far],
            notes=["so far: the meeting is still running"], source=f"{self.kind} meeting, recorded on this box"))
        self._progress("listening")

    def _check_entry(self, entry: dict) -> None:
        verdict = self._check(entry["text"])
        reviewed = verdict["reviewed"]
        with self._lock:
            self.counts["reviewed"] += int(reviewed)
        if not verdict["ok"]:
            with self._lock:
                self.counts["rejected"] += 1
            self.rejected.mkdir(parents=True, exist_ok=True)
            (self.rejected / f"{entry['start']:09.2f}.json").write_text(
                json.dumps({**entry, "why": verdict["notes"]}, ensure_ascii=False, indent=1), encoding="utf-8")
            entry = {**entry, "text": "[removed by gate 2]"}
        self.checked.append({**entry, "reviewed": reviewed})

    def _progress(self, status: str) -> None:
        with self._lock:
            data = {"meeting": self.meeting, "status": status, "language": self.language, "kind": self.kind,
                    "listening": getattr(self, "model", ""),
                    **{k: (round(v, 1) if isinstance(v, float) else v) for k, v in self.counts.items()}}
        (self.inbox / "progress.json").write_text(json.dumps(data), encoding="utf-8")


def pcm_bytes(samples: list[float]) -> bytes:
    return array.array("h", (max(-32768, min(32767, int(s * 32767))) for s in samples)).tobytes()
