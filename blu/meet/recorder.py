"""The meeting recorder: a reader, run by Blu AOS's shell in the person's session (PipeWire is theirs).

    python3 -m blu.meet.recorder --id ID --kind offline|online --language bn|en --out DIR --pieces DIR [--screen]
                                 [--source auto|DEVICE|file:PATH]
    python3 -m blu.meet.recorder --kind ready --language bn|en      Blu always ready (blu/gate/ready.py)

- Ready: outside meetings, the microphone is streamed to gate 2, which listens for Blu's name; nothing is written,
  not even when gate 2 is away (then the sound is dropped), and it runs until it is stopped.

- Audio: 16 kHz mono, lossless FLAC, OUT/audio.flac (about 55 MB an hour). Offline meetings record the
  microphone; online meetings record what the meeting plays (the default output's monitor).
- Online meetings also record the whole screen, because people share theirs: OUT/screen.webm, VP9, 1080p, one
  frame a second, about 500 kbit/s (about 225 MB an hour).
- The audio is also streamed, live, to gate 2 (live.sock), which skips the silences, transcribes piece by piece and
  listens for Blu's name. If gate 2 cannot be reached, the audio is also kept as PIECES/audio.wav for it to take
  in later.
- SIGTERM ends it cleanly: the files are finished, and gate 2 is told the meeting ended.

It writes only its own files and never posts anything anywhere (plan v1 section 1.4: readers only read).
"""

import argparse
import base64
import json
import os
import queue
import signal
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

RATE = 16000
SCREEN_BITRATE = 500_000


def parse(argv=None):
    parser = argparse.ArgumentParser(prog="blu.meet.recorder")
    parser.add_argument("--id", default="ready")
    parser.add_argument("--kind", choices=("offline", "online", "ready"), default="offline")
    parser.add_argument("--language", choices=("bn", "en"), default="bn")
    parser.add_argument("--out", default="")
    parser.add_argument("--pieces", default="")
    parser.add_argument("--screen", action="store_true")
    parser.add_argument("--source", default="auto")
    parser.add_argument("--live", default=os.environ.get("BLU_LIVE_SOCKET", "/run/blu/live.sock"))
    args = parser.parse_args(argv)
    if args.kind != "ready" and not (args.out and args.pieces and args.id != "ready"):
        parser.error("a meeting needs --id, --out and --pieces")
    return args


def audio_source(args) -> str:
    if args.source.startswith("file:"):
        # A recording played as a meeting (tests, and a meeting taken in again): at the speed it was spoken.
        return f'filesrc location="{args.source[5:]}" ! decodebin ! identity sync=true'
    if args.source != "auto":
        return f'pulsesrc device="{args.source}"'
    if args.kind == "online":
        return 'pulsesrc device="@DEFAULT_MONITOR@"'      # what the meeting plays
    return "pulsesrc"                                     # the microphone (the switch is on: the shell turned it on)


class GateStream:
    """The live audio to gate 2, on a thread of its own so GStreamer is never held up; a file if gate 2 is away."""

    def __init__(self, args):
        self.args = args
        self.queue: queue.Queue = queue.Queue(maxsize=600)
        self.conn = None
        self.fallback = None
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from blu import wire
            self.conn = wire.connect(args.live, timeout=10)
            self.conn.send({"meeting": args.id, "language": args.language, "kind": args.kind})
            reply = self.conn.receive() or {}
            if not reply.get("ok"):
                raise OSError(reply.get("error", "refused"))
        except (OSError, ImportError) as error:
            self.conn = None
            self._open_fallback(f"gate 2 not reached: {error}")
        self.thread = threading.Thread(target=self._send, daemon=True)
        self.thread.start()

    def _open_fallback(self, why: str) -> None:
        if self.fallback is not None or self.args.kind == "ready":
            return                                  # ready: nothing is ever written; without gate 2 it is dropped
        folder = Path(self.args.pieces)
        folder.mkdir(parents=True, exist_ok=True)
        self.fallback = wave.open(str(folder / "audio.wav"), "wb")
        self.fallback.setnchannels(1)
        self.fallback.setsampwidth(2)
        self.fallback.setframerate(RATE)
        (folder / "later.txt").write_text(why + "\n")

    def put(self, pcm: bytes) -> None:
        try:
            self.queue.put_nowait(pcm)
        except queue.Full:
            self._open_fallback("gate 2 too slow")

    def _send(self) -> None:
        while True:
            pcm = self.queue.get()
            if pcm is None:
                break
            if self.fallback is not None:
                self.fallback.writeframes(pcm)
            if self.conn is not None:
                try:
                    self.conn.send({"audio": base64.b64encode(pcm).decode()})
                except OSError:
                    self.conn = None
                    self._open_fallback("gate 2 went away")
                    if self.fallback is not None:
                        self.fallback.writeframes(pcm)

    def close(self) -> None:
        self.queue.put(None)
        self.thread.join(30)
        if self.conn is not None:
            try:
                self.conn.send({"end": True})
            except OSError:
                pass
            self.conn.close()
        if self.fallback is not None:
            self.fallback.close()


