# Blu agent framework

**The code of Blu, the AI agent that Blu AOS is built for: a small set of locked-down services, each with its own account and no network access.**

## The idea

Blu does its thinking in an **airtight room**. Anything from the outside world (a meeting, a message, a file) is turned into a fixed form first, and only the fixed form goes in. The services around it each do one job:

| Part | What it does |
|---|---|
| `blu/engine` | One API for every model task. One big model at a time, on llama.cpp, whisper.cpp and ONNX Runtime |
| `blu/gate` | Turns outside content into fixed forms: rules, Bangla and English order checks, a detector, a small-model review |
| `blu/breakers` | Circuit breakers that watch the system (watch-only in this build) |
| `blu/vault` | The secret vault. Each secret is readable only by the one service that needs it |
| `blu/mind` | Blu itself, in its room: no network, fixed forms only |
| `blu/meet` | Blu Meet, the meeting recorder, and Blu's side of meetings |
| `blu/reach` | Channels (WhatsApp and email) that read only what the admin sent |

Every Blu service runs with `PrivateNetwork=yes` (see `packaging/`), and Blu's replies are checked for honesty before they reach a person (`blu/mind/honest.py`).

**166 tests pass** (`python3 -m unittest discover tests`; the model tests run only with `BLU_REAL_MODELS=1`).

## What this public copy leaves out

Blu can optionally hand heavy work to a separate worker service. That adapter and its fetch tools are not in this copy. The interface is described in `blu/worker/`, and Blu runs without it.

**Status.** In active development, internal builds only. Source is published here for viewing. &copy; 2026 OceanBlu Technologies & Ventures Ltd. All rights reserved, see [NOTICE.md](NOTICE.md). I led the build of Blu AOS at OceanBlu.

Runs on [blu_AOS](https://github.com/Noob397-038/blu_AOS). Part of the [Blu AOS showcase](https://github.com/Noob397-038/blu-aos-showcase).

---

## Engineering reference: Blu

Blu is the agent that Blu AOS is built for (OceanBlu, phase 1: OceanBlu's own use). This repository is Blu's code;
Blu AOS's is `blu_AOS`. They are one project, built together (HQ DECISIONS, 30 Oct 2026).

The plan it follows is the builder's plan v1 (HQ `chats/Blu AOS Here/reports/`), on HQ's foundation
(`BLU-FOUNDATION.md`) and decisions. The first build, approved on 30 Oct 2026, is **Blu Meet**, the dashboard's talk
toggle, the Browser's Agent mode, and as much of R&D, Security, Vault and Models as Blu Meet needs.

| Part | Account | What it is |
|---|---|---|
| `blu/engine` | `blu-engine` | Blu Engine: one API for every model task; one big model at a time; llama.cpp, whisper.cpp, ONNX Runtime underneath |
| `blu/gate` | `blu-gate` | gate 2: outside content into fixed forms (rules, Bangla and English order checks, the detector, the Qwen3.5-2B review); meetings taken in piece by piece |
| `blu/breakers` | `blu-gate` | gate 1's circuit breakers, **watch-only** in this build |
| `blu/vault` | `blu-vault` | the secret vault: its own passphrase; each secret readable by its one doer; the meeting passcode only ever checked |
| `blu/mind` | `blu-mind` | Blu itself, in its airtight room: no network, fixed forms only; talks to the shell over `docs/LINK.md` |
| `blu/meet` | the shell's account | Blu Meet's recorder (a reader in the person's session) and Blu's side of meetings |

Every Blu service runs with **no network** (`PrivateNetwork=yes`): see `packaging/`. Blu's room is
`/var/lib/blu/room` (quarantine, in, out, handoff, rejected, jobs, memory).

**Versions** (HQ `common/VERSIONING.md`): Blu alone is `1.3.0.D`; Blu AOS with Blu inside is `1.2.C.D`. The first
build is Blu build 1: `1.3.0.1 · Internal`.

**Tests:** `python3 -m unittest discover tests` (the pre-commit hook runs them all; `git config core.hooksPath
.githooks`). The tests on the real models run only with `BLU_REAL_MODELS=1` (see `tests/test_real_models.py`).
