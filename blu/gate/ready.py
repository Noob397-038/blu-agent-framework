"""Blu always ready: outside meetings, with the microphone on, gate 2 listens for Blu's name and nothing else.

Blu AOS's shell runs the recorder in its "ready" kind from the start (microphone on, no meeting): it streams the
microphone here and keeps nothing. Gate 2 runs it through Blu Engine's live English listener (Blu's name sounds the
same in Bangla and English) and keeps only the last RING_S seconds of sound, in memory. When an utterance names Blu,
the sound of that utterance (or, after the name alone, of the next one, within FOLLOW_S) is transcribed by Whisper in
the person's language, checked like everything else, and handed to Blu as a fixed form (talk, via voice) in
in/ready/; the audio is deleted as soon as Whisper has read it. Nothing else is written, kept or transcribed: what is
said without Blu's name is never read by anyone.

Files: quarantine/ready/<n>.wav (for a moment), in/ready/<n>.json (the question), rejected/ready/ (a question that
failed its checks).
"""

import re
import threading
import time
from pathlib import Path

from blu import audit, forms, paths
from blu.engine import client
from blu.gate import orders, review, rules
from blu.gate.meetings import RATE, name_at, write_wav

RING_S = 30.0           # the sound kept in memory, to cut a question out of
PAD_S = 0.4             # kept before and after the utterance, so no word is clipped
FOLLOW_S = 8.0          # after "Blu" alone, the next utterance this soon is the question
ALONE = 2               # at most this many words after the name: the name alone ("Blu?", "hey Blu, listen")
KEEP_FORMS_S = 3600.0   # a question Blu has answered is not kept longer than this


class ReadyIntake:
    """The same face as meetings.Intake (audio, piece, heard, end), for gate 2's live stream."""

    kind = "ready"

    def __init__(self, language: str = "bn", transcribe=None, detect=None):
        self.language = language if language in ("bn", "en") else "bn"
        self.meeting = "ready"
        self.quarantine = paths.room("quarantine") / "ready"
        self.inbox = paths.room("in") / "ready"
        self.rejected = paths.room("rejected") / "ready"
        for folder in (self.quarantine, self.inbox):
            folder.mkdir(parents=True, exist_ok=True)
        self._transcribe = transcribe or client.transcribe
        self._detect = detect or client.detect
        self.ring = bytearray()
        self.ring_start = 0.0               # seconds since the stream began, of ring[0]
        self.heard_s = 0.0
        self.waiting_until: float | None = None     # after the name alone: stream time the question may start by
        self.named_at = 0.0
        self.questions = 0
        self._lock = threading.Lock()

    # --- the stream --------------------------------------------------------------------------------------------

    def audio(self, pcm: bytes) -> None:
        with self._lock:
            self.ring += pcm
            self.heard_s += len(pcm) / 2 / RATE
            extra = len(self.ring) - int(RING_S * RATE) * 2
            if extra > 0:
                extra -= extra % 2
                del self.ring[:extra]
                self.ring_start += extra / 2 / RATE

    def piece(self, start: float, end: float, pcm: bytes = b"") -> None:
        """Speech pieces are not kept: only what names Blu is ever cut out, from the ring."""

    def heard(self, event: dict) -> dict | None:
        """A finished utterance of the live listener. The text itself is never kept."""
        if not event.get("final"):
            return None
        text = str(event.get("text", ""))
        start, end = float(event.get("start", 0.0)), float(event.get("end", 0.0))
        words = text.split()
        at = name_at(words)
        if at is not None:
            after = words[at + 1:]
            if len(after) <= ALONE and not any(w.upper().strip("?.,!") in ("WHAT", "WHEN", "HOW", "WHO", "WHY")
                                               for w in after):
                with self._lock:                     # the name alone: the question comes next
                    self.waiting_until, self.named_at = end + FOLLOW_S, start
                return None
            return self._question(start, end)
        with self._lock:
            waiting = self.waiting_until is not None and start <= self.waiting_until
            begin = self.named_at
            self.waiting_until = None
        return self._question(begin, end) if waiting else None

    def end(self) -> dict:
        return {"questions": self.questions}

    def _forget_old(self) -> None:
        """What was said to Blu is not kept: questions older than KEEP_FORMS_S go (Blu has answered them)."""
        now = time.time()
        for old in self.inbox.glob("*.json"):
            try:
                if now - old.stat().st_mtime > KEEP_FORMS_S:
                    old.unlink()
            except OSError:
                pass

    # --- one question --------------------------------------------------------------------------------------------

    def _cut(self, start: float, end: float) -> bytes:
        with self._lock:
            begin = max(0, int((start - PAD_S - self.ring_start) * RATE) * 2)
            stop = max(begin, int((min(end + PAD_S, self.heard_s) - self.ring_start) * RATE) * 2)
            return bytes(self.ring[begin:stop])

    def _question(self, start: float, end: float) -> dict | None:
        pcm = self._cut(start, end)
        if len(pcm) < RATE // 2:                     # under a quarter of a second: nothing to read
            return None
        wav = self.quarantine / f"{time.time_ns()}.wav"
        write_wav(wav, pcm)
        try:
            heard = self._transcribe(wav, self.language)
        except Exception as error:
            audit.log("blu-gate", "ready: Whisper did not read the question", error=str(error)[:200])
            return None
        finally:
            wav.unlink(missing_ok=True)              # the sound is gone the moment it is read
        text, notes = rules.clean(str(heard.get("text", "")), limit=500)
        text = " ".join(text.split())
        if not text:
            return None
        found = orders.hits(text)
        if found:
            notes.append("order-like words: " + "; ".join(found))
        if not re.search(r"[ঀ-৿]", text):  # the detector reads English only
            try:
                score = self._detect([text])[0]
                if score > review.THRESHOLD:
                    notes.append(f"detector {score:.2f}: orders to an AI")
            except Exception:
                notes.append("detector not reached")
        form = forms.make("talk", text=text, via="voice", notes=notes[:10])
        forms.write(self.inbox / f"{time.time_ns()}.json", form)
        self._forget_old()
        self.questions += 1
        audit.log("blu-gate", "ready: a question for Blu", words=len(text.split()))
        return form
