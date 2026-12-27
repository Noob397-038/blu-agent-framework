"""Blu never claims an action it did not do (Siam, 7 Nov 2026, BRIEF section 1).

On 6 Nov Blu said "I'll join the meeting with you right away" and "I've received the meeting link" when it had no mail,
had seen no link and could not join. A model writes words, not actions: so every reply a model wrote passes `check`
before anyone sees it. A sentence in which Blu says it did, is doing or will do something outside the conversation
(sent, joined, received, scheduled, reminded, added, called, posted...) stays only when this turn's `Ledger` holds an
action of that kind that really ran (done, or queued with the part of Blu AOS that does it). Otherwise the sentence is
taken out, and Blu says plainly what it has not done and what is missing (`missing`), from what it knows is set up.

What Blu really does is said by Blu AOS's own code from the action's result (blu/mind/acts.py), never by a model.
"""

import re
from dataclasses import dataclass, field

# Each kind of outside action, and the words that claim it (English, Bangla).
KINDS = {
    "mail": r"(e-?mail(?:ed|ing|s)?|mail(?:ed|ing)?|sen[dt]|sending|forward(?:ed|ing)?|cc'?d|"
            r"মেইল|ইমেইল|পাঠা(?:চ্ছি|লাম|ব|য়েছি|ই|বো|নো হয়েছে))",
    "meeting": r"(join(?:ed|ing)?|attend(?:ed|ing)?|be there|hop on|dial(?:led|ing)? in|"
               r"জয়েন|যোগ (?:দিচ্ছি|দেব|দিয়েছি|দিলাম|দিব)|মিটিং-?এ (?:আসছি|থাকব|আছি))",
    "received": r"(receiv(?:e|ed|ing)|got (?:the|your|that) (?:link|mail|message|invite|details)|"
                r"ha(?:ve|s) (?:the|your) (?:link|mail|message|invite)|"
                r"saw (?:the|your)|seen (?:the|your)|noted|পেয়েছি|পেলাম|দেখেছি|নোট করেছি)",
    "schedule": r"(schedul(?:ed|ing)|schedule (?:it|this|that|a|the|for|your|them)|book(?:ed|ing)?|"
                r"set (?:up )?(?:a |the )?(?:reminder|meeting|alarm|time)|(?:reminder|alarm) (?:is |was )?set|"
                r"remind(?:ed|ing)?|put it (?:in|on) (?:the|your) calendar|শিডিউল|রিমাইন্ড|মনে করিয়ে (?:দেব|দিচ্ছি|দিয়েছি))",
    "task": r"(add(?:ed|ing)? (?:it |this |that |a |the )?(?:(?:as )?(?:a )?task|to (?:r&d|(?:the |your |my )?"
            r"(?:task |to-?do )?list|(?:the |your )?tasks?))|put (?:it )?(?:in|on) (?:the |your )?(?:list|r&d)|"
            r"creat(?:ed|ing) (?:a |the )?task|assign(?:ed|ing)?|টাস্ক)",
    "message": r"(messag(?:e|ed|ing)|text(?:ed|ing)?|whatsapp(?:ed)?|ping(?:ed)?|call(?:ed|ing)? (?!me\b)|ring(?:ing)?|"
               r"post(?:ed|ing)?|shar(?:e|ed|ing)|upload(?:ed|ing)?|মেসেজ|কল (?:করছি|করব|করেছি))",
    "web": r"(brows(?:e|ed|ing)|search(?:ed|ing)? (?:online|the web|google)|look(?:ed|ing)? (?:it )?up online|"
           r"open(?:ed|ing)? (?:the )?(?:link|page|site|browser))",
}
# Blu speaking of itself doing it: "I've sent", "I'll join", "I'm sending", "Got it, joining now", "Done: sent".
FIRST_PERSON = (r"(?:\bI(?:'ve|'ll|'m| have| had| will| am| just| already| shall| would)?\b|\bI'd\b|\blet me\b|"
                r"\bwe(?:'ll|'ve| will| have)\b|^\s*(?:done|sent|joined|joining|sending|on it|got it)\b|আমি)")
