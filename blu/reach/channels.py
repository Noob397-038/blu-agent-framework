"""The admin's channels to Blu: each reads only what the admin sent Blu, and answers the admin only.

    Mail       Blu's Gmail over IMAP (an app password): unread mail from the admin's address whose sender the receiving
               server proved (Authentication-Results: DKIM or SPF pass for the admin's domain, and DMARC not failed); a
               forged "From" is dropped. Answers go out over SMTP, to the admin's address only.
    Telegram   Blu's bot (its token): private messages from the admin's username; the admin's numeric id is fixed on
               the first one, so a username taken over later is not the admin. Answers: sendMessage to that chat.
    Discord    Blu's bot (its token): the direct-message channel with the admin's user id, read through the REST API.
               Answers: a message in that channel.
    WhatsApp   Blu's number, linked as a device on Blu AOS (WhatsApp Web, which the shell keeps open in a profile of its
               own: bluaos-layer bluaos/whatsapppage.py). There is no API to ask: the shell opens the admin's chat and
               no other, and hands each new message in it to the messenger on the messenger's socket (`whatsapp-in`,
               blu/reach/service.py; the shell's account only). Only a chat with the admin's number is taken. Answers
               wait here until the shell takes them (`whatsapp-out`) and says they were sent (`whatsapp-sent`).

Each `poll()` returns new messages as {"channel", "text", "subject", "received", "id"}; anything not from the admin is
left alone and never returned.
"""

import email
import email.policy
import time
import imaplib
import json
import re
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from email.utils import parseaddr

TIMEOUT_S = 40


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# --- mail ---------------------------------------------------------------------------------------------------------

def proven_sender(message, admin: str) -> bool:
    """Whether the receiving server proved this mail came from the admin's domain (and its From is the admin)."""
    sender = parseaddr(str(message.get("From", "")))[1].lower()
    if sender != admin.lower():
        return False
    domain = admin.lower().rpartition("@")[2]
    results = " ".join(str(h) for h in message.get_all("Authentication-Results", []) or []).lower()
    if not results or "dmarc=fail" in results:
        return False
    dkim = re.search(rf"dkim=pass[^;]*header\.(?:d|i)=@?(?:[a-z0-9.-]*\.)?{re.escape(domain)}\b", results)
    spf = re.search(rf"spf=pass[^;]*smtp\.mailfrom=[^;\s]*@?(?:[a-z0-9.-]*\.)?{re.escape(domain)}\b", results)
    return bool(dkim or spf)


def plain_text(message) -> str:
    part = message.get_body(preferencelist=("plain", "html")) if hasattr(message, "get_body") else None
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    return text


