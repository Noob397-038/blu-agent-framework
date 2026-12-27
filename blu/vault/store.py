"""The vault's store: one encrypted file, opened by a key made from the vault's own passphrase.

Argon2id (64 MiB, 3 passes, a random 16-byte salt) makes the key; ChaCha20-Poly1305 seals the whole store, with a
fresh random 12-byte nonce on every write (XChaCha20 would need PyNaCl, which Blu AOS does not carry; one nonce a
write and a few writes a day are far from the 96-bit limit). The key and the open store live only in memory.

File layout: b"BLUV1" | salt (16) | nonce (12) | sealed JSON {"secrets": {name: {"value", "reader"}}}.
"""

import hmac
import json
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

MAGIC = b"BLUV1"
MEMORY_KIB = 64 * 1024
PASSES = 3
CHECK_ONLY = ""          # a secret with no reader can only be checked (the meeting passcode)


class VaultError(Exception):
    pass


def derive(passphrase: str, salt: bytes, memory_kib: int = MEMORY_KIB, passes: int = PASSES) -> bytes:
    if not passphrase:
        raise VaultError("empty passphrase")
    kdf = Argon2id(salt=salt, length=32, iterations=passes, lanes=1, memory_cost=memory_kib)
    return kdf.derive(passphrase.encode())


class Store:
    def __init__(self, path: Path, memory_kib: int = MEMORY_KIB, passes: int = PASSES):
        self.path = Path(path)
        self._memory, self._passes = memory_kib, passes
        self._key: bytes | None = None
        self._salt: bytes | None = None
        self._secrets: dict | None = None

    # --- state ---------------------------------------------------------------------------------------------------

    def set_up(self) -> bool:
        return self.path.exists()

    def unlocked(self) -> bool:
        return self._secrets is not None

    def names(self) -> list[str]:
        self._need()
        return sorted(self._secrets)

    # --- passphrase ----------------------------------------------------------------------------------------------

    def create(self, passphrase: str) -> None:
        if self.set_up():
            raise VaultError("already set up")
        self._salt = os.urandom(16)
        self._key = derive(passphrase, self._salt, self._memory, self._passes)
        self._secrets = {}
        self._save()

    def unlock(self, passphrase: str) -> bool:
        data = self.path.read_bytes()
        if not data.startswith(MAGIC):
            raise VaultError("not a vault")
        salt, nonce, sealed = data[5:21], data[21:33], data[33:]
        key = derive(passphrase, salt, self._memory, self._passes)
        try:
            plain = ChaCha20Poly1305(key).decrypt(nonce, sealed, MAGIC)
        except InvalidTag:
            return False
        self._key, self._salt = key, salt
        self._secrets = json.loads(plain)["secrets"]
        return True

    def lock(self) -> None:
        self._key = self._salt = self._secrets = None

    # --- secrets -------------------------------------------------------------------------------------------------

    def put(self, name: str, value: str, reader: str) -> None:
        self._need()
        if not name or not isinstance(value, str) or not value:
            raise VaultError("a secret needs a name and a value")
        self._secrets[name] = {"value": value, "reader": reader}
        self._save()

    def remove(self, name: str) -> None:
        self._need()
        self._secrets.pop(name, None)
        self._save()

    def get(self, name: str, caller: str) -> str:
        """The secret, for its one reader only."""
        self._need()
        secret = self._secrets.get(name)
        if secret is None:
            raise VaultError("no such secret")
        if secret["reader"] == CHECK_ONLY or not hmac.compare_digest(secret["reader"], caller):
            raise VaultError("not yours")
        return secret["value"]

    def check(self, name: str, value: str) -> bool:
        self._need()
        secret = self._secrets.get(name)
        if secret is None:
            raise VaultError("no such secret")
        return hmac.compare_digest(secret["value"].encode(), value.encode())

    # --- inside ----------------------------------------------------------------------------------------------------

    def _need(self) -> None:
        if self._secrets is None:
            raise VaultError("locked")

    def _save(self) -> None:
        nonce = os.urandom(12)
        plain = json.dumps({"secrets": self._secrets}).encode()
        sealed = ChaCha20Poly1305(self._key).encrypt(nonce, plain, MAGIC)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".part")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(MAGIC + self._salt + nonce + sealed)
            out.flush()
            os.fsync(out.fileno())
        temp.replace(self.path)
