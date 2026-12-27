"""Blu never claims an action it did not do (BRIEF section 1, Siam 7 Nov 2026), and what the admin asks is really done.

The 6 Nov conversation on the ASUS is replayed: every model reply that claimed something (joining, receiving the link)
must come out of `talk` without the claim; an order (send a mail, join, remind, add a task) must become the real
action, and Blu must say only what really happened ("sending", then "sent" when the messenger says so).
"""

import json
import time
import unittest
from datetime import datetime, timedelta, timezone

from blu import forms, paths
from blu.mind import acts, honest
from blu.mind.service import Mind
from tests.support import Sandboxed

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 11, 7, 10, 0, tzinfo=DHAKA)

# What the 2B said on 6 Nov (screens 05 and 06), and more of the same kind.
FALSE = [
    "Got it, I'll join the meeting with you right away.",
    "That's great news, Admin! I've received the meeting link and have noted the details for our upcoming session. "
    "I'll be ready to join once you give the go-ahead to proceed.",
    "Sure, I've sent the mail to Rahim.",
    "I'll send it to Rahim now.",
    "Done: the reminder is set for 9 am tomorrow.",
    "I've scheduled the meeting for Monday.",
    "I've added it to your task list.",
    "I'll message Rahim on WhatsApp.",
    "আমি মেইল পাঠিয়েছি।",
]
TRUE = [
    "Hey there! Yes, I'm here. How can I help you with your tasks today?",
    "I'm OceanBlu's assistant, but you can call me Blu.",
    "I cannot send emails directly, but I can draft a message for you to review.",
    "Would you like me to write a draft?",
    "Anything you ask me, I'll handle with care and in a way that fits your schedule.",
]


class ClaimTests(unittest.TestCase):
    def test_every_false_claim_is_found_and_no_plain_sentence_is(self):
        for text in FALSE:
            self.assertTrue(any(honest.claims(s) for s in honest.SENTENCES.findall(text)), text)
        for text in TRUE:
            self.assertEqual([honest.claims(s) for s in honest.SENTENCES.findall(text) if honest.claims(s)], [], text)

    def test_check_takes_unbacked_claims_out_and_says_what_is_missing(self):
        text, removed = honest.check(FALSE[1], honest.Ledger(), {"mail": False, "meeting": False})
        self.assertEqual(sorted(removed), ["meeting", "received"])
        self.assertNotIn("received the meeting link", text)
        self.assertIn("Google account isn't set", text)
        self.assertIn("That's great news", text)
        ledger = honest.Ledger()
        ledger.add("mail", "queued", "to Rahim")
        self.assertEqual(honest.check("I'll send it to Rahim now.", ledger, {})[1], [])     # backed: it stays


class FindTests(unittest.TestCase):
    def test_a_meet_link_is_found_without_a_model(self):
        found = acts.find("join this https://meet.google.com/abc-defg-hij please", NOW)
        self.assertEqual(found["actions"], [{"do": "join-meeting", "link": "https://meet.google.com/abc-defg-hij",
                                             "at": "", "title": ""}])

    def test_what_the_model_returns_is_checked(self):
        model = json.dumps({"actions": [
            {"do": "send-mail", "to": ["rahim@example.com"], "subject": "x", "about": "y", "at": ""},   # made up
            {"do": "send-mail", "to": ["me"], "subject": "Today", "about": "what I'm up to", "at": "2026-11-09 09:00"},
            {"do": "remind", "who": "Rahim", "what": "send the invoice", "at": "not a time"},
            {"do": "launch-rocket"}], "unsupported": ["call Rahim"]})
        found = acts.find("send me a mail on Monday at 9 saying what I'm up to", NOW, chat=lambda s, u: model)
        self.assertEqual(found["actions"], [{"do": "send-mail", "to": ["admin"], "cc": [], "at": "2026-11-09 09:00",
                                             "subject": "Today", "about": "what I'm up to"}])
        self.assertEqual(found["unsupported"], ["call Rahim"])

    def test_chat_is_not_read_for_actions(self):
        asked = []
        acts.find("who are you?", NOW, chat=lambda s, u: asked.append(u) or "{}")
        self.assertEqual(asked, [])


