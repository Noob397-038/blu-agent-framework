"""What the admin asks Blu to do, found in what they say (Siam, 7 Nov 2026: BRIEF sections 1, 3 and 4).

Talking to Blu used to be a model's words only: asked to send a mail or join a meeting, it answered as if it had. Now a
message that asks for something outside the conversation becomes actions, and Blu AOS's own code does each one
(blu/mind/service.py `act`); what Blu then says comes from what really happened.

    find(text, now, chat) -> {"actions": [action, ...], "unsupported": [what, ...]}

An action is one of:
    {"do": "send-mail", "to": [name|address|"admin"], "cc": [...], "subject", "about", "at": "YYYY-MM-DD HH:MM" | ""}
    {"do": "join-meeting", "link", "at": "" (now) | "YYYY-MM-DD HH:MM", "title", "language": "bn"|"en"}
    {"do": "remind", "who": name|"admin", "what", "at"}
    {"do": "add-task", "what", "who", "due"}

A Google Meet link is found by its shape, without a model. The rest is read by the model the admin gave the "act" task
(Settings › Blu's brain), told the time in Dhaka; whatever it returns is checked here field by field, and an action that
does not pass is dropped, never guessed.
"""

import json
import re
from datetime import datetime, timedelta

MEET = re.compile(r"(?:https?://)?meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})(?:\?[^\s]*)?", re.IGNORECASE)
EMAIL = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
# Only a message with one of these is read for actions (a model call takes seconds on the ASUS's processor).
ASKS = re.compile(r"(\b(send|sent|mail|e-?mail|write to|forward|tell|inform|let \w+ know|join|meet(ing)?|link|call|"
                  r"remind|reminder|schedule|tomorrow|tonight|at \d|task|todo|to-do|follow[- ]?up|add|whatsapp|message|"
                  r"text|need to|have to|has to|must|deadline|appointment|next week|next month|by (mon|tues|wednes|thurs|fri|satur|sun)day)\b|"
                  r"আগামীকাল|পরশু|সপ্তাহে|করতে হবে|মেইল|ইমেইল|পাঠা|জয়েন|মিটিং|লিংক|লিঙ্ক|মনে করিয়ে|রিমাইন্ড|টাস্ক|কাজ|জানাও|জানিয়ে)",
                  re.IGNORECASE)
TIME = "%Y-%m-%d %H:%M"
KINDS = ("send-mail", "join-meeting", "remind", "add-task")

RULES = """You find what the admin is asking their assistant Blu to DO, outside this conversation. Now it is {now} in Dhaka.
Answer with JSON only: {{"actions": [...], "unsupported": [...]}}.
Each action is one of:
  {{"do": "send-mail", "to": [...], "cc": [], "subject": "...", "about": "what the mail must say, in full", "at": ""}}
  {{"do": "join-meeting", "link": "...", "at": "", "title": "..."}}
  {{"do": "remind", "who": "...", "what": "...", "at": "YYYY-MM-DD HH:MM"}}
  {{"do": "add-task", "what": "...", "who": "...", "due": ""}}
Rules:
- "to", "cc" and "who": an email address exactly as written, or a person's name exactly as written, or "admin" for the
  admin themself ("me", "myself", "to me").
- "at": "" for now; otherwise the exact local time "YYYY-MM-DD HH:MM" (24-hour clock) of what the admin said
  ("Monday at 9" is the next Monday, 09:00).
- "unsupported": a short phrase for each thing asked that is none of these actions (a phone call, posting online,
  buying, deleting something...).
- Planning ahead is an action too (Blu plans the admin's upcoming tasks): when the admin tells you something they or
  someone must do later ("I have to call the bank tomorrow at 11", "we must send the quotation by Thursday"), it is a
  "remind" for the admin at that time when a time is given, or else an "add-task" with "due" "YYYY-MM-DD HH:MM" (the
  day at 09:00) when a day is given, or an "add-task" with no "due".
- Nothing asked: {{"actions": [], "unsupported": []}}. Questions, chat and asking for information are not actions.
- Never invent an address, a name, a link or a time that the admin did not give."""


