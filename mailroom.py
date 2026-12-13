#!/usr/bin/env python3
"""Launcher. The app lives in the mailroom/ package (module overview in mailroom/__init__.py,
commands in mailroom/cli.py). Both the launchd agent and Raycast point at this file."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mailroom.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
