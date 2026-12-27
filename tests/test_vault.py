import os
import pwd
import unittest

from blu import audit, paths, wire
from blu.vault.service import PASSCODE, Vault
from blu.vault.store import Store, VaultError
from tests.support import Sandboxed

ME = pwd.getpwuid(os.getuid()).pw_name
FAST = dict(memory_kib=8, passes=1)          # tests only: the real store uses 64 MiB, 3 passes


class StoreTests(Sandboxed):
    def test_secrets_survive_lock_and_unlock_and_the_file_is_sealed(self):
        store = Store(self.tmp / "v.bin", **FAST)
        store.create("correct horse")
        store.put("mail", "s3cret-value", "blu-do-mail")
        store.lock()
        self.assertNotIn(b"s3cret-value", (self.tmp / "v.bin").read_bytes())
        self.assertEqual(oct((self.tmp / "v.bin").stat().st_mode & 0o777), "0o600")
        self.assertFalse(store.unlock("wrong horse"))
        self.assertTrue(store.unlock("correct horse"))
        self.assertEqual(store.get("mail", "blu-do-mail"), "s3cret-value")

    def test_only_the_reader_gets_a_secret_and_the_passcode_has_none(self):
        store = Store(self.tmp / "v.bin", **FAST)
        store.create("p")
        store.put("mail", "x", "blu-do-mail")
        store.put(PASSCODE, "4321", "")
        with self.assertRaises(VaultError):
            store.get("mail", "blu-mind")
        with self.assertRaises(VaultError):
            store.get(PASSCODE, "")
        self.assertTrue(store.check(PASSCODE, "4321"))
        self.assertFalse(store.check(PASSCODE, "1234"))

    def test_locked_refuses(self):
        store = Store(self.tmp / "v.bin", **FAST)
        with self.assertRaises(VaultError):
            store.names()


class ServiceTests(Sandboxed):
    def setUp(self):
        super().setUp()
        os.environ["BLU_SHELL_ACCOUNT"] = ME
        self.vault = Vault(Store(paths.root() / "vault" / "vault.bin", **FAST), slow=0)
        self.server = wire.serve(paths.socket("vault"), wire.answer_each(self.vault.handle))

    def tearDown(self):
        self.server.shutdown()
        os.environ.pop("BLU_SHELL_ACCOUNT", None)
        super().tearDown()

    def ask(self, **request):
        return wire.call(paths.socket("vault"), request)

    def test_the_shell_sets_up_puts_and_checks_the_passcode_never_reading_it(self):
        self.assertFalse(self.ask(op="status")["set_up"])
        self.assertEqual(self.ask(op="put", name=PASSCODE, value="9"), {"ok": False, "error": "locked"})
        self.assertTrue(self.ask(op="setup", passphrase="the vault's own")["ok"])
        self.assertTrue(self.ask(op="put", name=PASSCODE, value="2468")["ok"])
        self.assertEqual(self.ask(op="check", name=PASSCODE, value="2468"), {"ok": True, "match": True})
        self.assertEqual(self.ask(op="check", name=PASSCODE, value="0000"), {"ok": True, "match": False})
        self.assertFalse(self.ask(op="get", name=PASSCODE)["ok"])
        self.assertEqual(self.ask(op="status")["names"], [PASSCODE])
        log = (paths.root() / "audit" / "audit.jsonl").read_text()
        self.assertNotIn("2468", log)
        self.assertNotIn("the vault's own", log)

    def test_a_passcode_for_each_meeting_is_put_checked_and_removed_never_read(self):
        self.ask(op="setup", passphrase="the vault's own")
        name = PASSCODE + ":2026-11-03-0930"
        self.assertTrue(self.ask(op="put", name=name, value="7531")["ok"])          # no reader: check only
        self.assertEqual(self.ask(op="check", name=name, value="7531"), {"ok": True, "match": True})
        self.assertEqual(self.ask(op="check", name=PASSCODE + ":another", value="7531"),
                         {"ok": False, "error": "no such secret"})
        self.assertFalse(self.ask(op="get", name=name)["ok"])
        self.assertEqual(self.ask(op="check", name="mail", value="x")["error"], "only a meeting's passcode is checked")
        self.assertTrue(self.ask(op="remove", name=name)["ok"])
        self.assertEqual(self.ask(op="status")["names"], [])

    def test_another_account_may_not_run_the_shells_operations(self):
        os.environ["BLU_SHELL_ACCOUNT"] = "blu"           # the caller (this test) is now not the shell
        self.assertEqual(self.ask(op="setup", passphrase="x"), {"ok": False, "error": "not allowed"})

    def test_wrong_passphrase(self):
        self.ask(op="setup", passphrase="right")
        self.ask(op="lock")
        self.assertEqual(self.ask(op="unlock", passphrase="nope"), {"ok": False, "error": "wrong"})
        self.assertTrue(self.ask(op="unlock", passphrase="right")["ok"])


if __name__ == "__main__":
    unittest.main()