def asks(text: str) -> bool:
    return bool(ASKS.search(text or "") or MEET.search(text or ""))


def meet_link(text: str) -> str:
    found = MEET.search(text or "")
    return f"https://meet.google.com/{found.group(1).lower()}" if found else ""


def _when(value, now: datetime) -> str | None:
    """"" for now, a checked "YYYY-MM-DD HH:MM", or None when it is not a time. A time already past is now."""
    if not value:
        return ""
    try:
        at = datetime.strptime(str(value).strip()[:16], TIME)
    except ValueError:
        return None
    if at <= now.replace(tzinfo=None) + timedelta(minutes=1):
        return ""
    if at > now.replace(tzinfo=None) + timedelta(days=366):
        return None
    return at.strftime(TIME)


def _people(values) -> list[str]:
    people = []
    for value in values if isinstance(values, list) else [values] if isinstance(values, str) else []:
        value = " ".join(str(value).split())[:120]
        if not value:
            continue
        if value.lower() in ("me", "myself", "admin", "the admin", "you", "আমাকে", "আমি"):
            value = "admin"
        elif "@" in value and not EMAIL.match(value):
            continue
        if value not in people:
            people.append(value)
    return people[:20]


def checked(action: dict, now: datetime, text: str) -> dict | None:
    """One action as the model wrote it, checked field by field against what the admin said; None if it fails."""
    if not isinstance(action, dict) or action.get("do") not in KINDS:
        return None
    do = action["do"]
    at = _when(action.get("at", ""), now)
    if at is None:
        return None
    if do == "send-mail":
        to = _people(action.get("to"))
        if not to:
            return None
        for address in to:                     # an address must be one the admin wrote, never one a model made up
            if "@" in address and address.lower() not in text.lower():
                return None
        return {"do": do, "to": to, "cc": _people(action.get("cc")), "at": at,
                "subject": " ".join(str(action.get("subject", "")).split())[:200],
                "about": str(action.get("about", "")).strip()[:3000] or text[:3000]}
    if do == "join-meeting":
        # Only a link the admin wrote here; "" means "the link I sent you" (Blu then uses the last one it received).
        link = meet_link(text)
        return {"do": do, "link": link, "at": at, "title": " ".join(str(action.get("title", "")).split())[:120]}
    if do == "remind":
        who = _people(action.get("who")) or ["admin"]
        what = " ".join(str(action.get("what", "")).split())[:300]
        if not what or not at:
            return None
        return {"do": do, "who": who[0], "what": what, "at": at}
    what = " ".join(str(action.get("what", "")).split())[:300]
    if not what:
        return None
    return {"do": do, "what": what, "who": (_people(action.get("who")) or ["admin"])[0],
            "due": " ".join(str(action.get("due", "")).split())[:60]}


def _json(text: str) -> dict:
    text = text or ""
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        data = json.loads(text[start:end])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def find(text: str, now: datetime, chat=None) -> dict:
    """The actions in the admin's message (see the module's docstring). `chat(system, user)` asks the model; without
    one (or when it fails), only a Meet link is found."""
    found = {"actions": [], "unsupported": []}
    if not asks(text):
        return found
    data = {}
    if chat is not None:
        try:
            data = _json(chat(RULES.format(now=now.strftime("%A %d %B %Y, %H:%M")), text))
        except Exception:
            data = {}
    for action in data.get("actions") or []:
        good = checked(action, now, text)
        if good is not None and good not in found["actions"]:
            found["actions"].append(good)
    for what in data.get("unsupported") or []:
        what = " ".join(str(what).split())[:120]
        if what:
            found["unsupported"].append(what)
    link = meet_link(text)
    if link and not any(a["do"] == "join-meeting" for a in found["actions"]):
        found["actions"].append({"do": "join-meeting", "link": link, "at": "", "title": ""})
    found["unsupported"] = found["unsupported"][:5]
    found["actions"] = found["actions"][:6]
    return found