def main(argv=None) -> int:
    args = parse(argv)
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import GLib, Gst
    Gst.init(None)
    ready = args.kind == "ready"
    out = Path(args.out or ".")
    if not ready:
        out.mkdir(parents=True, exist_ok=True)
        meta = {"id": args.id, "kind": args.kind, "language": args.language, "screen": bool(args.screen),
                "started": datetime.now().astimezone().isoformat(timespec="seconds")}
        (out / "meeting.json").write_text(json.dumps(meta, indent=1))
    gate = GateStream(args)

    keep = "" if ready else f't. ! queue ! flacenc ! filesink location="{out / "audio.flac"}" '
    audio = Gst.parse_launch(
        f"{audio_source(args)} ! audioconvert ! audioresample ! "
        f"audio/x-raw,format=S16LE,rate={RATE},channels=1 ! tee name=t "
        f"{keep}t. ! queue ! appsink name=live emit-signals=true sync=false max-buffers=200")
    sink = audio.get_by_name("live")

    def on_sample(appsink):
        sample = appsink.emit("pull-sample")
        buffer = sample.get_buffer()
        ok, info = buffer.map(Gst.MapFlags.READ)
        if ok:
            gate.put(bytes(info.data))
            buffer.unmap(info)
        return Gst.FlowReturn.OK

    sink.connect("new-sample", on_sample)
    pipelines = [audio]
    if args.screen and not ready:
        screen = Gst.parse_launch(
            "ximagesrc use-damage=false show-pointer=true ! videorate ! video/x-raw,framerate=1/1 ! videoconvert ! "
            "videoscale add-borders=true ! video/x-raw,width=1920,height=1080 ! "
            f"vp9enc deadline=1 cpu-used=8 end-usage=cbr target-bitrate={SCREEN_BITRATE} keyframe-max-dist=60 "
            f'threads=2 ! webmmux ! filesink location="{out / "screen.webm"}"')
        pipelines.append(screen)

    loop = GLib.MainLoop()
    ended = {p: threading.Event() for p in pipelines}

    def on_message(bus, message, pipeline):
        if message.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
            if message.type == Gst.MessageType.ERROR:
                error, _ = message.parse_error()
                print(f"recorder: {error.message}", file=sys.stderr)
            ended[pipeline].set()
            if all(e.is_set() for e in ended.values()):
                loop.quit()

    for pipeline in pipelines:
        bus = pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", on_message, pipeline)
        pipeline.set_state(Gst.State.PLAYING)

    def stop(*_):
        for pipeline in pipelines:
            pipeline.send_event(Gst.Event.new_eos())
        GLib.timeout_add_seconds(15, loop.quit)          # never hang on the way out
        return GLib.SOURCE_REMOVE

    add_signal = getattr(GLib, "unix_signal_add")
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        add_signal = GLibUnix.signal_add
    except (ImportError, ValueError):
        pass
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
    add_signal(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
    loop.run()
    for pipeline in pipelines:
        pipeline.set_state(Gst.State.NULL)
    gate.close()
    meta["ended"] = datetime.now().astimezone().isoformat(timespec="seconds")
    (out / "meeting.json").write_text(json.dumps(meta, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
