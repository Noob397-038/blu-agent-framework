"""Meetings from the admin (Siam, 4 Nov 2026): the admin sends Blu a meeting by mail, WhatsApp, Discord or Telegram (its
link, time, details and passcode); Blu puts it in its schedule, says so to the admin, and joins it when it starts.

An invitation is a message from the admin (form admin-message, blu/reach) with a meeting link in it. Its time and title
are read by the 4B as JSON against Dhaka's present time; failing that, a plain "10:30" / "10.30 am" with "today" or
"tomorrow" is read here. A passcode never reaches Blu: the messenger kept it in the vault (meeting-passcode:<ref>) and
the schedule keeps only that ref.

The schedule is room/memory/schedule.json: [{"id", "title", "start" (ISO, Dhaka), "link", "kind": "online",
"language", "passcode_ref", "channel", "ref", "status": "waiting"|"started"|"missed"}].
"""

import json
import re
from datetime import datetime, timedelta, timezone

from blu import paths

DHAKA = timezone(timedelta(hours=6))
LINK = re.compile(r"https?://(?:meet\.google\.com/[a-z]{3,4}-[a-z]{4}-[a-z]{3,4}|[\w.-]*zoom\.us/[^\s>)\]]+|"
                  r"teams\.(?:microsoft|live)\.com/[^\s>)\]]+)", re.IGNORECASE)
TIME = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\s*(am|pm|a\.m\.|p\.m\.)?", re.IGNORECASE)
LATE_S = 15 * 60            # a meeting found up to this late is still joined
JOIN_EARLY_S = 60           # Blu goes in this long before the start

EXTRACT = ("Read this meeting invitation. Now it is {now} in Dhaka. Answer with JSON only: {{\"title\": short title, "
           "\"start\": \"YYYY-MM-DDTHH:MM\" in Dhaka time or null if no time is given, \"language\": \"bn\" or \"en\" "
           "(the meeting's language; bn unless it is clearly English)}}.")


def find_link(text: str) -> str:
    found = LINK.search(text or "")
    return found.group(0).rstrip(".,;") if found else ""


def plain_time(text: str, now: datetime) -> datetime | None:
    """A "10:30" or "4.15 pm" with "tomorrow" (or আগামীকাল) in it; today otherwise."""
    found = TIME.search(text or "")
    if not found:
        return None
    hour, minute, half = int(found.group(1)), int(found.group(2)), (found.group(3) or "").lower().replace(".", "")
    if half == "pm" and hour < 12:
        hour += 12
    if half == "am" and hour == 12:
        hour = 0
    day = now.date() + timedelta(days=1 if re.search(r"tomorrow|আগামীকাল|কাল", text, re.IGNORECASE) else 0)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=DHAKA)


def read_invitation(form: dict, chat=None, now: datetime | None = None) -> dict | None:
    """The meeting in an admin-message, or None when there is no meeting link in it."""
    now = now or datetime.now(DHAKA)
    text = f"{form.get('subject', '')}\n{form.get('text', '')}".strip()
    link = find_link(text)
    if not link:
        return None
    meeting = {"title": (form.get("subject") or "Meeting")[:120], "start": None, "language": "bn"}
    if chat is not None:
        try:
            reply = chat(EXTRACT.format(now=now.strftime("%A %d %B %Y %H:%M")), text[:3000])
            data = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
            if isinstance(data.get("title"), str) and data["title"].strip():
                meeting["title"] = data["title"].strip()[:120]
            if data.get("language") in ("bn", "en"):
                meeting["language"] = data["language"]
            if isinstance(data.get("start"), str):
                start = datetime.fromisoformat(data["start"])
                meeting["start"] = start if start.tzinfo else start.replace(tzinfo=DHAKA)
        except (ValueError, TypeError, KeyError):
            pass
    if meeting["start"] is None:
        meeting["start"] = plain_time(text, now)
    meeting.update(link=link, kind="online", channel=form.get("channel", ""), ref=form.get("ref", ""),
                   passcode_ref=form.get("ref", "") if form.get("passcode") else "")
    return meeting


def load() -> list[dict]:
    try:
        data = json.loads((paths.room("memory") / "schedule.json").read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def keep(schedule: list[dict]) -> None:
    path = paths.room("memory") / "schedule.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(schedule[-200:], ensure_ascii=False, indent=1))


def add(meeting: dict) -> dict:
    schedule = load()
    entry = {"id": f"s{len(schedule) + 1}-{meeting['start']:%Y%m%d%H%M}", "title": meeting["title"],
             "start": meeting["start"].isoformat(timespec="minutes"), "link": meeting["link"], "kind": "online",
             "language": meeting["language"], "passcode_ref": meeting["passcode_ref"], "channel": meeting["channel"],
             "ref": meeting["ref"], "status": "waiting"}
    keep(schedule + [entry])
    return entry


def due(now: datetime | None = None) -> list[dict]:
    """The meetings to join now (from JOIN_EARLY_S before their start to LATE_S after it); marked started. Those
    later still are marked missed."""
    now = now or datetime.now(DHAKA)
    schedule, ready = load(), []
    for entry in schedule:
        if entry.get("status") != "waiting":
            continue
        start = datetime.fromisoformat(entry["start"])
        if now >= start - timedelta(seconds=JOIN_EARLY_S):
            if now <= start + timedelta(seconds=LATE_S):
                entry["status"] = "started"
                ready.append(entry)
            else:
                entry["status"] = "missed"
    if ready or any(e.get("status") == "missed" for e in schedule):
        keep(schedule)
    return ready


def confirmation(entry: dict) -> str:
    start = datetime.fromisoformat(entry["start"])
    when = start.strftime("%A %d %B, %H:%M")
    passcode = " The passcode is kept in my vault." if entry.get("passcode_ref") else ""
    return f"Noted: “{entry['title']}”, {when} (Dhaka). I'll join it with my own account and record it.{passcode}"
