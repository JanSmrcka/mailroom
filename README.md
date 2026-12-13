# Mailroom

Mailroom is a local mail assistant for macOS. It reads the mail that Apple Mail already keeps on
disk, lets a local LLM (served by [Ollama](https://ollama.com)) sort new messages into tasks,
invitations, things worth knowing and FYI, and tracks what you are waiting for and what you
promised. The result lives in a local SQLite database and is shown in a Raycast extension, in daily
Markdown notes (Obsidian-compatible) and in macOS notifications. There is no cloud service and no
telemetry: mail content goes only to the Ollama endpoint you configure, `localhost` by default.

It is for people whose mail lives in Apple Mail – including corporate Exchange accounts where
third-party mail clients are not allowed – and who want an assistant that keeps mail on the machine.
It is an early-stage personal project; read [Status and limitations](#status-and-limitations) first.

```
Envelope Index (which messages) ─┐                                   ┌─▶ Markdown notes (Obsidian)
                                 ├─▶ mailroom ─▶ Ollama ─▶ mail.db ──┼─▶ Raycast (menu bar, lists)
.emlx files (message content) ───┘                                   └─▶ macOS notifications
```

## What it does

**Sorts new mail**

- Every received message lands in exactly one list: *action items* (things you personally have to
  do), *important* (worth knowing, no action) or *FYI*. Tasks and important notes carry a priority.
- Deadlines and appointments are extracted, including ones given in words ("by Friday").
- Meeting invitations are tracked separately as "awaiting your response", start time in local time.
- The beginning of the text of attachments (PDF, Word, Excel, RTF, plain text; up to three per
  message) goes to the model with the message.
- Each thread keeps one sentence saying where it stands now, rewritten as the thread moves.
- A free-text `context.md` tells the model who you are and what matters. One-click rules (mute a
  thread, sender is always FYI / always important) override the model.

**Tracks what is open**

- Tasks never disappear by themselves. Replying in the thread only marks a task "replied – done?";
  you close it or keep it open. Tasks can be snoozed (to a date, or until the thread moves) and
  given a due date by hand.
- A flag in Mail is a task: a flagged message (last 60 days) gets one even if the model sees none.
  Removing the flag closes it, flagging again reopens it.
- Waiting for reply: what you asked of whom, taken from your sent mail. An entry ends when that
  person writes in the thread and the model confirms the reply answers the question. Overdue
  entries are highlighted and you can have a follow-up drafted.
- Promises you made in sent mail ("I will send it by Friday") are listed under "I promised".
- Invitations close when you send a response, when the meeting has passed or when it is cancelled.
- A task untouched for `stale_days` asks once whether it is still relevant.
- People: everything open with one person – their tasks for you, what you wait for, shared threads.
- Meetings: read from the macOS Calendar (read-only, 48 hours ahead); shortly before a meeting you
  are told what is open with its attendees.
- Feedback: every Done / Not a Task click is recorded. Status shows how many proposed tasks were
  real, and repeated "Not a Task" for one sender or thread produces a rule suggestion.

**Helps you answer**

- Draft Reply / Draft Follow-up: the local model writes the text and a reply window opens in Mail
  with it. Mailroom never sends anything.
- Catch Me Up: a summary of a whole thread – what it is about, where it stands, who owes whom.

**Looks after itself**

- Messages are recognised by Message-ID, so moving one between folders or a rebuilt Mail index
  duplicates nothing. After a pause it catches up on up to 30 days; mail from before the first run
  is never processed.
- Message bodies are removed from the database after `body_retention_days`; the database is backed
  up daily and can be restored with `mailroom.py restore`.
- A failed run is stored and shown in the UI with the state of the agent, Ollama and the model.

## How it works

A launchd agent runs `mailroom.py` every minute (default `schedule`). Each run:

1. Compares a fingerprint of Mail's index (newest message, set of flagged messages) with the last
   one. Unchanged: only time-driven work happens (`pipeline.tick` – snoozes, expired invitations,
   meeting reminders, digest, backup). Mail is not read and the model is not called.
2. Changed: `intake` picks the messages the database does not know yet, plus your sent mail as
   context. Mail is read only through `mailroom/mailbox.py`, which hands the work to a mail source
   (`mailroom/sources/`) and drops anything from an account that is switched off. The only source
   today is Apple Mail: which messages exist comes from its `Envelope Index`, content from `.emlx`
   files. Another source (IMAP, Microsoft Graph) is a new module with the same functions
   (`sources.MailSource`).
3. `summarize` packs the messages into batches that fit `num_ctx` and asks the model for JSON
   matching a schema. References to messages are validated; skipped messages are asked about again.
4. `ingest` applies hard rules on top of the model (bulk mail and invitations are never tasks, a
   flag always is, no received message is dropped) and writes items to SQLite.
5. `tracking` and `waiting` update what follows from new mail, `notes` regenerates the Markdown of
   the affected days, `notifications` tells you about new tasks.

The model runs at most once per `model_gap_minutes`; mail arriving sooner waits and is sorted in one
batch. The database is the source of truth – notes and the Raycast state are generated from it. The
UI never reads Mail: it calls `mailroom.py <command>` and gets JSON. What needs Mail (a thread
summary) is queued in the database and done by the agent, which has the access the UI lacks.

```
mailroom.py            launcher (the launchd agent and Raycast point at it)
mailroom/
  cli.py               command line
  pipeline.py          one run, from Mail to notifications
  intake.py            which messages are new and go to the model
  mailbox.py, emlx.py  Mail's index and message selection; text, invitations, attachments from .emlx
  folders.py           which Mail folders are read
  rules.py             one-click rules
  prompts.py, llm.py   what the model is told; talking to Ollama
  summarize.py         sorting in batches, validating the model's answer
  ingest.py            saving a run: what the model's answer becomes in the database
  tracking.py          what happens by itself (replied mark, flags, invitations, snooze, stale tasks)
  waiting.py           waiting for a reply: when it ends, when it speaks up
  notes.py             Markdown notes and reading ticked checkboxes back
  notifications.py     notifications, morning digest
  meetings.py          meetings from Calendar
  store.py             database schema, migrations, pruning, backup and restore
  ui.py, drafts.py, jobs.py   state and commands for Raycast, drafts, jobs for the agent
  directory.py         the per-person view
  feedback.py          feedback from clicks: task precision, eval samples, rule suggestions
  review.py            weekly review note
  agent.py, services.py       launchd agent, Ollama control, health
  people.py            people (a person = an address), names and nicknames
  config.py, text.py   configuration and paths, text helpers
tests/                 test_<area>.py, shared helpers in helpers.py, eval_model.py
raycast/               the Raycast extension (TypeScript)
```

## Requirements

- macOS with Apple Mail set up and syncing the accounts you want to read.
- Python 3.9 or newer; the system `/usr/bin/python3` is enough. No Python packages are needed.
- [Ollama](https://ollama.com) running as a service (`brew services start ollama`), with a model.
- Optional: [Raycast](https://www.raycast.com) and Node.js/npm for the extension; Obsidian for the
  notes (they are plain Markdown, tasks use the Tasks plugin format); `terminal-notifier` for
  notifications that open the e-mail when clicked; Homebrew for starting/stopping Ollama from the UI.

## Recommended model

What the author runs, and the only setup that is tested:

- **Model:** `gemma4:26b-mlx` through Ollama 0.40. The download is about 18 GB; loaded with the 16k
  context it takes about 19 GB of memory. It runs fully on the GPU through Ollama's MLX runner, so
  it needs Apple Silicon.
- **Config:** `"model": "gemma4:26b-mlx"`, `"num_ctx": 16384`, `"max_body_chars": 2000`,
  `"model_gap_minutes": 5`, `"language": "English"`, everything else default. The default `model`
  in `DEFAULT_CONFIG` is `gemma4`, so set the recommended one yourself.
- **Machine:** Apple M5 Pro, 64 GB RAM. One batch of about 15 e-mails takes roughly 25–50 s. A run
  with nothing new takes about 0.1 s and does not call the model.
- **Eval:** 16/16 on the bundled samples (`python3 tests/eval_model.py`).
- MLX model variants in Ollama do not support enforced structured output (the API answers 501).
  Mailroom detects that and puts the JSON schema into the prompt instead; no setting is needed
  (see `mailroom/llm.py`).
- The Mailroom Status command in Raycast can start and stop Ollama and unload the model from memory.

Guidance, not tested fact: a machine with 32 GB RAM or more is advisable for a model of this size
alongside normal work. Smaller models should work with the same settings but are untested – run
`tests/eval_model.py` to see how a model does before you trust it. `num_ctx` and `max_body_chars`
trade speed and memory against how much of each mail the model sees; batches adapt to `num_ctx`.

## Install and first run

```bash
git clone https://github.com/JanSmrcka/mailroom.git && cd mailroom
brew install ollama && brew services start ollama
ollama pull gemma4:26b-mlx           # the recommended model; any Ollama model can be set as "model"

python3 mailroom.py --list-folders   # creates ~/.config/mailroom/config.json; lists accounts and folders
```

Reading `~/Library/Mail` needs Full Disk Access. If a manual run ends with a permission error, grant
it to your terminal app; the message names the Python binary involved.

1. **Config.** Edit `~/.config/mailroom/config.json` (or start from
   [`examples/config.example.json`](examples/config.example.json)). Set at least `model`, `reader`
   (your name and address – the model uses it to tell what is a task for you), `accounts_off`
   (accounts printed by `--list-folders` that must not be read, e.g. a busy personal Gmail) and
   `output_dir`.
2. **Context.** Copy [`examples/context.example.md`](examples/context.example.md) to
   `~/.config/mailroom/context.md` and describe yourself: who you are, what is high priority, what
   is noise. It is appended to the prompt on every run. It changes sorting, it never hides mail;
   what you do not want to see at all belongs in `ignore`.
3. **Dry run.** `python3 mailroom.py --dry-run` prints the messages exactly as the model would get
   them. The model is not called and nothing is recorded.
4. **First run.** `python3 mailroom.py` sorts the last 24 hours (older mail counts as handled) plus
   flagged messages from the last 60 days, and writes the day's note.
5. **Schedule.** `python3 mailroom.py --install` installs the launchd agent `dev.mailroom.agent`
   (`--uninstall` removes it). The agent runs the Python interpreter you used for `--install`, and
   that binary needs **Full Disk Access**: System Settings → Privacy & Security → Full Disk Access →
   `+` → Cmd+Shift+G → paste the path `--install` prints. Without it launchd cannot read
   `~/Library/Mail`, even if the script works from your terminal. A Homebrew Python changes its
   path with upgrades; grant the access again afterwards.
6. **Raycast.** `cd raycast && npm install && npm run dev` imports the extension; you can stop the
   command afterwards. The extension calls `/usr/bin/python3 ~/.config/mailroom/mailroom.py`, a
   symlink to the launcher that the engine keeps up to date on every run.

Check that it works: `launchctl kickstart gui/$(id -u)/dev.mailroom.agent`, then read
`~/Library/Logs/mailroom.log`. Mail should be running (or freshly synced) and Ollama must run as a
service.

All state is in `~/.config/mailroom/` (or `$XDG_CONFIG_HOME/mailroom`): `config.json`, `context.md`,
`mail.db`, `backups/` and the `mailroom.py` symlink.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `source` | `apple_mail` | Where mail is read from (`mailroom/sources/`); Apple Mail is the only one so far. |
| `mail_dir` | `~/Library/Mail` | Where Apple Mail keeps its data. |
| `accounts_off` | `[]` | Accounts (names from `--list-folders`, any case) that are not read at all: none of their mail goes to the model, and their items are left out of Mail Actions and the menu bar. Also switched in Mailroom Status. An account added to Mail later is read until you switch it off. |
| `account_filter` | `""` | Older, narrower switch: only accounts whose name contains this text are read; empty = all. The first switch in Mailroom Status turns it into `accounts_off` (once the agent has seen all accounts). Like `accounts_off`, it also limits whose replies count in a thread. |
| `folders` | `inbox` | `inbox`, or `all` (everything except sent, trash, junk, drafts, archive). |
| `ollama_url` | `http://localhost:11434` | Ollama endpoint. |
| `model` | `gemma4` | Model name in Ollama; see [Recommended model](#recommended-model). |
| `reader` | `""` | Who reads the digest, e.g. `Alice Example (alice@example.com)`. |
| `include_sent` | `true` | Use sent mail as context: what is answered, what you wait for, what you promised. |
| `bulk_recipients` | `[]` | Parts of To/Cc addresses of mailing lists; such mail is always FYI and its dates are not listed. |
| `ignore` | `[]` | Parts of sender or subject; such mail is never sent to the model. |
| `num_ctx` | `16384` | Model context in tokens; batches are sized to fit. |
| `max_body_chars` | `2000` | How much of a message body goes to the model. |
| `language` | `English` | Language of the summary texts (section headings are always English). |
| `output_dir` | `~/Documents/Mail summaries` | Folder for the notes, typically inside an Obsidian vault. |
| `daily_note_link` | `""` | Link target for your daily note, e.g. `daily/{date}`; empty = no link. |
| `tasks` | `true` | Write action items as `- [ ]` checkboxes (Tasks plugin format). |
| `notify` | `actions` | `actions` = new tasks, invitations and high-priority mail; `all` = also every run; `off`. |
| `digest_hour` | `8` | Morning digest on the first run after this hour; `null` = off. |
| `waiting_days` | `2` | Days without a reply before a waiting entry is highlighted and announced. |
| `attachment_chars` | `1500` | Characters of each attachment's text given to the model; `0` = do not read attachments. |
| `invite_max_attendees` | `40` | Invitations with more attendees count as bulk and are not tracked. |
| `meeting_prep_minutes` | `45` | Minutes before a meeting to notify about open items with attendees; `null` = off. |
| `body_retention_days` | `30` | Days after which message bodies are deleted from the database; `null` = never. |
| `backup_keep` | `7` | Daily database backups kept in `backups/`; `0` = no backups. |
| `lookback_hours` | `96` | How far back to look for messages not yet summarised (covers a weekend). |
| `schedule` | `{"every_minutes": 1}` | For `--install`. Alternative: `{"hour": 7, "minute": 30, "weekdays": [1, 2, 3, 4, 5]}` (1 = Monday). |
| `model_gap_minutes` | `5` | Shortest gap between model runs. |
| `stale_days` | `14` | Days without movement before an open task asks whether it is still relevant. |
| `review` | `{"weekday": 5, "hour": 14}` | When the weekly review note is written (1 = Monday); `null` = off. |

## Using it

### Raycast

- **Mailroom Menu Bar** – count of open tasks and invitations (red when something is overdue or high
  priority), a one-line digest ("2 new today · 5 to do · 1 late reply"), tasks you already replied
  to, the next meeting, waiting for reply, Check Mail Now.
- **Mail Actions** – everything in one list, grouped By Type or By Conversation: problems, suggested
  rules, tasks, "Replied – done?", "I promised", invitations, waiting, meetings, upcoming dates,
  important mail, snoozed and recently closed items. Tasks of one thread stand together, the thread
  named once. ⌘J shows a detail pane: the whole task, the sentence of the mail it comes from
  (checked to really be in the mail), where the thread stands and a piece of the mail.
- **Mail People** – the people you write with, those with something open first; Enter shows
  everything with one person.
- **Mailroom Status** – state of the agent, Ollama, the model and backups; start/stop Ollama, unload
  the model, pause the agent, turn mail accounts on or off, remove rules, open the config, context and
  log, write the weekly review.

The same key does the same thing on every row:

| Key | Action | Where |
|---|---|---|
| ↵ | Mark Done / Mark Responded / Reopen; Wake Now on a snoozed task; accept a suggested rule (asks first). Where there is nothing to close: open the mail, person or meeting. | every row |
| ⌘↵ | Show Actions… – all actions as a list, including rules | every row |
| ⌘O | Open in Mail | rows that come from a mail |
| ⌘E | Draft Reply / Draft Follow-up | rows that come from a mail |
| ⌘U | Catch Me Up on This Thread | rows that come from a mail |
| ⇧⌘C | Add to Calendar | rows that carry a date |
| ⌘D | Not a Task / Not a Promise / Ignore Invitation / Stop Waiting / Don't Suggest Again | rows that can be closed or declined |
| ⌘S | Still Open | a task you replied to, or one open for long |
| ⇧⌘S | Snooze… (tomorrow, Monday, in a week, until the thread moves, a date) | open tasks, also snoozed ones |
| ⇧⌘D | Set Due Date… | open tasks |
| ⌘T | Make It a Task | important or FYI notes from a mail without a task |
| ⌘I | Show Everything with … | rows that lead to a person |
| ⇧⌘↵ | Mark All in Thread Done | an open task or promise whose thread has more of them |
| ⌘J | Show / Hide Details | Mail Actions |
| ⌘R | Check Mail Now | everywhere |
| ⇧⌘, | Show Status | everywhere |
| ⌘Z | Undo the last change | in the confirmation toast |

A draft is also left on the clipboard. It carries a "Caution" when it contains a link or an account
number that was not in the task, or when the e-mail contains text aimed at an assistant.

### Command line

```bash
python3 mailroom.py                      # sort mail that arrived since the last run
python3 mailroom.py --hours 48           # re-summarise a fixed window (tasks are left alone)
python3 mailroom.py items                # state as JSON: tasks, invitations, waiting, meetings, health
python3 mailroom.py done 12              # close item 12; also: dismiss 12 (not a task), reopen 12
python3 mailroom.py undo 12              # take back the last status change of item 12
python3 mailroom.py keep 12              # still open (clears the "replied" mark)
python3 mailroom.py snooze 12 2026-12-14 # until that morning; also 2026-12-14T15:00 or thread; wake 12
python3 mailroom.py due 12 2026-12-14    # set a due date; none removes it
python3 mailroom.py task 31              # turn an important or FYI note into a task
python3 mailroom.py unwait 8             # stop waiting for reply 8; rewait 8 takes that back
python3 mailroom.py people               # people you write with; person 3 | person alice@example.com
python3 mailroom.py meeting KEY          # meeting prep (keys are in `items` under meetings)
python3 mailroom.py draft 12             # draft a reply as JSON; followup 8 = reminder for waiting 8
python3 mailroom.py catchup 12           # summary of the item's thread, made by the agent (force = redo)
python3 mailroom.py rule mute 12         # mute the item's thread; rule fyi 12 / rule high 12 = its sender
python3 mailroom.py rule remove 3        # delete rule 3; suggest decline KEY = stop offering a rule
python3 mailroom.py review               # write the weekly review now
python3 mailroom.py accounts             # mail accounts and whether they are read
python3 mailroom.py account off Gmail    # stop reading an account (account on Gmail reads it again)
python3 mailroom.py agent stop           # pause scheduling; agent start resumes it
python3 mailroom.py ollama start         # also: stop, unload (free the model from memory)
python3 mailroom.py restore              # restore the database from the newest backup (or: restore 2026-12-08)
```

Restore with the command, not by copying the file: SQLite keeps a write-ahead log next to the database.

### Notes

One note per day, `<output_dir>/YYYY-MM-DD Mail summary.md`, with front matter (`type: note`, tag
`mailroom`, `messages`, `model`) and one `## HH:MM` block per run. The note is **regenerated from
the database** on every run and status change, so manual edits are lost. The exception: ticking a
task's checkbox in Obsidian is read back into the database (task lines end with a `^ms<ID>` block
id). The weekly review is written to `<year>-W<week> Mail review.md`.

## Privacy and security

- The only network connection the engine makes is HTTP to `ollama_url`, directly (proxies are
  bypassed). If you point that at another machine, your mail goes there, and the status view says so.
- Mail's store, the macOS account list and the Calendar database are opened read-only. Mailroom
  never sends mail; a draft is pasted into a reply window that you send yourself.
- `mail.db` and its backups are unencrypted SQLite files, readable by your account only, containing senders, subjects, summaries
  and, for `body_retention_days`, message bodies. Bodies of messages with an open task are kept
  until it is closed; e-mails you judged (Done / Not a Task) are kept as evaluation samples with
  no expiry.
- The notes contain summaries, senders and subjects. If `output_dir` is in a synced vault, they sync.
- Full Disk Access is granted to a Python interpreter, which is a broad permission: everything that
  interpreter runs has it.
- E-mail and attachment text is untrusted input to the model. Mailroom quotes it, escapes it before
  showing it, lets fixed rules override the model, and marks risky drafts. This reduces prompt
  injection; it does not solve it: a crafted e-mail can still create or distort a task, a summary
  or a draft. Read the e-mail before acting on a task and read every draft before sending it.

See [`SECURITY.md`](SECURITY.md) for details and for how to report a vulnerability.

## Measuring the model

```bash
python3 tests/eval_model.py          # fictional mails from tests/samples.json, real model from your config
python3 tests/eval_model.py --mine   # your own mail: e-mails you judged in the UI (done / not a task)
```

The script prints where the model put each mail, what was expected and the score; on the samples it
also checks due dates, waiting-for entries, promises and injected text, with `--mine` it prints task
precision. Run it after every change to the prompts, `context.md` or the model. Your own samples
never leave the database.

## Tests

```bash
python3 -m unittest discover -s tests   # the engine, without Mail, a model or the agent
cd raycast && npm test                  # UI logic, without Raycast
```

## Status and limitations

- Early-stage personal project, used daily by its author. Expect rough edges and breaking changes.
- macOS and Apple Mail only.
- It reads Mail's private on-disk format (the `Envelope Index` SQLite database and `.emlx` files).
  This is not a public API, it may change with any macOS release, and it requires Full Disk Access
  for the Python interpreter. The Calendar database is read the same way.
- Quality depends on the local model. It misses tasks and invents some; the feedback loop and
  `tests/eval_model.py` exist to measure that, not to hide it.
- E-mail content can try to steer the model. Mitigations exist; they are not a guarantee
  (see [`SECURITY.md`](SECURITY.md)).
- The Raycast UI has unit tests for its logic but little end-to-end testing. It expects the state
  in `~/.config/mailroom` and calls `/usr/bin/python3`; only the engine honours `XDG_CONFIG_HOME`.
- Code comments and CLI error messages are currently in Czech. Folder names, invitation replies,
  auto-replies and nicknames are recognised for English and Czech only.
- No packaging: you run it from a clone, scheduled by launchd. Only Ollama is supported.

## Contributing

Help is wanted. These are the areas where a contribution would matter most (each also exists as a
GitHub issue):

- **A proper mail connector** instead of reading Mail's files directly – IMAP, EWS, Microsoft Graph
  or JMAP, or a MailKit extension. The biggest one, also for security: it would remove the need for
  Full Disk Access and the dependency on a private format. A connector is a module in
  `mailroom/sources/` with the functions of `sources.MailSource`; `sources/apple_mail.py` is the
  example.
- **Any OpenAI-compatible local endpoint** (LM Studio, llama.cpp) besides Ollama.
- **Translating code comments and CLI messages** to English.
- **A UI besides Raycast.**
- **Packaging** (pipx / Homebrew) and a real entry point.
- **CI** running both test suites.
- **Nickname tables for more languages** (`mailroom/people.py`), likewise folder names.
- **Eval samples** for `tests/samples.json` – fictional mails with the expected sorting.

Setup, conventions and the rules for prompt changes are in [`CONTRIBUTING.md`](CONTRIBUTING.md).
Never put real mail, databases or your `context.md` into an issue or a commit.

## License

MIT – see [`LICENSE`](LICENSE).
