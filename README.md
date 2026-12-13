# Mailroom

A local mail assistant for macOS. A local LLM ([Ollama](https://ollama.com)) reads your new mail
and sorts it into **tasks**, **invitations**, **worth knowing** and **FYI**. It also tracks what you
**wait for** and what you **promised**. You see the result in Raycast, in daily Markdown notes
(Obsidian-friendly) and in notifications. No cloud and no telemetry: your mail goes only to the
model on your own machine.

Today it reads Apple Mail, including Exchange accounts where other mail clients are not allowed.
It is an early-stage personal project; see [Status](#status).

```
Apple Mail ─▶ mailroom ─▶ local model (Ollama) ─▶ mail.db ─┬─▶ Raycast (menu bar, lists)
                                                           ├─▶ Markdown notes
                                                           └─▶ notifications
```

## What it does

- **Sorts new mail.** Each message goes to exactly one list, with a priority. Deadlines in words
  ("by Friday") become dates. Attachments (PDF, Word, Excel) are read too.
- **Keeps tasks until you close them.** Replying marks a task "replied – done?". A flag in Mail is a
  task. Tasks can be snoozed, given a date, or closed for a whole thread at once.
- **Waits with you.** It knows what you asked of whom, and what you promised.
- **Prepares you.** Before a meeting it shows what is open with the people in it. Catch Me Up
  summarises a whole thread.
- **Drafts replies** with the local model. It never sends anything itself.
- **Learns from you.** Clicking Done or Not a Task is feedback. A `context.md` says who you are,
  and one-click rules can mute a thread or a sender.
- **Several accounts.** Switch any account off, for example a busy personal Gmail. Nothing from it
  is read.

## Quick start

You need macOS with Apple Mail, Python 3.9+ (the system one is fine, no packages needed) and Ollama.
Raycast is optional.

```bash
git clone https://github.com/JanSmrcka/mailroom.git && cd mailroom
brew install ollama && brew services start ollama
ollama pull gemma4:26b-mlx            # tested model, needs Apple Silicon and ~19 GB RAM

python3 mailroom.py --list-folders    # creates ~/.config/mailroom/config.json, lists your accounts
```

Reading Apple Mail needs **Full Disk Access**: if this ends with a permission error, grant it to your
terminal app. [Full install guide](docs/install.md).

1. **Config.** In `~/.config/mailroom/config.json`, set `model`, `reader` (your name and address)
   and `output_dir` (where the notes go). Put accounts you do not want read into `accounts_off`.
   [All options](docs/configuration.md).
2. **About you.** Copy [`examples/context.example.md`](examples/context.example.md) to
   `~/.config/mailroom/context.md` and say who you are and what matters.
3. **Try it.** `python3 mailroom.py --dry-run` shows what the model would get. `python3 mailroom.py`
   sorts the last 24 hours.
4. **Run it in the background.** `python3 mailroom.py --install` checks mail every minute. Give
   **Full Disk Access** to the Python path it prints: System Settings → Privacy & Security → Full
   Disk Access.
5. **Raycast.** Run `cd raycast && npm install && npm run dev` once.

If something does not work, the **Mailroom Status** command and `~/Library/Logs/mailroom.log` say
why.

## Using it

In Raycast:

- **Mailroom Menu Bar**: open tasks at a glance, the next meeting, and Check Mail Now.
- **Mail Actions**: everything in one list. ↵ marks a task done, ⌘D says it is not a task, ⌘E
  drafts a reply, ⌘J shows the whole mail, ⌘↵ shows all actions.
- **Mail People**: everything open with one person.
- **Mailroom Status**: services, mail accounts on/off, rules, backups.

In Claude Desktop or another MCP client, `mailroom.py mcp` lets you ask what is open and close
tasks from the chat. It is off until you name the accounts it may share ([details](docs/usage.md#claude-desktop-and-other-mcp-clients)).

Every shortcut, the command line and the notes are in [docs/usage.md](docs/usage.md).

## Privacy

- Mail is read read-only and goes only to `ollama_url` (`localhost` by default). The exception is
  the MCP server, if you turn it on: it shares the open tasks of the accounts you name with the MCP
  client. Mailroom never sends mail.
- The database and the notes are plain files that only your account can read. Message bodies are
  deleted after `body_retention_days`.
- Full Disk Access for a Python interpreter is a broad permission.
- A crafted e-mail can still steer the model. Read a mail before you act on its task, and read
  every draft before you send it.

Details, and how to report a vulnerability: [SECURITY.md](SECURITY.md).

## Status

- An early-stage personal project, used daily by its author. Expect rough edges.
- macOS and Apple Mail only for now. It reads Mail's private files, which a macOS update can break.
- Quality depends on the local model, which misses some tasks and invents others.
  `tests/eval_model.py` measures it.
- CLI messages are still in Czech (code comments are English). Names and folders are recognised in
  English and Czech.

## More

- [Install](docs/install.md): requirements, every step, checking that it works.
- [How it works](docs/how-it-works.md): the pipeline and a map of the code.
- [Configuration and model](docs/configuration.md): every option, and the tested setup.
- [Usage](docs/usage.md): all features, shortcuts, the command line, notes and measuring the model.
- [Contributing](CONTRIBUTING.md). Help is wanted with mail connectors (IMAP, Microsoft Graph),
  other local model servers, a UI besides Raycast, packaging, English CLI messages, names and
  folders in more languages, and eval samples. Each has a
  [GitHub issue](https://github.com/JanSmrcka/mailroom/issues).

MIT license, see [LICENSE](LICENSE).
