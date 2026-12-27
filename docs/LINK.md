# The link between Blu AOS's shell and Blu

One Unix stream socket, served by Blu (`blu-mind`), connected to by the shell (the `blu` account):
`/run/blu/link.sock` (dev: `$BLU_RUN/link.sock`). Messages are JSON objects, one per line (UTF-8, `\n`-terminated),
each with a `"type"`. Either side may send at any time; there are no replies except where a message says so.

The shell must work with no Blu at all (no socket, or Blu stopped): it keeps trying to connect every 5 s, and every
Blu feature says "Blu is not running" instead of failing. A message of an unknown type is ignored by both sides.

Nothing secret ever crosses the link: no passcode, no passphrase, no password. A meeting's passcode, given by the
admin for that meeting, is checked by the shell with the vault (`blu-vault`, operation `check` on
`meeting-passcode:<meeting id>`), and only the result is sent to Blu.

## Shell → Blu

| type | fields | when |
|---|---|---|
| `hello` | `language` ("en"/"bn"), `version` (Blu AOS version) | on every (re)connect |
| `meeting` | `on` (bool), `id`, `kind` ("offline"/"online"), `language` ("bn"/"en"), `link` (online only) | the Meeting button turns meeting mode on or off; the shell has already started (or stopped) the recorder |
| `talk` | `text` | the person sends a message in the talk panel |
| `talk-voice` | `piece` (file name in `quarantine/talk/`) | push-to-talk ended; the shell wrote the WAV (16 kHz mono) there |
| `decision` | `id` (card id), `decision` ("approve"/"reject"/"changes"), `note` | an approval card was decided in R&D |
| `passcode` | `meeting`, `result` ("ok"/"failed"/"cancelled") | the passcode page closed |
| `meeting-passcode` | `meeting`, `set` (bool) | the admin gave this meeting a passcode at its start (the shell put it in the vault as `meeting-passcode:<id>`; it is removed when the meeting ends). Without one, Blu cannot unlock sensitive questions in that meeting |
| `floor` | `meeting` | the host gave Blu the floor (the button on the hand-raised notice) |
| `microphone` | `on` (bool) | the microphone switch changed (whoever changed it) |
| `played` | `id` | the shell finished playing a `play` |
| `preferences` | `meeting_mail` ("ask"/"send") | Settings › Blu's brain: a mail a meeting calls for waits in R&D ("ask", the default) or is sent ("send", only to people with an address) |
| `delete-recording` | `id` | Siam deleted a meeting's recordings in Blu Meet (the shell deleted the files) |
| `app-work` | `id`, `app` ({"id", "name"}), `task` (summarise/translate/draft/extract/answer), `input` ({"text", "instructions", "to", "schema", "question"}; a `file` the app named never comes: the shell reads it and sends its text, `file_name` saying which), `language` | an app asked Blu for work through Blu AOS's broker (it checked the app's access: blu_AOS docs/contract/APP-SDK.md; `instructions` go with every task, extract's too). Answered with `app-work-progress`, then `app-work-result` |
| `accounts` | `admin_name`, `services`: {service: {"blu": bool, "admin": bool}}, `google_from_gmail` (bool: Blu's Google account is its Gmail's) | on every (re)connect and every change in Settings › Accounts: which of Blu's accounts are set and whether the admin's address is there; never an address or a secret (those are in the vault, for `blu-reach`) |
| `meeting-join` | `id` (the `join`'s), `result` ("waiting"/"in"/"failed"/"needs-you"/"left"), `why` | what really happened when the shell tried to join a meeting Blu asked it to join: Blu says only this (never that it is in before "in") |
| `cursor-*` | as blu_AOS `docs/contract/AGENT-CURSOR.md` (Blu AOS → agent) | `cursor-granted`, `cursor-paused`, `cursor-resumed`, `cursor-revoked`: Blu's own agent cursor |

## Blu → Shell

| type | fields | what the shell does |
|---|---|---|
| `state` | `state`: "idle", "listening", "thinking", "speaking", "working", "hand-raised" | the nucleus shows it (`BluState`) |
| `notice` | `title`, `body`, `level` ("info"/"warning") | a notification (the bell, and a notice on screen) |
| `say` | `id`, `text`, `kind` ("reply"/"update"/"next"/"heard"), `model` (which model wrote it, e.g. "Qwen3.5-2B · on this computer" or "google/gemini-2.5-flash · OpenRouter"; "Blu AOS · what really happened" when the reply says what Blu AOS's own code did) | a line from Blu in the talk panel; "next" lines are its "what next" list; "heard" is what Blu heard said to it. Every `talk` gets exactly one "reply" (never silence); a slow one is preceded by an "update" |
| `approvals` | `cards`: list of cards (see below) | the waiting approval cards, the whole list each time it changes; the talk panel shows how many wait |
| `microphone` | `want` (bool), `why` ("meeting"/"talk") | the shell turns the microphone switch on or off through `ControlsService.set_on("microphone", …)`, so the top bar shows it |
| `passcode` | `meeting`, `question` (short, no secret) | open the passcode page on the Blu AOS screen |
| `play` | `id`, `path` (a WAV Blu Engine made) | play it on the speakers (offline meetings, voice replies) |
| `chime` | | a soft chime: Blu raised its hand (offline) |
| `meeting-state` | `id`, `on`, `kind`, `language`, `pieces`, `transcribed`, `status` (short text), `notes` (path or null) | Blu Meet and the Meeting button show it |
| `browser` | `action` ("join"/"raise-hand"/"lower-hand"/"chat"/"leave"), `link`, `text` | the Browser in Agent mode does this one fixed step on the meeting page (`bluaos/meetpage.py` steps) |
| `app-work-progress` | `id`, `status` | the broker passes it to the app |
| `app-work-result` | `id`, `ok`, `text`, `data` (extract: JSON), `code` | the work's result, for the app; reading and writing only, never an action |
| `meeting-live` | `id`, `items`: [{"kind" (task/mail/reminder), "who", "what", "done" (what Blu did with it), "at"}] | what Blu has found to do so far while the meeting runs (also kept as out/meet/<id>/live-plan.json, which Blu Meet shows) |
| `join` | `id` (the schedule's), `link`, `kind` ("online"), `language`, `title`, `passcode` (a ref, or "") | a meeting the admin sent (blu/mind/invites.py) is starting: meeting mode on (online, recording its screen and sound) and the Browser joins with Blu's own Google account; the meeting's passcode, if one came, is in the vault as `meeting-passcode:<passcode>` (the messenger put it), and the passcode page checks against that |
| `cursor-*` | as blu_AOS `docs/contract/AGENT-CURSOR.md` (agent → Blu AOS) | `cursor-take`, `cursor-move`, `cursor-click`, `cursor-drag`, `cursor-scroll`, `cursor-type`, `cursor-key`, `cursor-status`, `cursor-release`: Blu takes the mouse with its own labelled cursor |

### An approval card

```json
{"id": "c-20261031-0930-1", "title": "Send the follow-up to Rahim", "agent": "Blu Meet", "kind": "send",
 "why": "Action item from the 31 Oct meeting", "what": "Mail to rahim@… with the meeting's 3 action items",
 "draft": "Dear Rahim, …", "risk": "high", "created": "2026-10-31T09:41:00+06:00", "meeting": "2026-10-31-0930"}
```

## The messenger's socket (WhatsApp)

WhatsApp has no API Blu can poll: Blu's number is linked as a device on Blu AOS, in WhatsApp Web, which the shell
keeps open in a browser profile of its own (blu_AOS `bluaos/whatsapppage.py`). The shell is the messenger's hands
there: it opens the chat with the admin's number (Settings › Accounts) and no other, reads what is new in it, and
types Blu's answers into it. It talks to `blu-reach`, not to Blu, on `/run/blu/reach.sock` (dev: `$BLU_RUN/reach.sock`),
one request and one reply a line; the messenger answers the shell's account only.

| request | reply | when |
|---|---|---|
| `{"op": "whatsapp-in", "from": "+8801…", "messages": [{"id", "text"}]}` | `{"ok", "taken"}`; `not-the-admin` when `from` is not the admin's number | new incoming messages in the admin's chat (`id`: WhatsApp's own) |
| `{"op": "whatsapp-out"}` | `{"ok", "answers": [{"ref", "text"}]}` | every few seconds while WhatsApp is linked |
| `{"op": "whatsapp-sent", "refs": [...]}` | `{"ok", "sent"}` | those answers were typed and sent in the admin's chat |

`not-set-up` means WhatsApp is not in Settings › Accounts (Blu's number and the admin's), or the vault is locked. A
message taken goes the way every channel's does: the gate's text rules, a passcode out into the vault, then an
`admin-message` with `"channel": "whatsapp"` for Blu, whose answer comes back as an `admin-answer` for WhatsApp.

## Files the shell reads and writes

- **Recordings** (kept until Siam deletes them): `/home/blu/Meetings/<id>/audio.flac` (16 kHz mono) and, for online
  meetings, `screen.webm` (VP9, 1080p, 1 frame a second). Written by the recorder (`python3 -m blu.meet.recorder`),
  which the shell starts in its own session (PipeWire is the person's session) and stops with SIGTERM.
- **Pieces for transcription**: the recorder cuts speech into WAV pieces in `/var/lib/blu/room/quarantine/meet/<id>/`
  (dev: `$BLU_ROOT/room/quarantine/meet/<id>/`); gate 2 takes them from there. The shell never reads them.
- **Notes**: `/var/lib/blu/room/out/meet/<id>/notes.json` (fixed form `meeting-notes`), readable by the shell's
  account; Blu Meet shows them.
- **Circuits** (Security app): `/var/lib/blu/breakers/state.json` and `log.jsonl` (watch-only; see `blu/breakers`).

## Blu never claims an action it did not do (7 Nov 2026)

What the admin asks Blu to do (send a mail, join a meeting, remind someone, add a task) is found by `blu/mind/acts.py`
and done by Blu AOS's own code; the reply says what really happened ("I'm sending…", then "Sent: …" only when the
messenger's `mail-result` says so; "Opening the meeting…", then "I'm in" only when the shell's `meeting-join` says so).
Every reply a model wrote passes `blu/mind/honest.py` first: a sentence claiming an outside action that this turn did not
really do is taken out and replaced by what is missing. Mail Blu sends is `send-mail` in out/reach (to names, addresses or
"admin"; now or at a time); the messenger answers each with `mail-result` in in/reach, keeps the sent log and the
scheduled mails (its socket's `mail-status` and `mail-cancel`, for the shell's Mail window) and says what it can do in
`reach-status`.
