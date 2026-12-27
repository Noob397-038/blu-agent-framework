"""blu-vault: the vault's service (docs/VAULT.md). Run: python3 -m blu.vault.service

Who may do what comes from the caller's account, read off the socket (SO_PEERCRED):
    the shell's account (BLU_SHELL_ACCOUNT, "blu" on Blu AOS): setup, unlock, lock, put, remove, check
    Blu's messenger (BLU_REACH_ACCOUNT, "blu-reach"): put a meeting's passcode that came with the admin's invitation
                  (check-only, like every passcode: nobody reads it back), and nothing else
    a secret's one reader: get that secret
    anyone who can reach the socket: status (names only)
"""

import os
import threading
import time

from blu import audit, paths, wire
from blu.vault.store import CHECK_ONLY, Store, VaultError

PASSCODE = "meeting-passcode"           # a meeting's passcode is PASSCODE:<meeting id>, given by the admin per meeting


def is_passcode(name: str) -> bool:
    return name == PASSCODE or name.startswith(PASSCODE + ":")


def shell_account() -> str:
    return os.environ.get("BLU_SHELL_ACCOUNT", "blu")


def reach_account() -> str:
    return os.environ.get("BLU_REACH_ACCOUNT", "blu-reach")


class Vault:
    def __init__(self, store: Store, slow: float = 1.0):
        self.store = store
        self._slow = slow             # seconds after a wrong passphrase (30x after five in a row)
        self._wrong = 0
        self._lock = threading.Lock()

    def handle(self, request: dict, caller: str) -> dict:
        op = request.get("op")
        shell = caller == shell_account()
        with self._lock:
            try:
                if op == "status":
                    return {"ok": True, "set_up": self.store.set_up(), "unlocked": self.store.unlocked(),
                            "names": self.store.names() if self.store.unlocked() else []}
                messenger_passcode = (op == "put" and caller == reach_account()
                                      and is_passcode(str(request.get("name", ""))))
                if op in ("setup", "unlock", "lock", "put", "remove", "check") and not shell and not messenger_passcode:
                    return {"ok": False, "error": "not allowed"}
                if op == "setup":
                    self.store.create(str(request.get("passphrase", "")))
                    audit.log(caller, "vault set up")
                    return {"ok": True}
                if op == "unlock":
                    if self.store.unlock(str(request.get("passphrase", ""))):
                        self._wrong = 0
                        audit.log(caller, "vault unlocked")
                        return {"ok": True}
                    self._wrong += 1
                    time.sleep(self._slow * (30 if self._wrong >= 5 else 1))
                    return {"ok": False, "error": "wrong"}
                if op == "lock":
                    self.store.lock()
                    return {"ok": True}
                if op == "put":
                    name = str(request.get("name", ""))
                    reader = CHECK_ONLY if is_passcode(name) else str(request.get("reader", ""))
                    if not is_passcode(name) and not reader:
                        return {"ok": False, "error": "a secret needs its reader"}
                    self.store.put(name, str(request.get("value", "")), reader)
                    audit.log(caller, "vault put", name=name, reader=reader or "check only")
                    return {"ok": True}
                if op == "remove":
                    self.store.remove(str(request.get("name", "")))
                    audit.log(caller, "vault remove", name=str(request.get("name", "")))
                    return {"ok": True}
                if op == "check":
                    name = str(request.get("name", ""))
                    if not is_passcode(name):
                        return {"ok": False, "error": "only a meeting's passcode is checked"}
                    match = self.store.check(name, str(request.get("value", "")))
                    audit.log(caller, "meeting passcode checked", meeting=name.partition(":")[2], match=match)
                    return {"ok": True, "match": match}
                if op == "get":
                    value = self.store.get(str(request.get("name", "")), caller)
                    audit.log(caller, "vault get", name=str(request.get("name", "")))
                    return {"ok": True, "value": value}
                return {"ok": False, "error": "unknown op"}
            except VaultError as error:
                return {"ok": False, "error": str(error)}
            except FileNotFoundError:
                return {"ok": False, "error": "not set up"}


def main() -> None:
    vault = Vault(Store(paths.root() / "vault" / "vault.bin"))
    server = wire.serve(paths.socket("vault"), wire.answer_each(vault.handle), mode=0o666)
    server_thread_wait(server)


def server_thread_wait(server) -> None:
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
