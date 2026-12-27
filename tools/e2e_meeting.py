"""An end-to-end meeting on a developer's laptop: Blu's services running for real (Blu Engine on the real models,
gate 2, the vault, Blu's mind), a stand-in for Blu AOS's shell on the link, and the recorder fed a WAV file as
the meeting. Prints what Blu told the shell, and the notes.

    python3 tools/e2e_meeting.py make OUT.wav          a spoken English test meeting (Blu's own voice; silences)
    python3 tools/e2e_meeting.py run MEETING.wav LANG [PASSCODE_RESULT]

Needs the developer environment (~/blu-dev/env.sh) and GStreamer for the recorder.
"""

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LINES = [
    "Good morning everyone. Let's start the weekly supply meeting.",
    "The delivery of forty units is planned for Sunday.",
    "Rahim will send the invoice of one hundred and twenty thousand taka on Monday.",
    "Blue, when is the delivery?",
    "Thank you. Next, the new warehouse opens in March.",
    "Blue, what is the client's budget?",
    "Blue, send the contract to everyone.",
    "That's all for today. Thank you.",
]


def make(out: str) -> None:
    import array
    import wave
    from blu.engine import catalogue, runners
    voice = runners.VoiceRunner(catalogue.MODELS["voice-en"])
    pcm = array.array("h", [0] * 16000 * 2)
    for line in LINES:
        tmp = Path(out).with_suffix(".line.wav")
        voice.speak(line, str(tmp))
        samples, rate = runners.read_wav(tmp)
        step = rate / 16000                                   # 22050 -> 16000, nearest sample (a test clip)
        pcm.extend(int(samples[int(i * step)] * 32767) for i in range(int(len(samples) / step)))
        pcm.extend([0] * 16000 * 4)
        tmp.unlink()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(pcm.tobytes())
    print(f"{out}: {len(pcm) / 16000:.1f} s")


def run(meeting_wav: str, language: str, passcode_result: str = "failed") -> None:
    from blu import paths, wire
    env = dict(os.environ)
    procs = []
    for module in ("blu.engine.service", "blu.vault.service", "blu.gate.service", "blu.mind.service"):
        log = open(paths.root() / f"{module}.log", "w")
        procs.append(subprocess.Popen([sys.executable, "-m", module], env=env, stdout=log, stderr=log))
        time.sleep(1.5)
    heard: queue.Queue = queue.Queue()
    started = time.monotonic()
    shell = None
    for _ in range(40):
        try:
            shell = wire.connect(paths.socket("link"), timeout=None)
            break
        except OSError:
            time.sleep(0.5)

    def listen():
        for message in shell.messages():
            message["_t"] = round(time.monotonic() - started, 1)
            heard.put(message)
            if message["type"] == "passcode":
                shell.send({"type": "passcode", "meeting": message["meeting"], "result": passcode_result})
    threading.Thread(target=listen, daemon=True).start()
    shell.send({"type": "hello", "language": "en", "version": "dev"})
    mid = time.strftime("%Y-%m-%d-%H%M")
    shell.send({"type": "meeting", "on": True, "id": mid, "kind": "offline", "language": language})
    gst = json.loads(os.environ.get("BLU_TEST_GST", "{}"))
    recorder = subprocess.run([
        "/usr/bin/python3", "-m", "blu.meet.recorder", "--id", mid, "--language", language,
        "--out", str(paths.root() / "Meetings" / mid), "--pieces", str(paths.room("quarantine") / "meet" / mid),
        "--source", f"file:{meeting_wav}", "--live", str(paths.socket("live"))],
        env={**env, **gst, "PYTHONPATH": f"{ROOT}:{gst.get('PYTHONPATH', '')}"}, capture_output=True, text=True)
    print(f"[{time.monotonic() - started:.1f}] recorder done ({recorder.returncode}) {recorder.stderr[-200:]}")
    shell.send({"type": "meeting", "on": False, "id": mid})
    notes = None
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        try:
            message = heard.get(timeout=5)
        except queue.Empty:
            continue
        brief = {k: v for k, v in message.items() if k not in ("cards",)}
        if message["type"] == "approvals":
            brief["cards"] = [c["title"] for c in message["cards"]]
        print(json.dumps(brief, ensure_ascii=False)[:300], flush=True)
        if message["type"] == "meeting-state" and message.get("notes"):
            notes = message["notes"]
            time.sleep(3)
            while not heard.empty():
                print(json.dumps(heard.get(), ensure_ascii=False)[:300])
            break
    if notes:
        print(json.dumps(json.loads(Path(notes).read_text()), ensure_ascii=False, indent=1))
    print(f"total {time.monotonic() - started:.0f} s")
    for proc in procs:
        proc.send_signal(signal.SIGINT)
    for proc in procs:
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    if sys.argv[1] == "make":
        make(sys.argv[2])
    else:
        run(sys.argv[2], sys.argv[3], *(sys.argv[4:5]))