class Mail:
    channel = "mail"

    def __init__(self, address: str, password: str, admin: str, host: str = "imap.gmail.com",
                 smtp_host: str = "smtp.gmail.com", imap=None, smtp=None):
        self.address, self.password, self.admin = address, password, admin
        self.host, self.smtp_host = host, smtp_host
        self._imap = imap or (lambda host: imaplib.IMAP4_SSL(host, ssl_context=ssl.create_default_context(),
                                                             timeout=TIMEOUT_S))
        self._smtp = smtp or (lambda host: smtplib.SMTP_SSL(host, 465, context=ssl.create_default_context(),
                                                            timeout=TIMEOUT_S))

    def check(self) -> None:
        """Signs in and out (IMAP): raises what Gmail said when the address or the app password is not right."""
        box = self._imap(self.host)
        try:
            box.login(self.address, self.password)
        finally:
            try:
                box.logout()
            except Exception:
                pass

    def send(self, to: list[str], subject: str, text: str, cc: list[str] | None = None) -> str:
        """A mail from Blu's own address to these addresses (the admin ordered it, or approved it). Returns its
        Message-ID."""
        cc = [c for c in (cc or []) if c not in to]
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = self.address, ", ".join(to), subject[:200]
        if cc:
            mail["Cc"] = ", ".join(cc)
        mail["Message-ID"] = make_msgid(domain=self.address.rsplit("@", 1)[-1])
        mail.set_content(text)
        with self._smtp(self.smtp_host) as out:
            out.login(self.address, self.password)
            out.send_message(mail, to_addrs=list(to) + cc)
        return str(mail["Message-ID"])

    def poll(self) -> list[dict]:
        if not self.admin:
            return []                           # no admin address set: there is no one whose orders to read
        found = []
        box = self._imap(self.host)
        try:
            box.login(self.address, self.password)
            box.select("INBOX")
            status, data = box.search(None, "UNSEEN", "FROM", f'"{self.admin}"')
            for number in (data[0].split() if status == "OK" and data and data[0] else [])[:20]:
                status, parts = box.fetch(number, "(RFC822)")
                raw = next((p[1] for p in parts if isinstance(p, tuple)), b"") if status == "OK" else b""
                box.store(number, "+FLAGS", "\\Seen")
                message = email.message_from_bytes(raw, policy=email.policy.default)
                if not proven_sender(message, self.admin):
                    continue                    # a forged "From": not the admin's
                found.append({"channel": self.channel, "text": plain_text(message)[:4000],
                              "subject": str(message.get("Subject", ""))[:300], "received": now(),
                              "id": str(message.get("Message-ID", number.decode()))[:200]})
        finally:
            try:
                box.logout()
            except Exception:
                pass
        return found

    def answer(self, text: str, subject: str = "Blu") -> None:
        if not self.admin:
            raise OSError("the admin's mail address is not set (Settings › Accounts)")
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = self.address, self.admin, subject[:200]
        mail.set_content(text)
        with self._smtp(self.smtp_host) as out:
            out.login(self.address, self.password)
            out.send_message(mail, to_addrs=[self.admin])


# --- Telegram and Discord (HTTPS APIs) ----------------------------------------------------------------------------

def _json(request: urllib.request.Request) -> dict:
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as reply:
        return json.loads(reply.read() or b"{}")


class Telegram:
    channel = "telegram"

    def __init__(self, token: str, admin: str, state: dict, api: str = "https://api.telegram.org"):
        self.token, self.admin = token, admin.lstrip("@").lower()
        self.state = state                     # {"offset": n, "admin_id": n, "chat": n}: kept by the service
        self.api = api.rstrip("/")

    def _url(self, method: str, **query) -> str:
        return f"{self.api}/bot{self.token}/{method}" + ("?" + urllib.parse.urlencode(query) if query else "")

    def poll(self) -> list[dict]:
        data = _json(urllib.request.Request(self._url("getUpdates", offset=self.state.get("offset", 0), timeout=0)))
        found = []
        for update in data.get("result", []):
            self.state["offset"] = max(self.state.get("offset", 0), int(update.get("update_id", 0)) + 1)
            message = update.get("message") or {}
            sender, chat = message.get("from") or {}, message.get("chat") or {}
            if chat.get("type") != "private" or not message.get("text"):
                continue
            known = self.state.get("admin_id")
            if known is not None:
                if sender.get("id") != known:
                    continue
            elif str(sender.get("username", "")).lower() == self.admin:
                self.state["admin_id"] = sender.get("id")     # the admin is this id from now on
            else:
                continue
            self.state["chat"] = chat.get("id")
            found.append({"channel": self.channel, "text": str(message["text"])[:4000], "subject": "",
                          "received": now(), "id": f'tg-{message.get("message_id")}'})
        return found

    def answer(self, text: str, subject: str = "") -> None:
        if self.state.get("chat") is None:
            return
        body = json.dumps({"chat_id": self.state["chat"], "text": text[:4000]}).encode()
        _json(urllib.request.Request(self._url("sendMessage"), data=body, headers={"Content-Type": "application/json"}))


