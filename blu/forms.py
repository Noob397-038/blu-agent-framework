"""Fixed forms: the only shape outside content has when it reaches Blu (plan v1 section 3.5).

A form is a JSON object with "form" (its kind) and the fields its schema allows, each of a set type and length.
Gate 2 makes them (`make`), cutting lengths there, not in Blu; Blu accepts only what `check` passes. A field that is
not in the schema is dropped, so nothing rides along unseen.
"""

import json
from pathlib import Path

from blu.audit import now

TEXT = 2000           # a summary's length (the plan's "say, 2,000")
TITLE = 200

# kind -> {field: (type, max length or None, required)}
SCHEMAS: dict[str, dict[str, tuple]] = {
    "meeting-transcript": {
        "meeting": (str, 40, True),
        "language": (str, 5, True),
        "pieces": (list, 5000, True),        # [{"start": s, "end": s, "text": str, "reviewed": bool}]
        "notes": (list, 50, False),          # gate 2's notes ("3 pieces reviewed by the 2B", "1 piece rejected")
        "source": (str, TITLE, True),
        "made": (str, 40, True),
    },
    "meeting-question": {
        "meeting": (str, 40, True),
        "time": (float, None, True),         # seconds from the meeting's start
        "text": (str, 500, True),            # what was said to Blu, as heard by the live listener
        "direct": (bool, None, True),        # asked Blu directly, or only named it
        "floor": (bool, None, False),        # the host gave Blu the floor ("Blu, go ahead")
        "notes": (list, 10, False),
        "made": (str, 40, True),
    },
    "admin-message": {                       # a message from the admin's own account (blu/reach), checked
        "channel": (str, 10, True),          # "mail", "telegram", "discord", "whatsapp"
        "text": (str, 4000, True),           # what the admin wrote (a passcode in it taken out, into the vault)
        "subject": (str, 300, False),
        "received": (str, 40, True),
        "ref": (str, 60, True),              # the message's own name, for Blu's answer and its passcode
        "passcode": (bool, None, False),     # a passcode came with it: in the vault as meeting-passcode:<ref>
        "notes": (list, 10, False),
        "made": (str, 40, True),
    },
    "admin-answer": {                        # Blu's answer to the admin, for the messenger to send (out/reach)
        "channel": (str, 10, True),
        "ref": (str, 60, True),
        "text": (str, 4000, True),
        "subject": (str, 300, False),
        "made": (str, 40, True),
    },
    "send-mail": {                           # a mail Blu sends (out/reach): the messenger sends it, logs it, says how it went
        "ref": (str, 60, True),
        "to": (list, 20, True),              # addresses, people's names (Settings › Accounts › People) or "admin"
        "cc": (list, 20, False),
        "subject": (str, 300, True),
        "text": (str, 20000, True),
        "at": (str, 20, False),              # "YYYY-MM-DD HH:MM" (Dhaka) to send then; "" or absent: now
        "why": (str, 30, True),              # "admin-order", "meeting", "reminder", "approved-card", "answer"
        "meeting": (str, 40, False),
        "made": (str, 40, True),
    },
    "mail-result": {                         # how a send-mail went (in/reach), from the messenger
        "ref": (str, 60, True),
        "ok": (bool, None, True),
        "status": (str, 20, True),           # "sent", "scheduled", "failed", "cancelled"
        "to": (list, 20, True),              # the addresses it went to (names resolved), or the names not found
        "subject": (str, 300, True),
        "when": (str, 40, True),             # when it was sent, or is to be
        "error": (str, 300, False),
        "made": (str, 40, True),
    },
    "reach-status": {                        # what Blu's messenger can do now (in/reach), written when it changes
        "mail": (str, 300, True),            # "connected", "not-set-up", or what went wrong ("refused: …")
        "address": (bool, None, True),       # the admin's mail address is set (orders by mail are read)
        "whatsapp": (str, 60, True),         # "set-up" or "not-set-up"
        "telegram": (str, 60, True),
        "discord": (str, 60, True),
        "people": (list, 200, True),         # the names Blu can write to (Settings › Accounts › People): names only
        "made": (str, 40, True),
    },
    "talk": {
        "text": (str, TEXT, True),
        "via": (str, 10, True),              # "text" or "voice"
        "notes": (list, 10, False),
        "made": (str, 40, True),
    },
    "meeting-notes": {
        "meeting": (str, 40, True),
        "language": (str, 5, True),
        "summary": (str, TEXT * 2, True),
        "decisions": (list, 50, True),
        "actions": (list, 50, True),         # [{"who", "what", "when"}]
        "speakers": (list, 50, False),
        "numbers": (list, 200, True),        # [{"text", "value", "found", "time", "note"}]
        "made": (str, 40, True),
    },
}


class FormError(ValueError):
    pass


def _cut(value, kind, limit):
    if kind is str and limit is not None:
        return value[:limit]
    if kind is list and limit is not None:
        return value[:limit]
    return value


def make(form: str, **fields) -> dict:
    """A form of this kind from these fields: unknown fields dropped, lengths cut, types and required fields checked."""
    schema = SCHEMAS.get(form)
    if schema is None:
        raise FormError(f"no such form: {form}")
    fields.setdefault("made", now())
    out = {"form": form}
    for name, (kind, limit, required) in schema.items():
        if name not in fields or fields[name] is None:
            if required:
                raise FormError(f"{form}: {name} is required")
            continue
        value = fields[name]
        if kind is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, kind) or (kind is not bool and isinstance(value, bool)):
            raise FormError(f"{form}: {name} must be {kind.__name__}")
        out[name] = _cut(value, kind, limit)
    return out


def check(data: dict) -> dict:
    """The form as Blu may read it, or FormError."""
    if not isinstance(data, dict) or "form" not in data:
        raise FormError("not a form")
    fields = {k: v for k, v in data.items() if k != "form"}
    return make(data["form"], **fields)


def write(path: Path, form: dict) -> Path:
    check(form)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".part")
    temp.write_text(json.dumps(form, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)
    return path


def read(path: Path) -> dict:
    return check(json.loads(Path(path).read_text(encoding="utf-8")))
