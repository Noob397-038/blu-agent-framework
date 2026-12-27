# The vault (`blu-vault`)

An encrypted store of Blu's secrets, its own account (`blu-vault`), no network. Socket `/run/blu/vault.sock`
(dev: `$BLU_RUN/vault.sock`), JSON lines like the link: one request, one reply, per line.

- **The passphrase is its own**, separate from the device password (Siam, 30 Oct). It is typed once after each
  start; until then the vault is locked and every request but `status` and `unlock` answers `{"ok": false, "error":
  "locked"}`.
- **Encryption:** Argon2id (from the passphrase, a random 16-byte salt, 64 MiB, 3 passes) gives a 32-byte key;
  the store is one ChaCha20-Poly1305 blob (`cryptography`, a fresh random 12-byte nonce on every write), at
  `/var/lib/blu/vault/vault.bin` (0600, `blu-vault`). The key lives only in the vault's memory.
- **Each secret has one reader**: the account allowed to `get` it (a doer). The caller's account comes from the
  socket itself (`SO_PEERCRED`), never from the request. Blu (`blu-mind`) is never a reader of anything.
- **A meeting's passcode** (`meeting-passcode:<meeting id>`) is given by the admin for that one meeting, with its
  invitation (Siam, 3 Nov 2026): there is no fixed passcode. The shell puts it when the meeting starts and removes it
  when it ends. It has no reader at all: it can only be `check`ed, by the shell's account (`blu`), which gets back
  whether it matched, never the passcode.

| op | request | reply | who may |
|---|---|---|---|
| `status` | | `{"ok": true, "set_up": bool, "unlocked": bool, "names": [...]}` (names only) | anyone in group `blu-vault-users` |
| `setup` | `passphrase` | `{"ok": true}`; refused if already set up | the shell (`blu`), only once |
| `unlock` | `passphrase` | `{"ok": true}` or `{"ok": false, "error": "wrong"}` | the shell |
| `lock` | | `{"ok": true}` | the shell |
| `put` | `name`, `value`, `reader` (an account; none for a meeting's passcode) | `{"ok": true}` | the shell (the admin typing it on the screen) |
| `remove` | `name` | `{"ok": true}` | the shell |
| `get` | `name` | `{"ok": true, "value": "..."}` | only that secret's `reader` account |
| `check` | `name`, `value` | `{"ok": true, "match": bool}` | the shell, for a meeting's passcode only |

Wrong passphrases are slowed (1 s after each, 30 s after 5 in a row). Nothing the vault holds is ever logged.
