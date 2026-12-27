"""blu-gate: gate 2's service, and gate 1's watch (the breakers, watch-only in this build).

    python3 -m blu.gate.service                     serve live.sock (the recorder streams meetings here)
    python3 -m blu.gate.service --meeting ID --language bn --file audio.wav
                                                    take in a recording after the fact (a meeting the gate missed)

live.sock: the recorder sends {"meeting", "language", "kind"}, then {"audio": base64 of 16 kHz s16le mono} lines,
then {"end": true}. Nothing comes back but {"ok": true} at the start.
"""

import argparse
import base64
import threading
import time
import wave

from blu import audit, paths, wire
from blu.engine import client
from blu.gate.meetings import Intake
from blu.gate.ready import ReadyIntake

CHUNK = 3200            # 0.1 s of 16 kHz s16le audio


def take_in(meeting: str, language: str, kind: str, audio_lines, intake: Intake | None = None) -> Intake:
    """Run a meeting's audio (an iterable of raw PCM chunks) through the engine's live stream into an intake;
    returns once the stream is done (the intake's end() is left to the caller)."""
    intake = intake or Intake(meeting, language, kind)
    listening = client.Listening(ready=kind == "ready")

    def pump():
        for event in listening.events():
            if event.get("event") == "piece":
                intake.piece(event["start"], event["end"], base64.b64decode(event["audio"]))
            elif event.get("event") == "text":
                try:
                    intake.heard(event)
                except Exception as error:
                    audit.log("blu-gate", "live text not taken", meeting=meeting, error=str(error))

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        for pcm in audio_lines:
            intake.audio(pcm)                    # kept, to be cut into chunks for Whisper
            listening.send(pcm)
        listening.end()
        reader.join()
    finally:
        listening.close()
    return intake


def live_connection(conn: wire.Connection, caller: str) -> None:
    start = conn.receive() or {}
    meeting, language, kind = str(start.get("meeting", "")), str(start.get("language", "bn")), str(start.get("kind", "offline"))
    try:
        if kind == "ready":                  # Blu always ready: only what names Blu (blu/gate/ready.py)
            intake = ReadyIntake(language)
        else:
            intake = Intake(meeting, language if language in ("bn", "en") else "bn", kind)
    except ValueError as error:
        conn.send({"ok": False, "error": str(error)})
        return
    conn.send({"ok": True})
    audit.log("blu-gate", "meeting audio coming in", meeting=meeting, recorder=caller)

    def audio():
        for message in conn.messages():
            if message.get("end"):
                return
            yield base64.b64decode(message.get("audio", ""))

    take_in(meeting, intake.language, kind, audio(), intake)
    threading.Thread(target=intake.end, daemon=True, name=f"end {meeting}").start()


def from_file(meeting: str, language: str, path: str, kind: str = "offline") -> dict:
    def chunks():
        with wave.open(path, "rb") as source:
            if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (16000, 1, 2):
                raise ValueError("a 16 kHz mono 16-bit WAV is needed")
            while True:
                data = source.readframes(CHUNK // 2)
                if not data:
                    return
                yield data
    intake = take_in(meeting, language, kind, chunks())
    return intake.end()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--meeting")
    parser.add_argument("--language", default="bn")
    parser.add_argument("--file")
    args = parser.parse_args()
    if args.file:
        started = time.monotonic()
        form = from_file(args.meeting, args.language, args.file)
        print(f"{len(form['pieces'])} transcript parts in {time.monotonic() - started:.0f} s")
        return
    from blu.breakers.watch import Watch
    Watch().start()
    server = wire.serve(paths.socket("live"), live_connection, mode=0o660)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
