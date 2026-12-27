"""blu-reach: Blu's messenger. Run: python3 -m blu.reach.service

Every POLL_S it reads, from the vault (as its one reader), who the admin is and Blu's own accounts, and polls each
channel that has both (blu/reach/channels.py). A message from the admin becomes one fixed form, `admin-message`, in
in/reach/, after the gate's text rules; a passcode in it (a meeting's, "passcode: 123456") is taken out of the text and
put in the vault as meeting-passcode:<ref>, check-only, so Blu itself never holds it. Blu's answers to the admin come
back as files in out/reach/ (`admin-answer`) and go out on the channel the message came by, to the admin only.

WhatsApp has no API to poll: the shell keeps Blu's linked WhatsApp Web open and is the messenger's hands there. It
talks to the messenger on the messenger's own socket, /run/blu/reach.sock (only the shell's account; docs/LINK.md,
"The messenger's socket"):

    {"op": "whatsapp-in", "from": "+8801…", "messages": [{"id", "text"}]}   new messages in the chat with that number;
                                                                           taken only when it is the admin's
    {"op": "whatsapp-out"}                    -> {"answers": [{"ref", "text"}]}: Blu's answers waiting to be sent
    {"op": "whatsapp-sent", "refs": [...]}    those were sent; they stop waiting

Nothing else is read or kept: a message not from the admin is never written anywhere. With the vault locked, the
messenger waits.
"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from blu import audit, forms, paths, wire
from blu.gate import rules
from blu.reach.channels import Discord, Mail, Telegram, WhatsApp, digits

POLL_S = 30.0
CHECK_S = 600.0               # with no admin address set, how often Blu's mail sign-in is still checked


def words(error: Exception) -> str:
    """What went wrong, as a person reads it: Gmail's own words, not b'[AUTHENTICATIONFAILED] …' (imaplib and smtplib
    hand back bytes)."""
    parts = []
    for part in getattr(error, "args", ()) or (str(error),):
        if isinstance(part, bytes):
            part = part.decode("utf-8", "replace")
        parts.append(str(part))
    text = " ".join(p for p in parts if p).strip() or str(error)
    return " ".join(text.split())[:200]


def dhaka_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=6)))
PASSCODE = re.compile(r"(?i)\b(pass ?code|password|passwd|meeting code|code|পাসকোড|পাসওয়ার্ড|কোড)\s*[:：=\-–]?\s*"
                      r"([A-Za-z0-9]{3,24})\b")


def shell_account() -> str:
    """The shell's own account (Blu AOS's "blu"): the only one the messenger's socket answers."""
    return os.environ.get("BLU_SHELL_ACCOUNT", "blu")


def vault(request: dict) -> dict:
    try:
        conn = wire.connect(paths.socket("vault"), timeout=15)
        conn.send(request)
        reply = conn.receive() or {}
        conn.close()
        return reply
    except OSError:
        return {"ok": False, "error": "no vault"}


def secret(name: str, ask=vault) -> str:
    reply = ask({"op": "get", "name": name})
    return str(reply.get("value", "")) if reply.get("ok") else ""


def take_passcode(text: str) -> tuple[str, str]:
    """The text with a meeting passcode taken out, and the passcode ("" if none)."""
    found = PASSCODE.search(text)
    if not found:
        return text, ""
    kept = text[:found.start(2)] + "[kept in Blu's vault]" + text[found.end(2):]
    return kept, found.group(2)


