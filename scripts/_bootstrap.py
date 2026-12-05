"""Shared helper so `python scripts/<name>.py` works from any directory."""

from __future__ import annotations

import os
import sys

BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)
os.chdir(BACKEND_ROOT)  # so .env and relative paths (prompt file, sqlite) resolve
