# How Mailroom works

Back to the [README](../README.md).

## One run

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

## Code map

```
mailroom.py            launcher (the launchd agent and Raycast point at it)
mailroom/
  cli.py               command line
  pipeline.py          one run, from Mail to notifications
  intake.py            which messages are new and go to the model
  mailbox.py           the only way to mail: picks the source, drops accounts that are off
  sources/             mail sources (MailSource); apple_mail.py reads Apple Mail's index
  emlx.py              headers, text and invitations from Apple Mail's .emlx files
  ics.py               meeting invitations (iCalendar): start, time zones, UID
  attachments.py       attachment text (PDF, Word, Excel, RTF/ODT, plain text)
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
  store.py             database schema, the account filter (Scope), pruning
  migrations.py        bringing an older database up to the current layout
  backup.py            daily backups and restore
  ui.py, drafts.py, jobs.py   state and commands for Raycast, drafts, jobs for the agent
  mcp.py               MCP server: open items of the accounts in mcp_accounts, for an MCP client
  directory.py         the per-person view
  feedback.py          feedback from clicks: task precision, eval samples, rule suggestions
  review.py            weekly review note
  agent.py, services.py       launchd agent, Ollama control, health
  people.py            people (a person = an address), names and nicknames
  config.py, text.py   configuration and paths, text helpers
tests/                 test_<area>.py, shared helpers in helpers.py, eval_model.py
raycast/               the Raycast extension (TypeScript)
```
