"""The recorder end to end with GStreamer: a WAV file as the meeting, FLAC out, the audio streamed to a stand-in
gate 2; and kept for later when gate 2 is away. Skipped where there is no GStreamer with flacenc."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path

from blu import paths, wire
from tests.support import Sandboxed

ROOT = Path(__file__).resolve().parents[1]
LOCAL = Path.home() / "bluaos-build/tools/media-root"          # the build laptop's GStreamer, unpacked


def gstreamer_env() -> dict | None:
    probe = ("import gi; gi.require_version('Gst', '1.0'); from gi.repository import Gst; Gst.init(None); import sys;"
             "sys.exit(0 if all(Gst.ElementFactory.find(e) for e in ('flacenc','appsink','wavparse','tee')) else 1)")
    if subprocess.run(["/usr/bin/python3", "-c", probe], capture_output=True).returncode == 0:
        return {}
    lib = LOCAL / "usr/lib/x86_64-linux-gnu"
    if not (lib / "girepository-1.0/Gst-1.0.typelib").exists():
        return None
    env = {"LD_LIBRARY_PATH": f"{lib}:{lib}/pulseaudio:{lib}/samba", "GI_TYPELIB_PATH": str(lib / "girepository-1.0"),
           "GST_PLUGIN_SYSTEM_PATH_1_0": f"{lib}/gstreamer-1.0:/usr/lib/x86_64-linux-gnu/gstreamer-1.0",
           "GST_PLUGIN_SCANNER_1_0": "/usr/lib/x86_64-linux-gnu/gstreamer1.0/gstreamer-1.0/gst-plugin-scanner",
           "GST_REGISTRY_1_0": str(Path(tempfile.gettempdir()) / "blu-tests-gst-registry.bin"),
           "PYTHONPATH": str(LOCAL / "usr/lib/python3/dist-packages")}
    done = subprocess.run(["/usr/bin/python3", "-c", probe], capture_output=True, env={**os.environ, **env})
    return env if done.returncode == 0 else None


GST = gstreamer_env()


def tone_wav(path: Path, seconds: float = 2.0) -> None:
    import math
    import struct
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i * 0.05))) for i in range(int(16000 * seconds))))


@unittest.skipIf(GST is None, "no GStreamer here")
class RecorderTests(Sandboxed):
    def run_recorder(self, live: Path) -> subprocess.CompletedProcess:
        source = self.tmp / "meeting.wav"
        tone_wav(source)
        env = {**os.environ, **GST, "PYTHONPATH": f"{ROOT}:{GST.get('PYTHONPATH', '')}"}
        return subprocess.run(["/usr/bin/python3", "-m", "blu.meet.recorder", "--id", "m1", "--out",
                               str(self.tmp / "Meetings/m1"), "--pieces", str(paths.room("quarantine") / "meet/m1"),
                               "--source", f"file:{source}", "--live", str(live)],
                              env=env, capture_output=True, text=True, timeout=120)

    def test_flac_is_written_and_the_audio_streamed_to_gate_2(self):
        got = {"audio": 0, "start": None, "end": False}

        def gate(conn, caller):
            got["start"] = conn.receive()
            conn.send({"ok": True})
            for message in conn.messages():
                if message.get("end"):
                    got["end"] = True
                    return
                got["audio"] += len(message.get("audio", ""))

        server = wire.serve(paths.socket("live"), gate)
        try:
            done = self.run_recorder(paths.socket("live"))
        finally:
            server.shutdown()
        self.assertEqual(done.returncode, 0, done.stderr)
        flac = self.tmp / "Meetings/m1/audio.flac"
        self.assertTrue(flac.exists() and flac.stat().st_size > 1000)
        self.assertEqual(flac.read_bytes()[:4], b"fLaC")
        self.assertEqual(got["start"]["meeting"], "m1")
        self.assertGreater(got["audio"], 2 * 16000 * 2)          # base64 of 2 s of 16 kHz s16le
        self.assertTrue(got["end"])
        meta = json.loads((self.tmp / "Meetings/m1/meeting.json").read_text())
        self.assertIn("ended", meta)

    def test_without_gate_2_the_audio_is_kept_for_later(self):
        done = self.run_recorder(self.tmp / "nobody.sock")
        self.assertEqual(done.returncode, 0, done.stderr)
        kept = paths.room("quarantine") / "meet/m1/audio.wav"
        with wave.open(str(kept)) as audio:
            self.assertAlmostEqual(audio.getnframes() / 16000, 2.0, delta=0.1)
        self.assertTrue((paths.room("quarantine") / "meet/m1/later.txt").exists())


if __name__ == "__main__":
    unittest.main()
