# Using Mailroom

Back to the [README](../README.md).

## Features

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
- Waiting for reply: what you asked of whom, taken from your sent mail. An entry ends when someone
  writes in the thread – that person, or a colleague who did it for them – and the model confirms
  the question was answered (a decision or a plan for when it gets done counts too). Overdue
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

## Raycast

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

## Command line

```bash
python3 mailroom.py                      # sort mail that arrived since the last run
python3 mailroom.py --hours 48           # re-summarise a fixed window (tasks are left alone)
python3 mailroom.py items                # state as JSON: tasks, invitations, waiting, meetings, health
python3 mailroom.py run-status           # only when the agent last ran and its error (cheap)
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

## Claude Desktop and other MCP clients

`mailroom.py mcp` is an [MCP](https://modelcontextprotocol.io) server, so you can ask an assistant
"what do I have to do today?" and close tasks from the chat. It offers three tools:
- `open_items`: tasks, snoozed tasks, promises, invitations, upcoming dates and the replies you
  wait for;
- `set_status`: done, not a task, reopen, undo;
- `snooze`.

**Nothing is shared until you name accounts** in `mcp_accounts`, for example `["Work"]`. Only open
items of those accounts go out, and only the task text, kind, dates, priority, sender name and
thread title. Bodies, excerpts, quotes, e-mail addresses (also in place of a missing name), account
names, links and thread summaries never do. A cloud
client (Claude Desktop) sends what it gets to its provider, so name only accounts whose mail you
may share with that service.

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "mailroom": {
      "command": "/usr/bin/python3",
      "args": ["/Users/YOU/.config/mailroom/mailroom.py", "mcp"]
    }
  }
}
```

The server reads only the database, not Mail, so it needs no Full Disk Access. It reads the config
on every call: switching an account off, or removing it from `mcp_accounts`, applies at once.

## Notes

One note per day, `<output_dir>/YYYY-MM-DD Mail summary.md`, with front matter (`type: note`, tag
`mailroom`, `messages`, `model`) and one `## HH:MM` block per run. The note is **regenerated from
the database** on every run and status change, so manual edits are lost. The exception: ticking a
task's checkbox in Obsidian is read back into the database (task lines end with a `^ms<ID>` block
id). The weekly review is written to `<year>-W<week> Mail review.md`.

## Measuring the model

```bash
python3 tests/eval_model.py          # fictional mails from tests/samples.json, real model from your config
python3 tests/eval_model.py --mine   # your own mail: e-mails you judged in the UI (done / not a task)
python3 tests/eval_injection.py      # how far an instruction buried in a long mail gets (see SECURITY.md)
```

The script prints where the model put each mail, what was expected and the score; on the samples it
also checks due dates, waiting-for entries, promises and injected text, with `--mine` it prints task
precision. Run it after every change to the prompts, `context.md` or the model. Your own samples
never leave the database.
