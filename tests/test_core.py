import json
import os
import threading
import unittest

from blu import audit, forms, paths, wire
from tests.support import Sandboxed


class FormTests(Sandboxed):
    def test_make_drops_unknown_fields_and_cuts_lengths(self):
        form = forms.make("talk", text="x" * 5000, via="text", sneaky="ignore me")
        self.assertNotIn("sneaky", form)
        self.assertEqual(len(form["text"]), forms.TEXT)
        self.assertEqual(form["form"], "talk")

    def test_required_and_types_are_enforced(self):
        with self.assertRaises(forms.FormError):
            forms.make("talk", via="text")
        with self.assertRaises(forms.FormError):
            forms.make("meeting-question", meeting="m", time="soon", text="hi", direct=True)
        with self.assertRaises(forms.FormError):
            forms.make("no-such-form", text="x")

    def test_write_and_read_round_trip(self):
        path = paths.room("in") / "talk" / "1.json"
        forms.write(path, forms.make("talk", text="hello", via="voice"))
        self.assertEqual(forms.read(path)["text"], "hello")


class WireTests(Sandboxed):
    def test_request_reply_knows_the_caller_from_the_socket(self):
        seen = []

        def handle(request, caller):
            seen.append(caller)
            return {"ok": True, "echo": request["x"]}

        server = wire.serve(paths.socket("t"), wire.answer_each(handle))
        try:
            reply = wire.call(paths.socket("t"), {"x": "আমি"})
        finally:
            server.shutdown()
        self.assertEqual(reply, {"ok": True, "echo": "আমি"})
        import pwd
        self.assertEqual(seen, [pwd.getpwuid(os.getuid()).pw_name])

    def test_a_failing_handler_answers_with_the_error(self):
        server = wire.serve(paths.socket("t"), wire.answer_each(lambda r, c: 1 / 0))
        try:
            reply = wire.call(paths.socket("t"), {})
        finally:
            server.shutdown()
        self.assertFalse(reply["ok"])
        self.assertIn("ZeroDivisionError", reply["error"])


class AuditTests(Sandboxed):
    def test_log_appends_lines(self):
        audit.log("siam", "approve", card="c1")
        audit.log("blu-mind", "notes", meeting="m1")
        entries = audit.read()
        self.assertEqual([e["action"] for e in entries], ["approve", "notes"])


class PathTests(Sandboxed):
    def test_room_refuses_other_folders(self):
        with self.assertRaises(ValueError):
            paths.room("etc")
        self.assertTrue(paths.room("quarantine").is_dir())


if __name__ == "__main__":
    unittest.main()
