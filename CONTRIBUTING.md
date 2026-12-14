# Contributing to Mailroom

Contributions are welcome – code, eval samples, translations, bug reports. The areas where help
matters most are listed in the [README](README.md#more) and as GitHub issues. Issues and
pull requests in English are preferred.

## The hard rule

**Never commit or post personal mail data.** No real e-mails, no `mail.db` or backups, no
`config.json`, no `context.md`, no generated notes, no log excerpts with real senders or subjects.
This applies to commits, issues, pull requests and test fixtures alike. Use fictional people
(Alice, Bob) and `example.com`. `.gitignore` is a safety net, not a substitute for checking.

## Development setup

The engine has no dependencies: clone the repository and you can run it. It must keep working on
Python 3.9 (the system Python on macOS), so run the tests with both your Python and `/usr/bin/python3`:

```bash
python3 -m unittest discover -s tests
/usr/bin/python3 -m unittest discover -s tests
```

The Raycast extension needs a recent Node.js (the tests run the TypeScript sources directly with
`node --test`):

```bash
cd raycast && npm install && npm test && npx tsc --noEmit
```

Both suites must pass before you open a pull request. GitHub Actions runs them on macOS (Python 3.9
and 3.13, Node 22) for every pull request and every push to `main`.

## How the tests isolate themselves

The tests run without Mail, without a model and without the launchd agent, and they never touch
your real data. `tests/helpers.py` provides two base classes:

- `StoreCase` – an empty database in a temporary directory (`config.CONFIG_DIR` is redirected
  there), notes written into the same directory. Notifications and `llm.chat` are replaced by
  recorders (`self.notified`, `self.prompts`). `self.save(batch, **lists)` stores a run with a given
  model answer.
- `PipelineCase` – a whole run over a made-up mailbox. `self.inbox` holds the messages "in Mail",
  the fake model answers by subject (`self.tasks`, `self.asks`), and `self.run_at(now)` runs the
  pipeline the way the agent does.

Helpers such as `mail()`, `invitation()`, `summary()`, `action()` and `write_emlx()` build messages,
model answers and `.emlx` files. A new test should use these and must not read `~/Library/Mail`,
`~/.config/mailroom` or call Ollama. Only `tests/eval_model.py` and `tests/eval_injection.py` talk to a real model,
and they are not part of the unit tests.

In `raycast/`, the logic lives in modules without Raycast imports (`pure.ts`, `plan.ts`, `dates.ts`,
`launch.ts`, `keys.ts`) so that it can be tested with plain Node. `tests/keys.test.ts` checks the
shortcut table, including the keys Raycast reserves for itself.

## Code layout and conventions

The module map is in `mailroom/__init__.py` and in [docs/how-it-works.md](docs/how-it-works.md). Conventions you can see in the code:

- **Small modules by responsibility.** One module does one thing and stays under roughly 300 lines.
  When a module grows past that, split it rather than extend it.
- **Standard library only**, Python 3.9 syntax (`from __future__ import annotations` is used
  throughout).
- **Messages are dicts** passed between modules; the keys are documented in
  `sources.Message` (a `TypedDict`, for type hints only); mail is read only through `mailbox.py`.
- **User-facing errors are `SystemExit`** with a message. `cli.py` stores a failed run and the UI
  shows it; do not let a raw traceback be the user's only information.
- **The database is the source of truth.** Notes and the UI state are generated from it. The schema is
  in `store.py`, migrations in `migrations.py`; a new column goes into `ADDED_COLUMNS` so older databases
  get it.
- **The UI never reads Mail.** Raycast calls commands from `cli.py`, which answer with JSON from
  `ui.py`. Work that needs Mail goes through `jobs.py` and is done by the agent.
- **Neither mail nor model output is trusted.** `ingest.py` has the last word over the model. Text
  from the model or from mail is shown only through `text.plain` / `text.md_text` / `notes.md`.
  Bodies and attachments reach the model only through `text.quoted`, header fields through
  `text.field`, and a model answer is read with `llm.parse`. Keep it that way when you add a
  feature, and add a case to `tests/test_security.py`. What is and is not protected is in
  [`SECURITY.md`](SECURITY.md).
- **Tests** are named `tests/test_<area>.py`, and a test name is a sentence saying what must hold.
- Comments are in English. CLI messages are still in Czech; translating them is an open task.

## Changing prompts

The prompts in `mailroom/prompts.py` are tuned against `tests/eval_model.py`. Any change to a
prompt, to the answer schema or to how e-mails are formatted for the model must be measured:

```bash
python3 tests/eval_model.py          # before and after your change
python3 tests/eval_model.py --mine   # optional: on your own judged mail
python3 tests/eval_injection.py      # for changes that touch prompt injection (#9)
```

Put the before/after score and the model name into the pull request. Do not paste output of
`--mine` – it contains your subjects. If your change fixes a case the samples do not cover, add a
fictional sample to `tests/samples.json` (fields: `expect` = `action` / `important` / `fyi` /
`none`, `from`, `subject`, `body`, and optionally `to`, `cc`, `sent`, `bulk`, `flagged`,
`attachment`, `invite`, `due`, `waiting`, `promise`, `forbid` – see `eval_model.py` for what each
one checks).

## Security issues

Do not open a public issue for a vulnerability; follow [`SECURITY.md`](SECURITY.md). An e-mail
that gets past the prompt-injection mitigations – one that makes the model create a task, raise a
priority, close a waiting entry or put a link into a draft – is worth reporting the same way.

## Pull requests

- Keep a pull request to one topic and describe what changed in behaviour.
- Add or adjust tests for the behaviour you change.
- Update [docs/usage.md](docs/usage.md) or [docs/configuration.md](docs/configuration.md) when you add a command, a config option or a shortcut.
