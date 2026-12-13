"""Mail summaries from Apple Mail with a local model (Ollama) → SQLite → Obsidian.

No dependencies, Python 3.9+. Mail text goes over the network only to the model at `ollama_url` (see SECURITY.md).
The source of truth is ~/.config/mailroom/mail.db; Obsidian notes and the Raycast state are generated from it.

How a run flows (pipeline.run):

    intake            which messages are new (by Message-ID) and should go to the model
    mailbox, emlx     reading Mail (index + .emlx files)
    ics, attachments  invitations (iCalendar) and attachment text
    folders           which folders are read
    rules             one-click rules that tag messages (muted thread, sender)
    prompts, llm      what is said to the model and how to talk to it
    summarize         the model sorts e-mails in batches; its reply is checked
    ingest            saving the result to the database (tasks, notes, waiting, invitations)
    tracking          what happens on its own: mark after a reply, removed flag, past meeting
    waiting           waiting for a reply: the model judges whether that person really replied
    notes             Obsidian notes from the database, and ticks read back
    notifications     notifications and the morning digest
    meetings          meetings from Calendar and what is pending with attendees
    store             schema, the account filter (Scope), cleanup of the database
    migrations        bringing an older database up to the current layout
    backup            daily backups and restore

Around it:

    cli               command line (entry: mailroom.py)
    ui                state and commands for Raycast
    drafts, jobs      reply drafts, on-demand thread summary (job queue for the agent)
    directory         view by people: what I have with whom
    feedback          feedback from clicks: task precision, samples for measuring, rule suggestions
    review            weekly review into notes
    agent, services   launchd agent, Ollama control, operational health
    config, text      configuration and paths, text handling
    people            people (person = address), names and salutations

The agent runs every minute: as long as nothing changes in Mail, it only does the time-driven work (pipeline.tick).

Messages are passed between modules as dicts (keys: see mailbox.fetch_messages). An error meant for
the user is a SystemExit with a Czech message; cli stores it and shows it in the UI.
"""
