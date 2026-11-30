"""Headless / browser-mode server entry script compatible with embedded Python runtimes."""

import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.main import main

if __name__ == "__main__":
    sys.exit(main())
