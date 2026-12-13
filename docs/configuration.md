# Configuration and model

Back to the [README](../README.md).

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

## Options

| Key | Default | Meaning |
|---|---|---|
| `source` | `apple_mail` | Where mail is read from (`mailroom/sources/`); Apple Mail is the only one so far. |
| `mail_dir` | `~/Library/Mail` | Where Apple Mail keeps its data. |
| `accounts_off` | `[]` | Accounts (names from `--list-folders`, any case) that are not read at all: none of their mail goes to the model, and their items are left out of Raycast, notifications, the morning digest and the weekly review. Also switched in Mailroom Status. An account added to Mail later is read until you switch it off. |
| `mcp_accounts` | `[]` | Accounts whose open items an MCP client may see (`mailroom.py mcp`, see [usage](usage.md#claude-desktop-and-other-mcp-clients)). None by default; a cloud client sends them to its provider. |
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

A value that makes no sense stops the run with a message saying which key is wrong. Two softer cases
keep the agent running and show as a problem in Mailroom Status (and in the terminal when you run it
by hand): a key that is not in this table (a typo, say) is ignored, and an unknown `folders` or
`notify` value falls back to its default.

## Where state is kept

All state is in `~/.config/mailroom/` (or `$XDG_CONFIG_HOME/mailroom`): `config.json`, `context.md`,
`mail.db`, `backups/` and the `mailroom.py` symlink.
