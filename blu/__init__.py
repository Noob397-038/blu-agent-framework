"""Blu, the agent that Blu AOS is built for (OceanBlu, phase 1).

The parts and who runs each (plan v1 section 1; docs/ARCHITECTURE.md):
    blu.engine    Blu Engine: one API for every model task; its router runs outside Blu's room (blu-engine),
                  its runners inside, with no network (blu-run)
    blu.gate      gate 2, the security team: outside content becomes fixed forms, or is rejected (blu-gate)
    blu.breakers  gate 1, the circuit breakers: watch-only in this build (blu-gate)
    blu.vault     the secret vault (blu-vault)
    blu.mind      Blu itself, in its airtight room: no network, fixed forms only (blu-mind)
    blu.meet      Blu Meet: the recorder (a reader in the shell's session), transcription, notes, speaking
"""

import hashlib

OWNER = "OceanBlu Technologies & Ventures Ltd."
COPYRIGHT = f"© 2026 {OWNER} All rights reserved."
AUTHORS = ("Hasibul Alam Siam (lead)", "Sikhon (visionary lead)", "Rafid Sharker", "Shahriar", "All Mokite Khandaker Nayeem")
# OceanBlu's own namespace for the names a build gives itself (lineage()).
_LINEAGE = (21, 57, 63, 59, 52, 24, 54, 47, 122, 14, 63, 57, 50, 52, 53, 54, 53, 61, 51, 63, 41, 122, 124, 122, 12, 63, 52,
            46, 47, 40, 63, 41, 122, 22, 46, 62, 116, 122, 38, 122, 18, 59, 41, 51, 56, 47, 54, 122, 27, 54, 59, 55, 122, 9,
            51, 59, 55, 122, 38, 122, 9, 51, 49, 50, 53, 52, 122, 38, 122, 8, 59, 60, 51, 62, 122, 9, 50, 59, 40, 49, 63, 40,
            122, 38, 122, 9, 50, 59, 50, 40, 51, 59, 40, 122, 38, 122, 27, 54, 54, 122, 23, 53, 49, 51, 46, 63, 122, 17, 50,
            59, 52, 62, 59, 49, 63, 40, 122, 20, 59, 35, 63, 63, 55, 122, 38, 122, 24, 54, 47, 122, 27, 21, 9, 122, 104,
            106, 104, 108)


def lineage() -> str:
    """The build's lineage stamp (64 hex), the same as Blu AOS's: every Blu package carries it in its signed manifest."""
    return hashlib.sha256(bytes(b ^ 0x5A for b in _LINEAGE)).hexdigest()


VERSION = "1.3.0.11"         # A.B.C.D (common/VERSIONING.md): Blu alone is 1.3.0.D; this is Blu build 11
CHANNEL = "Internal"
