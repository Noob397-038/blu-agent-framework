"""Blu's worker: an optional separate service that does real work (research, writing, planning in steps, with tools) for Blu.

Blu stays the one people meet: its name, its voice, its chat, its honesty checks (blu/mind/honest.py) and the actions
only Blu AOS's own code does (blu/mind/acts.py). When a worker is installed, blu-mind hands it "work" requests and checks
what comes back like any other reply; when none is installed, Blu answers by itself.

The worker is not part of this repository. blu-mind talks to it over one Unix socket (worker.sock) with two requests,
and treats a missing socket as "no worker" (see ask_worker in blu/mind/service.py):

    {"op": "status"}                                    -> {"ready": true | false}
    {"op": "work", "text", "history", "context"}        -> {"ok": true, "text", "model", "tools"} | {"ok": false, "error"}

Model calls from a worker go through Blu Engine's "complete" (blu/engine/service.py), which only the worker's account may
call, to the model the admin chose for "work" in Settings.
"""
