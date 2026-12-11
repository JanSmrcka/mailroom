#!/usr/bin/env python3
"""Spouštěč. Aplikace žije v balíčku mailroom/ (přehled modulů v mailroom/__init__.py,
příkazy v mailroom/cli.py). Na tento soubor míří launchd agent i Raycast."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mailroom.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
