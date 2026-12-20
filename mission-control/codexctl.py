#!/usr/bin/env python3
"""Development entry point without requiring package installation."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from codex_mission_control.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