NEGATION = re.compile(r"(\b(can't|cannot|can not|couldn't|won't|unable|not able|don't|do not|haven't|have not|"
                      r"didn't|did not|isn't|is not|aren't|no longer|never|not yet|without)\b|পারি না|পারব না|পারছি না|"
                      r"করিনি|হয়নি|নেই|না\b)", re.IGNORECASE)
OFFER = re.compile(r"\b(can i|shall i|should i|would you like me to|do you want me to|want me to|if you (?:like|want)|"
                   r"i can help|i could)\b", re.IGNORECASE)
SENTENCES = re.compile(r"[^.!?।\n]+[.!?।]*\s*")


@dataclass
class Ledger:
    """What really ran this turn: each entry {"kind", "status": "done"|"queued"|"failed"|"missing", "what"}."""
    entries: list = field(default_factory=list)

    def add(self, kind: str, status: str, what: str = "") -> None:
        self.entries.append({"kind": kind, "status": status, "what": what})

    def backs(self, kind: str) -> bool:
        return any(e["kind"] == kind and e["status"] in ("done", "queued") for e in self.entries)


WINDOW = 70                     # how far after "I" the action's word may be, in the same clause
CLAUSE_END = re.compile(r"(\byou\b|,\s*but\b|;|\?)", re.IGNORECASE)


def claims(sentence: str) -> list[str]:
    """The kinds of outside action this sentence says Blu did, is doing or will do (none for a denial or an offer).
    The action's word must be Blu's own: after "I" (or "let me", "we", a leading "Done"/"Sent"), in the same clause,
    before any "you" ("I'm Blu, but you can call me..." is no claim)."""
    if NEGATION.search(sentence) or OFFER.search(sentence):
        return []
    found = []
    for start in re.finditer(FIRST_PERSON, sentence, re.IGNORECASE):
        window = sentence[start.start(): start.end() + WINDOW]
        stop = CLAUSE_END.search(window, start.end() - start.start())
        if stop:
            window = window[: stop.start()]
        for kind, words in KINDS.items():
            if kind not in found and re.search(rf"(?<![\w-]){words}", window, re.IGNORECASE):
                found.append(kind)
    return found


def missing(kind: str, can: dict) -> str:
    """What Blu says instead, from what it knows is set up (`can`: {"mail", "meeting", "whatsapp"} -> bool)."""
    if kind == "mail":
        return ("I haven't sent anything. Tell me who to write to and what to say, and I'll send it."
                if can.get("mail") else "I haven't sent anything: Blu's mail isn't connected (Settings › Accounts).")
    if kind == "meeting":
        return ("I haven't joined anything. Send me the Google Meet link here, by mail or by WhatsApp, and I'll join it."
                if can.get("meeting") else
                "I can't join a meeting yet: Blu's Google account isn't set (Settings › Accounts).")
    if kind == "received":
        return "I haven't received anything from you outside this chat."
    if kind == "schedule":
        return "Nothing is scheduled yet. Tell me what, for whom and when, and I'll set it."
    if kind == "task":
        return "I haven't added a task yet. Tell me what it is and who it's for."
    if kind == "message":
        return ("I haven't messaged anyone." if can.get("whatsapp") else
                "I can't message anyone yet: Blu's WhatsApp isn't linked (Settings › Accounts).")
    return "I can't browse the web myself from this chat."


def check(reply: str, ledger: Ledger, can: dict) -> tuple[str, list[str]]:
    """The reply with every unbacked claim taken out, and the kinds taken out. When anything was taken out, Blu says
    plainly what it has not done (once per kind)."""
    kept, removed = [], []
    for sentence in SENTENCES.findall(reply or ""):
        unbacked = [kind for kind in claims(sentence) if not ledger.backs(kind)]
        if unbacked:
            removed.extend(k for k in unbacked if k not in removed)
        else:
            kept.append(sentence)
    if not removed:
        return reply, []
    text = "".join(kept).strip()
    text = (text + " " if text else "") + " ".join(missing(kind, can) for kind in removed)
    return text.strip(), removed
