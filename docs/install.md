# Installing Mailroom

Back to the [README](../README.md). The short version is the README's Quick start; this page has
the details.

## Requirements

- macOS with Apple Mail set up and syncing the accounts you want to read.
- Python 3.9 or newer; the system `/usr/bin/python3` is enough. No Python packages are needed.
- [Ollama](https://ollama.com) running as a service (`brew services start ollama`), with a model
  (see [docs/configuration.md](configuration.md#recommended-model)).
- Optional:
  - [Raycast](https://www.raycast.com) and Node.js/npm for the extension;
  - Obsidian for the notes (plain Markdown; tasks use the Tasks plugin format);
  - `terminal-notifier` for notifications that open the e-mail when clicked;
  - Homebrew for starting and stopping Ollama from the UI.

## Steps

```bash
git clone https://github.com/JanSmrcka/mailroom.git && cd mailroom
brew install ollama && brew services start ollama
ollama pull gemma4:26b-mlx           # the recommended model; any Ollama model can be set as "model"

python3 mailroom.py --list-folders   # creates ~/.config/mailroom/config.json; lists accounts and folders
```

Reading `~/Library/Mail` needs **Full Disk Access**. If a manual run ends with a permission error,
grant it to your terminal app; the message names the Python binary involved.

1. **Config.** Edit `~/.config/mailroom/config.json` (or start from
   [`examples/config.example.json`](../examples/config.example.json)). Set at least `model`,
   `reader` (your name and address – the model uses it to tell what is a task for you),
   `accounts_off` (accounts printed by `--list-folders` that must not be read) and `output_dir`.
2. **Context.** Copy [`examples/context.example.md`](../examples/context.example.md) to
   `~/.config/mailroom/context.md` and describe yourself: who you are, what is high priority, what
   is noise. It is appended to the prompt on every run. It changes sorting, it never hides mail;
   what you do not want to see at all belongs in `ignore`.
3. **Dry run.** `python3 mailroom.py --dry-run` prints the messages exactly as the model would get
   them. The model is not called and nothing is recorded.
4. **First run.** `python3 mailroom.py` sorts the last 24 hours (older mail counts as handled) plus
   flagged messages from the last 60 days, and writes the day's note.
5. **Schedule.** `python3 mailroom.py --install` installs the launchd agent `dev.mailroom.agent`
   (`--uninstall` removes it). The agent runs the Python interpreter you used for `--install`, and
   that binary needs Full Disk Access: System Settings → Privacy & Security → Full Disk Access →
   `+` → Cmd+Shift+G → paste the path `--install` prints. Without it launchd cannot read
   `~/Library/Mail`, even if the script works from your terminal. A Homebrew Python changes its
   path with upgrades; grant the access again afterwards.
6. **Raycast.** `cd raycast && npm install && npm run dev` imports the extension; you can stop the
   command afterwards. The extension calls `/usr/bin/python3 ~/.config/mailroom/mailroom.py`, a
   symlink to the launcher that the engine keeps up to date on every run.

## Check that it works

`launchctl kickstart gui/$(id -u)/dev.mailroom.agent`, then read `~/Library/Logs/mailroom.log`.
Mail should be running (or freshly synced) and Ollama must run as a service. The Mailroom Status
command in Raycast shows the state of the agent, Ollama and the model.

All state is in `~/.config/mailroom/` (or `$XDG_CONFIG_HOME/mailroom`): `config.json`,
`context.md`, `mail.db`, `backups/` and the `mailroom.py` symlink.
