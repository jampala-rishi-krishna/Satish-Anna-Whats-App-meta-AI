"""Create the first ADMIN user (no default admin/password exists in this system).

Usage:
    python scripts/bootstrap_admin.py --email owner@example.com      # prompts for password
    ADMIN_EMAIL=... ADMIN_PASSWORD=... python scripts/bootstrap_admin.py
    python scripts/bootstrap_admin.py --email owner@example.com --reset-password
The password is never printed or logged.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

import _bootstrap  # noqa: F401  (sets sys.path / cwd)
from sqlalchemy import func, select

from app.core.constants import StaffRole
from app.core.security import hash_password, validate_password_strength
from app.database.session import dispose_engine, get_session_factory
from app.models import StaffUser


def _read_password() -> str:
    env_pw = os.environ.get("ADMIN_PASSWORD")
    if env_pw:
        return env_pw
    if not sys.stdin.isatty():
        sys.exit("Set ADMIN_PASSWORD or run interactively to be prompted.")
    first = getpass.getpass("Admin password: ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    return first


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", default=os.environ.get("ADMIN_EMAIL"))
    parser.add_argument("--name", default="Administrator")
    parser.add_argument("--reset-password", action="store_true", help="Reset password of an existing admin")
    args = parser.parse_args()
    if not args.email:
        sys.exit("Provide --email or ADMIN_EMAIL.")
    email = args.email.strip().lower()
    password = _read_password()
    try:
        validate_password_strength(password)
    except ValueError as exc:
        sys.exit(f"Weak password: {exc}")

    try:
        async with get_session_factory()() as session:
            existing = await session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == email))
            if existing and not args.reset_password:
                print(f"User {email} already exists. Use --reset-password to change its password.")
                return 1
            if existing:
                existing.password_hash = hash_password(password)
                existing.role, existing.active = StaffRole.ADMIN.value, True
                existing.token_version += 1  # revoke old tokens
                action = "Password reset for"
            else:
                session.add(StaffUser(email=email, full_name=args.name, password_hash=hash_password(password),
                                      role=StaffRole.ADMIN.value, active=True))
                action = "Created admin"
            await session.commit()
            print(f"{action} {email}.")
            return 0
    finally:
        await dispose_engine()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