class Discord:
    channel = "discord"

    def __init__(self, token: str, admin_id: str, state: dict, api: str = "https://discord.com/api/v10"):
        self.token, self.admin_id, self.state, self.api = token, str(admin_id), state, api.rstrip("/")

    def _request(self, path: str, body: dict | None = None) -> dict | list:
        headers = {"Authorization": f"Bot {self.token}", "User-Agent": "Blu (OceanBlu, 1)",
                   "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        return _json(urllib.request.Request(self.api + path, data=data, headers=headers))

    def _channel(self) -> str:
        if not self.state.get("channel"):
            self.state["channel"] = str(self._request("/users/@me/channels", {"recipient_id": self.admin_id})["id"])
        return self.state["channel"]

    def poll(self) -> list[dict]:
        channel = self._channel()
        after = self.state.get("after")
        messages = self._request(f"/channels/{channel}/messages?limit=20" + (f"&after={after}" if after else ""))
        found = []
        for message in sorted(messages if isinstance(messages, list) else [], key=lambda m: int(m.get("id", 0))):
            self.state["after"] = message.get("id")
            if str((message.get("author") or {}).get("id")) != self.admin_id or not message.get("content"):
                continue
            if after is None:
                continue                       # the first look only finds where "new" starts
            found.append({"channel": self.channel, "text": str(message["content"])[:4000], "subject": "",
                          "received": now(), "id": f'dc-{message.get("id")}'})
        if after is None and not messages:
            self.state["after"] = "0"
        return found

    def answer(self, text: str, subject: str = "") -> None:
        self._request(f"/channels/{self._channel()}/messages", {"content": text[:1900]})


# --- WhatsApp (handed over by the shell) ---------------------------------------------------------------------------

def digits(number: str) -> str:
    """A phone number as its digits only (+880 17… and 88017… are the same number)."""
    return re.sub(r"[^0-9]", "", str(number or ""))


class WhatsApp:
    channel = "whatsapp"
    KEEP_SEEN = 300                 # the last ids taken, so a message the shell hands over twice is taken once
    KEEP = 50                       # messages or answers waiting, at most (the oldest go first)

    def __init__(self, admin: str, state: dict):
        self.admin = digits(admin)
        self.state = state          # {"inbox": [...], "outbox": [...], "seen": [...]}: kept by the service

    def take(self, number: str, messages: list) -> int:
        """New messages the shell read in the chat with `number`: taken only when that is the admin's."""
        if not self.admin or digits(number) != self.admin:
            return 0
        seen = self.state.setdefault("seen", [])
        inbox = self.state.setdefault("inbox", [])
        taken = 0
        for message in messages if isinstance(messages, list) else []:
            if not isinstance(message, dict):
                continue
            ident, text = str(message.get("id", ""))[:200], str(message.get("text", ""))
            if not ident or not text.strip() or ident in seen:
                continue
            seen.append(ident)
            inbox.append({"channel": self.channel, "text": text[:4000], "subject": "", "received": now(),
                          "id": f"wa-{ident}"[:200]})
            taken += 1
        del seen[:-self.KEEP_SEEN]
        del inbox[:-self.KEEP]
        return taken

    def poll(self) -> list[dict]:
        found, self.state["inbox"] = list(self.state.get("inbox", [])), []
        return found

    def answer(self, text: str, subject: str = "") -> None:
        outbox = self.state.setdefault("outbox", [])
        outbox.append({"ref": f"wa-{time.time_ns()}", "text": text[:4000]})
        del outbox[:-self.KEEP]

    def waiting(self) -> list[dict]:
        return list(self.state.get("outbox", []))

    def sent(self, refs: list) -> int:
        done = {str(r) for r in refs} if isinstance(refs, list) else set()
        before = self.state.get("outbox", [])
        self.state["outbox"] = [a for a in before if a.get("ref") not in done]
        return len(before) - len(self.state["outbox"])
