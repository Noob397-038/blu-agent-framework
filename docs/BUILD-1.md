# Blu build 1 (1.3.0.1 · Internal): what it is, and how to run it on the build laptop

Approved by Siam on 30 Oct 2026 (HQ DECISIONS): Blu Meet, the dashboard's talk toggle, the Browser's Agent mode,
and only as much of R&D, Security, Vault and Models as Blu Meet needs. The shell's side is in `blu_AOS`.

## How a meeting goes through Blu

```
 the shell (blu)           gate 2 (blu-gate)                 Blu Engine (blu-engine)        Blu (blu-mind)
 Meeting button on  ─┐
 recorder (reader) ──┼─ audio ─▶ live.sock ─ listen ─────────▶ voice detector: pieces
   FLAC, screen.webm │                       ◀── pieces ──────  live English: "Blu …"
                     │          batches ── transcribe ───────▶ whisper.cpp (bn: 1 beam)
                     │          checks: rules, orders,   ──────▶ detector (en) / Qwen3.5-2B review (all Bangla)
                     │          in/meet/ID/questions ─────────────────────────────────────▶ hand up, answer (2B),
                     │          in/meet/ID/so-far.json                                      passcode, voice (Piper)
 Meeting button off ─┘          in/meet/ID/transcript.json ──────────────────────────────▶ notes (Qwen3.5-4B),
                                                                                           numbers checked,
 link.sock ◀──── state, notices, say, approvals, passcode, play, chime, browser steps ───── next steps, cards
```

Blu itself never sees audio or unchecked text: only fixed forms (`blu/forms.py`).

## On the build laptop

```
. ~/blu-dev/env.sh                       # BLU_ROOT, BLU_RUN, BLU_MODELS (~/blu-dev/models-volume), the binaries
~/blu-dev/venv/bin/python -m unittest discover tests                     # the fast tests
BLU_REAL_MODELS=1 ~/blu-dev/venv/bin/python -m unittest tests.test_real_models   # every runner on the real models
~/blu-dev/venv/bin/python tools/e2e_meeting.py make /tmp/meeting.wav     # a spoken test meeting
BLU_TEST_GST='{…}' ~/blu-dev/venv/bin/python tools/e2e_meeting.py run /tmp/meeting.wav en failed
```

## Known limits of build 1

- **Live listening is English only** (the streaming model is English); a question to Blu in Bangla is not heard
  live.
- **Bangla transcripts are poor** with Whisper large-v3-turbo at one beam (decided 30 Oct): misspelt, with English
  words and nonsense mixed in, and the 4B's notes from them can be wrong. The beam is a setting
  (`BLU_ROOT/engine/speech.json`, `{"beam_bn": 5}`), and M5 measures what more beams cost; the real fix is a
  Bangla-tuned Whisper (the model chat's catalogue) and a graphics card in the server PC.
- **Online meetings:** Blu raises its hand in Meet, but its answer goes only to Siam's talk panel: its voice into
  Meet needs a microphone of its own (a PipeWire virtual source), the next step, and the shell posts nothing in a
  meeting's chat but the one line that Blu is recording. Joining needs Blu's own Google account (not made yet).
- **The breakers only watch.** Online meetings run in the session's browser, so their traffic is counted under
  "Browser agent" until the meeting doer has a unit of its own.
- **One process for Blu Engine:** no cloud model yet, so the router and the runners share `blu-engine` with no
  network; they split when the first cloud model comes (plan v1 section 4.1).
- **Model packages and Blu packages are signed with the build laptop's update key;** a model key of its own is the
  plan's proposal.
- **The Dell is slow for Whisper** (plan v1 section 4.3 and the M5 measurements): the ASUS's speeds decide; the real
  fix is a graphics card in the server PC (next stage).