class Messenger:
    def __init__(self, ask=vault, make=None, state_path: Path | None = None):
        self._ask = ask
        self._make = make or self._channels
        self.state_path = state_path or paths.root() / "reach" / "state.json"
        self.state = self._load()
        self.channels: dict = {}
        self._count = 0
        self.lock = threading.RLock()          # the shell's requests come on the socket's threads
        self.wake = threading.Event()          # set when the shell hands a message over: a round starts at once
        self.server = None
        self.directory: dict = {}
        self.mail_state = "not-set-up"
        self._said_status = None
        self._checked = -CHECK_S

    def _load(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state))

    def _channels(self, directory: dict) -> dict:
        admin, blu = directory.get("admin") or {}, directory.get("blu") or {}
        made = {}
        gmail = blu.get("gmail") or {}
        password = secret("account:gmail:app_password", self._ask)
        if gmail.get("address") and password:
            # Blu sends from its own address even before the admin's is set; it reads orders only from the admin's.
            made["mail"] = Mail(gmail["address"], password, admin.get("gmail", ""))
        token = secret("account:telegram:token", self._ask)
        if token and admin.get("telegram"):
            made["telegram"] = Telegram(token, admin["telegram"], self.state.setdefault("telegram", {}))
        token = secret("account:discord:token", self._ask)
        if token and admin.get("discord"):
            made["discord"] = Discord(token, admin["discord"], self.state.setdefault("discord", {}))
        if digits((blu.get("whatsapp") or {}).get("number")) and digits(admin.get("whatsapp")):
            made["whatsapp"] = WhatsApp(admin["whatsapp"], self.state.setdefault("whatsapp", {}))
        return made

    def look(self) -> int:
        """One round: every channel polled, the admin's messages handed to Blu, Blu's answers sent. How many came."""
        with self.lock:
            return self._look()

    def _look(self) -> int:
        raw = secret("account:directory", self._ask)
        if not raw:
            self.channels, self.directory = {}, {}
            self.status(mail="not-set-up")
            return 0
        try:
            self.directory = json.loads(raw)
            self.channels = self._make(self.directory)
        except ValueError:
            return 0
        came = 0
        mail_state = "connected" if "mail" in self.channels else "not-set-up"
        for name, channel in self.channels.items():
            try:
                messages = channel.poll()
                if name == "mail" and not channel.admin and time.monotonic() - self._checked > CHECK_S:
                    channel.check()                 # nothing to read yet: still say whether it can sign in
                    self._checked = time.monotonic()
            except Exception as error:
                said = words(error)
                audit.log("blu-reach", "a channel could not be read", channel=name, error=said)
                if name == "mail":
                    mail_state = "refused: " + said
                continue
            for message in messages:
                self.hand_over(message)
                came += 1
        self._save()
        self.status(mail=mail_state)
        self.send_answers()
        self.send_due()
        return came

    # --- what the messenger can do, for Blu and the dashboard ---------------------------------------------------------

    def people(self) -> list[dict]:
        found = []
        for person in (getattr(self, "directory", {}) or {}).get("people") or []:
            if isinstance(person, dict) and person.get("name"):
                found.append({"name": str(person["name"])[:120], "email": str(person.get("email", ""))[:254],
                              "whatsapp": str(person.get("whatsapp", ""))[:20]})
        return found

    def status(self, mail: str) -> None:
        """Blu is told (in/reach, a reach-status form) what can be done now, each time that changes."""
        directory = getattr(self, "directory", {}) or {}
        admin = directory.get("admin") or {}
        state = {"mail": mail, "address": bool(admin.get("gmail")),
                 "whatsapp": "set-up" if "whatsapp" in self.channels else "not-set-up",
                 "telegram": "set-up" if "telegram" in self.channels else "not-set-up",
                 "discord": "set-up" if "discord" in self.channels else "not-set-up",
                 "people": [p["name"] for p in self.people()]}
        self.mail_state = mail
        if state != self._said_status:
            self._said_status = state
            forms.write(paths.room("in") / "reach" / f"{time.time_ns()}.json", forms.make("reach-status", **state))
            audit.log("blu-reach", "can now", mail=mail.split(":")[0], whatsapp=state["whatsapp"])

    def resolve(self, names: list[str]) -> tuple[list[str], list[str]]:
        """Addresses for the admin's words: an address as it is, "admin" the admin's, a name one of the People's
        (Settings › Accounts › People: the whole name, or a first name only one person has). (addresses, not found)"""
        admin = ((getattr(self, "directory", {}) or {}).get("admin") or {}).get("gmail", "")
        people = self.people()
        addresses, unknown = [], []
        for name in names:
            name = str(name).strip()
            address = ""
            if name == "admin":
                address = admin
            elif "@" in name:
                address = name
            else:
                same = [p for p in people if p["name"].lower() == name.lower() and p["email"]]
                if not same:
                    same = [p for p in people if p["name"].lower().split()[0] == name.lower().split()[0] and p["email"]] \
                        if name.split() else []
                if len(same) == 1:
                    address = same[0]["email"]
            if address:
                if address not in addresses:
                    addresses.append(address)
            else:
                unknown.append(name)
        return addresses, unknown

    # --- mail Blu sends: now, or at the time the admin said ----------------------------------------------------------

    def _result(self, ref: str, ok: bool, status: str, to: list, subject: str, when: str, error: str = "") -> None:
        forms.write(paths.room("in") / "reach" / f"{time.time_ns()}.json",
                    forms.make("mail-result", ref=ref, ok=ok, status=status, to=[str(t)[:254] for t in to][:20],
                               subject=subject[:300], when=when, error=error[:300] or None))

    def _log(self, entry: dict) -> None:
        path = self.state_path.parent / "sent.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def sent_log(self, limit: int = 200) -> list[dict]:
        path = self.state_path.parent / "sent.jsonl"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError:
            return []
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        return entries[::-1]

    def _scheduled_folder(self) -> Path:
        return self.state_path.parent / "scheduled"

    def scheduled(self) -> list[dict]:
        found = []
        for path in sorted(self._scheduled_folder().glob("*.json")) if self._scheduled_folder().exists() else []:
            try:
                form = json.loads(path.read_text(encoding="utf-8"))
                found.append({"ref": form["ref"], "to": form["to"], "subject": form["subject"], "at": form["at"],
                              "why": form.get("why", ""), "preview": form["text"][:300]})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(found, key=lambda f: f["at"])

    def send_mail(self, form: dict) -> bool:
        """One send-mail form: sent now, or kept for its time. False when it must wait (mail not set up yet)."""
        ref, subject = form["ref"], form["subject"] or "From Blu"
        at = form.get("at") or ""
        if at and at > dhaka_now().strftime("%Y-%m-%d %H:%M"):
            folder = self._scheduled_folder()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{re.sub(r'[^A-Za-z0-9-]', '_', ref)}.json").write_text(json.dumps(form, ensure_ascii=False))
            self._result(ref, True, "scheduled", form["to"], subject, at)
            audit.log("blu-reach", "a mail scheduled", ref=ref, at=at)
            return True
        mail = self.channels.get("mail")
        to, unknown = self.resolve(form["to"])
        cc, _ = self.resolve(form.get("cc") or [])
        when = dhaka_now().strftime("%Y-%m-%d %H:%M")
        entry = {"ref": ref, "to": to, "cc": cc, "subject": subject, "when": when, "why": form.get("why", ""),
                 "meeting": form.get("meeting", ""), "preview": form["text"][:500]}
        if mail is None:
            error = "Blu's mail isn't connected (Settings › Accounts)" if self.mail_state == "not-set-up" \
                else f"Blu's mail can't sign in ({self.mail_state})"
        elif unknown:
            error = "no address for " + ", ".join(unknown) + " (Settings › Accounts › People)"
        elif not to:
            error = "no one to send it to"
        else:
            try:
                entry["id"] = mail.send(to, subject, form["text"], cc)
                entry["ok"] = True
                self._log(entry)
                self._result(ref, True, "sent", to, subject, when)
                audit.log("blu-reach", "sent a mail", ref=ref, to=len(to), why=form.get("why", ""))
                return True
            except Exception as error_raised:
                error = words(error_raised) or type(error_raised).__name__
        entry.update(ok=False, error=error, to=to or form["to"])
        self._log(entry)
        self._result(ref, False, "failed", unknown or to or form["to"], subject, when, error)
        audit.log("blu-reach", "a mail could not be sent", ref=ref, error=error[:200])
        return True

    def send_due(self) -> None:
        now = dhaka_now().strftime("%Y-%m-%d %H:%M")
        folder = self._scheduled_folder()
        for path in sorted(folder.glob("*.json")) if folder.exists() else []:
            try:
                form = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                path.unlink(missing_ok=True)
                continue
            if form.get("at", "") <= now:
                path.unlink(missing_ok=True)
                form["at"] = ""
                self.send_mail(form)

    def cancel(self, ref: str) -> bool:
        for path in self._scheduled_folder().glob("*.json") if self._scheduled_folder().exists() else []:
            try:
                form = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if form.get("ref") == ref:
                path.unlink(missing_ok=True)
                self._result(ref, False, "cancelled", form["to"], form["subject"], form["at"])
                self._log({"ref": ref, "to": form["to"], "subject": form["subject"], "when": form["at"],
                           "why": form.get("why", ""), "ok": False, "error": "cancelled by the admin",
                           "preview": form["text"][:500]})
                audit.log("blu-reach", "a scheduled mail cancelled", ref=ref)
                return True
        return False

    def hand_over(self, message: dict) -> dict:
        self._count += 1
        ref = f"{message['channel'][:2]}-{time.strftime('%Y%m%d%H%M%S')}-{self._count}"
        text, notes = rules.clean(message.get("text", ""), limit=4000)
        text, passcode = take_passcode(text)
        subject, _ = rules.clean(message.get("subject", ""), limit=300)
        if passcode:
            reply = self._ask({"op": "put", "name": f"meeting-passcode:{ref}", "value": passcode, "reader": ""})
            if not reply.get("ok"):
                notes.append("the passcode could not be kept in the vault")
                passcode = ""
        form = forms.make("admin-message", channel=message["channel"], text=text.strip(), subject=subject.strip(),
                          received=message.get("received", ""), ref=ref, passcode=bool(passcode), notes=notes[:10])
        forms.write(paths.room("in") / "reach" / f"{time.time_ns()}.json", form)
        audit.log("blu-reach", "a message from the admin", channel=message["channel"], ref=ref, passcode=bool(passcode))
        return form

    def send_answers(self) -> None:
        folder = paths.room("out") / "reach"
        for path in sorted(folder.glob("*.json")) if folder.exists() else []:
            try:
                answer = forms.read(path)
            except (forms.FormError, ValueError, OSError):
                path.unlink(missing_ok=True)
                continue
            if answer["form"] == "send-mail":
                # Taken off the queue first: whatever then goes wrong, a mail is never sent twice.
                path.unlink(missing_ok=True)
                try:
                    self.send_mail(answer)
                except Exception as error:
                    audit.log("blu-reach", "a mail order failed", ref=answer.get("ref", ""), error=str(error)[:200])
                continue
            if answer["form"] != "admin-answer":
                path.unlink(missing_ok=True)
                continue
            channel = self.channels.get(answer["channel"])
            if channel is None:
                continue                            # that channel is not set up (yet): the answer waits
            try:
                channel.answer(answer["text"], answer.get("subject") or "Blu")
                audit.log("blu-reach", "answered the admin", channel=answer["channel"], ref=answer.get("ref", ""))
            except Exception as error:
                audit.log("blu-reach", "an answer could not be sent", channel=answer["channel"], error=str(error)[:200])
                continue
            path.unlink(missing_ok=True)

    # --- the shell, for WhatsApp ----------------------------------------------------------------------------------

    def request(self, request: dict, caller: str) -> dict:
        """One request on the messenger's socket. Only the shell's own account is answered."""
        if caller != shell_account():
            return {"ok": False, "error": "not-allowed"}
        op = request.get("op")
        if op == "mail-status":
            with self.lock:
                mail = self.channels.get("mail")
                return {"ok": True, "state": getattr(self, "mail_state", "not-set-up"),
                        "address": mail.address if mail is not None else "",
                        "sent": self.sent_log(int(request.get("limit", 100))), "scheduled": self.scheduled()}
        if op == "mail-cancel":
            with self.lock:
                return {"ok": self.cancel(str(request.get("ref", "")))}
        with self.lock:
            channel = self.channels.get("whatsapp")
            if op not in ("whatsapp-in", "whatsapp-out", "whatsapp-sent"):
                return {"ok": False, "error": "unknown"}
            if channel is None:
                return {"ok": False, "error": "not-set-up"}      # no WhatsApp in Settings › Accounts (or vault locked)
            if op == "whatsapp-in":
                if digits(request.get("from")) != channel.admin:
                    audit.log("blu-reach", "WhatsApp: a chat that is not the admin's was refused")
                    return {"ok": False, "error": "not-the-admin"}
                taken = channel.take(str(request.get("from")), request.get("messages") or [])
                self._save()
                if taken:
                    self.wake.set()
                return {"ok": True, "taken": taken}
            if op == "whatsapp-out":
                return {"ok": True, "answers": channel.waiting()}
            done = channel.sent(request.get("refs") or [])
            self._save()
            if done:
                audit.log("blu-reach", "answered the admin", channel="whatsapp", count=done)
            return {"ok": True, "sent": done}

    def listen(self, path: Path | None = None):
        """The messenger's socket, for the shell (WhatsApp)."""
        self.server = wire.serve(path or paths.socket("reach"), wire.answer_each(self.request), mode=0o660)
        return self.server


def main() -> None:
    messenger = Messenger()
    messenger.listen()
    while True:
        try:
            messenger.look()
        except Exception as error:
            audit.log("blu-reach", "round failed", error=str(error)[:300])
        messenger.wake.wait(POLL_S)
        messenger.wake.clear()


if __name__ == "__main__":
    main()