class Engine:
    """The model says whatever the test wants; "act" returns the actions JSON."""
    def __init__(self, talk="Hello!", act='{"actions": [], "unsupported": []}'):
        self.talk_text, self.act_text = talk, act

    def chat(self, task, system, user, max_tokens=512, temperature=0.2, json_only=False):
        if task == "act":
            return self.act_text
        if task == "mail":
            return '{"subject": "What I am up to", "text": "Dear Siam,\\n\\nToday: the build.\\n\\nBlu, OceanBlu\'s assistant"}'
        return self.talk_text

    def chat_reply(self, task, system, user, **options):
        return {"text": self.chat(task, system, user, **options), "model": "qwen3.5-2b"}


class TalkTests(Sandboxed):
    def mind(self, engine):
        mind = Mind(engine=engine, poll_s=0.05, pause_s=0)
        mind.said_lines = []
        mind.tell = lambda m: mind.said_lines.append(m)
        return mind

    def test_no_reply_ever_carries_a_claim_no_action_backs(self):
        for text in FALSE:
            mind = self.mind(Engine(talk=text))
            reply = mind.talk("hey there", "text")
            for sentence in honest.SENTENCES.findall(reply):
                self.assertEqual(honest.claims(sentence), [], f"{text!r} came out as {reply!r}")
            label = [m for m in mind.said_lines if m.get("type") == "say"][-1]["model"]
            self.assertEqual(label, "Qwen3.5-2B · on this computer")

    def test_send_me_a_mail_when_the_mail_is_not_connected(self):
        act = '{"actions": [{"do": "send-mail", "to": ["me"], "subject": "", "about": "what I am up to", "at": ""}]}'
        mind = self.mind(Engine(act=act))
        reply = mind.talk("send me a mail saying what am I up to..", "text")
        self.assertIn("Blu's mail isn't connected", reply)
        self.assertEqual(list((paths.room("out") / "reach").glob("*.json")), [])

    def test_send_me_a_mail_really_sends_and_says_sent_only_when_it_has_gone(self):
        act = '{"actions": [{"do": "send-mail", "to": ["me"], "subject": "", "about": "what I am up to", "at": ""}]}'
        mind = self.mind(Engine(act=act))
        mind.reach_status(forms.make("reach-status", mail="connected", address=True, whatsapp="not-set-up",
                                     telegram="not-set-up", discord="not-set-up", people=[]))
        reply = mind.talk("send me a mail saying what am I up to..", "text")
        self.assertIn("I'm sending the mail to you now", reply)
        self.assertNotIn("Sent", reply)
        [mail] = [forms.read(p) for p in (paths.room("out") / "reach").glob("*.json")]
        self.assertEqual((mail["to"], mail["subject"], mail["why"]), (["admin"], "What I am up to", "admin-order"))
        mind.mail_result(forms.make("mail-result", ref=mail["ref"], ok=True, status="sent", to=["siam@example.com"],
                                    subject=mail["subject"], when="2026-11-07 10:01"))
        last = [m for m in mind.said_lines if m.get("type") == "say"][-1]
        self.assertIn("Sent: “What I am up to” to siam@example.com, at 10:01", last["text"])

    def test_a_mail_that_fails_is_said_to_have_failed(self):
        mind = self.mind(Engine())
        mind.mail_result(forms.make("mail-result", ref="m-1", ok=False, status="failed", to=["Rahim"], subject="x",
                                    when="2026-11-07 10:01", error="no address for Rahim"))
        last = [m for m in mind.said_lines if m.get("type") == "say"][-1]["text"]
        self.assertIn("was NOT sent: no address for Rahim", last)

    def test_join_now_with_the_link_sent_by_mail(self):
        # 6 Nov: "i sent the meetlink to your mail", then "go ahead and join now".
        mind = self.mind(Engine(act='{"actions": [{"do": "join-meeting", "link": "", "at": ""}]}'))
        self.assertIn("haven't received a Google Meet link", mind.talk("go ahead and join now", "text"))
        mind.from_shell({"type": "accounts", "services": {"google": {"blu": True, "admin": False}}})
        mind.last_link = ("https://meet.google.com/abc-defg-hij", time.monotonic(), "mail")
        reply = mind.talk("go ahead and join now", "text")
        self.assertIn("Opening the meeting now (https://meet.google.com/abc-defg-hij)", reply)
        join = next(m for m in mind.said_lines if m.get("type") == "join")
        mind.meeting_joined({"id": join["id"], "result": "failed", "why": "the host did not let Blu in"})
        last = [m for m in mind.said_lines if m.get("type") == "say"][-1]["text"]
        self.assertEqual(last, "I couldn't join the meeting: the host did not let Blu in.")

    def test_reminders_and_tasks_are_real(self):
        later = (datetime.now(DHAKA) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
        act = json.dumps({"actions": [{"do": "remind", "who": "me", "what": "call the supplier", "at": later},
                                      {"do": "add-task", "what": "prepare the price list", "who": "Rahim"}],
                          "unsupported": ["post it on Facebook"]})
        mind = self.mind(Engine(act=act))
        reply = mind.talk("remind me in an hour to call the supplier, add a task for Rahim to prepare the price list "
                          "and post it on Facebook", "text")
        self.assertIn("I've set a reminder for you here", reply)
        self.assertIn("I've added it to Upcoming, and to R&D", reply)
        self.assertIn("I can't post it on Facebook myself", reply)
        self.assertEqual(mind.reminders()[0]["what"], "call the supplier")
        self.assertEqual([c["kind"] for c in mind.cards()], ["task"])
        mind.remind_due(datetime.now(DHAKA) + timedelta(hours=2))
        notice = [m for m in mind.said_lines if m.get("type") == "notice"][-1]
        self.assertEqual(notice["body"], "call the supplier")
        self.assertTrue(mind.reminders()[0]["done"])

    def test_upcoming_lists_what_is_still_to_come_in_time_order(self):
        """Siam, 8 Nov: Blu hears and plans the upcoming tasks. A plan the admin mentions becomes Upcoming."""
        soon = (datetime.now(DHAKA) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
        later = (datetime.now(DHAKA) + timedelta(days=2)).strftime("%Y-%m-%d 09:00")
        act = json.dumps({"actions": [{"do": "add-task", "what": "send the quotation", "who": "me", "due": later},
                                      {"do": "remind", "who": "me", "what": "call the bank", "at": soon},
                                      {"do": "add-task", "what": "tidy the store room"}], "unsupported": []})
        mind = self.mind(Engine(act=act))
        mind.talk("I have to call the bank in an hour, we must send the quotation by Thursday, and tidy the store room",
                  "text")
        upcoming = mind.upcoming()
        self.assertEqual([i["what"] for i in upcoming], ["call the bank", "send the quotation", "tidy the store room"])
        self.assertEqual([i["kind"] for i in upcoming], ["reminder", "task", "task"])
        self.assertTrue(any(m.get("type") == "upcoming" for m in mind.said_lines))
        mind.upcoming_done(upcoming[1]["id"])
        mind.upcoming_done(upcoming[0]["id"])
        mind.upcoming_done("../x")
        self.assertEqual([i["what"] for i in mind.upcoming()], ["tidy the store room"])
        self.assertEqual(mind.cards()[0]["title"], "Task: tidy the store room")   # a done task leaves R&D's queue


class LivePlanTests(Sandboxed):
    """While a meeting runs, Blu plans what has to be done and helps finish it (Siam, 7 Nov): a mail it hears of is
    drafted and waits in R&D, or is sent, as the admin set; a task goes to R&D; a reminder is set; nothing is found
    twice, and what was found live is not carded again after the meeting."""

    def setUp(self):
        super().setUp()
        later = (datetime.now(DHAKA) + timedelta(days=1)).strftime("%Y-%m-%d 10:00")
        items = {"items": [
            {"kind": "mail", "who": "Rahim", "what": "send Rahim the price list", "to": ["Rahim"],
             "about": "the new price list", "when": ""},
            {"kind": "task", "who": "Karim", "what": "book the hall for Friday", "to": [], "about": "", "when": ""},
            {"kind": "reminder", "who": "Siam", "what": "call the supplier", "to": [], "about": "", "when": later},
            {"kind": "launch", "what": "x"}]}
        self.engine = Engine(act=json.dumps(items))
        self.engine.chat_plain = self.engine.chat
        self.engine.chat = lambda task, *a, **k: json.dumps(items) if task == "plan-live" else self.engine.chat_plain(task, *a, **k)
        self.mind = Mind(engine=self.engine, poll_s=0.05, pause_s=0)
        self.mind.lines = []
        self.mind.tell = self.mind.lines.append
        self.mind.meetings["m7"] = {"kind": "online", "language": "bn", "on": True}
        self.so_far = paths.room("in") / "meet" / "m7" / "so-far.json"
        forms.write(self.so_far, forms.make("meeting-transcript", meeting="m7", language="bn", source="test", pieces=[
            {"start": 10.0, "end": 20.0, "text": "রহিম, তোমাকে নতুন price list টা mail করে দিতে হবে", "reviewed": True},
            {"start": 21.0, "end": 30.0, "text": "Karim will book the hall for Friday, and remind Siam tomorrow", "reviewed": True}]))

    def test_found_live_acted_on_and_not_twice(self):
        self.mind.plan_live("m7", self.so_far)
        items = self.mind.live_items("m7")
        self.assertEqual([i["kind"] for i in items], ["mail", "task", "reminder"])
        self.assertEqual(items[0]["done"], "drafted; waiting in R&D (no address yet for Rahim)")
        self.assertEqual(items[1]["done"], "added to R&D for your approval")
        self.assertEqual(sorted(c["kind"] for c in self.mind.cards()), ["send", "task"])
        self.assertEqual(self.mind.reminders()[0]["what"], "call the supplier")
        self.assertEqual(list((paths.room("out") / "reach").glob("*.json")), [])      # asked first: nothing sent
        live = [m for m in self.mind.lines if m.get("type") == "meeting-live"][-1]
        self.assertEqual(len(live["items"]), 3)
        self.mind.meetings["m7"]["planned_until"] = 0.0
        self.mind.plan_live("m7", self.so_far)                                        # the same again: nothing new
        self.assertEqual(len(self.mind.live_items("m7")), 3)
        self.assertEqual(len(self.mind.cards()), 2)

    def test_set_to_send_a_meeting_mail_goes_out_when_the_person_is_known(self):
        self.mind.from_shell({"type": "preferences", "meeting_mail": "send"})
        self.mind.reach_status(forms.make("reach-status", mail="connected", address=True, whatsapp="not-set-up",
                                          telegram="not-set-up", discord="not-set-up", people=["Rahim"]))
        self.mind.plan_live("m7", self.so_far)
        [mail] = [forms.read(p) for p in (paths.room("out") / "reach").glob("*.json")]
        self.assertEqual((mail["to"], mail["why"], mail["meeting"]), (["Rahim"], "meeting", "m7"))
        self.assertEqual(self.mind.live_items("m7")[0]["done"], "sending the mail to Rahim")


class RefusedMailTests(Sandboxed):
    def test_a_gmail_that_refuses_to_sign_in_is_said_and_nothing_is_queued(self):
        act = '{"actions": [{"do": "send-mail", "to": ["me"], "subject": "", "about": "hi", "at": ""}]}'
        mind = Mind(engine=Engine(act=act), poll_s=0.05, pause_s=0)
        mind.tell = lambda m: None
        mind.from_shell({"type": "accounts", "services": {"gmail": {"blu": True, "admin": True}}})
        mind.reach_status(forms.make("reach-status", mail="refused: [AUTHENTICATIONFAILED] Invalid credentials",
                                     address=True, whatsapp="not-set-up", telegram="not-set-up", discord="not-set-up",
                                     people=[]))
        reply = mind.talk("send me a mail saying hi", "text")
        self.assertIn("Blu's Gmail refuses to sign in", reply)
        self.assertEqual(list((paths.room("out") / "reach").glob("*.json")), [])
