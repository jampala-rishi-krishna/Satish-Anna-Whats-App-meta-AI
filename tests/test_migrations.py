"""Alembic migrations run cleanly (upgrade -> check -> downgrade) on a fresh database."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": db_url, "APP_ENV": "test"}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=120)


def test_migration_upgrade_check_downgrade():
    with tempfile.TemporaryDirectory() as tmp:
        url = f"sqlite+aiosqlite:///{(Path(tmp) / 'mig.db').as_posix()}"
        up = _alembic(url, "upgrade", "head")
        assert up.returncode == 0, up.stderr
        check = _alembic(url, "check")
        assert check.returncode == 0, check.stdout + check.stderr
        assert "No new upgrade operations detected" in check.stdout + check.stderr
        down = _alembic(url, "downgrade", "base")
        assert down.returncode == 0, down.stderr
