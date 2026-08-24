# scripts/create_user.py
# Create a real login account directly — the replacement for the removed
# self-registration endpoint (2026-08-06 cloud migration). Registration is
# disabled because the app spends real API credits on every use; open
# signup would let anyone who finds the URL run up real charges. This is
# how Joe adds himself, the second user, or any other trusted person.
#
# Usage (interactive, password never shown on screen or in shell history):
#   python scripts/create_user.py <username> <email>
#
# The username becomes a literal filesystem directory name
# (users/{username}/...) — validated the same way the old /register
# endpoint validated it, via pipeline/paths.py::get_user_slug().

import sys
import argparse
import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# This script never goes through api/main.py's startup sequence, so it
# needs its own explicit .env load before importing api.auth (which
# requires JWT_SECRET_KEY to already be in the environment at import time).
from dotenv import load_dotenv
load_dotenv()

from api.database import SessionLocal
from api.models import User
from api.auth import hash_password
from pipeline.paths import get_user_slug


def create_user(username: str, email: str, password: str) -> None:
    try:
        slug = get_user_slug(username)
    except ValueError as e:
        print(f"Invalid username: {e}")
        sys.exit(1)

    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == slug).first():
            print(f"Username '{slug}' is already taken.")
            sys.exit(1)
        if db.query(User).filter(User.email == email).first():
            print(f"Email '{email}' is already registered.")
            sys.exit(1)

        user = User(username=slug, email=email, password_hash=hash_password(password))
        db.add(user)
        db.commit()
        db.refresh(user)
        print(f"Created user '{user.username}' (id={user.id}).")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description="Create a login account directly.")
    parser.add_argument("username", help="Login username — becomes users/{username}/ on disk")
    parser.add_argument("email", help="Email address")
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        print("Passwords did not match.")
        sys.exit(1)
    if len(password) < 8:
        print("Password must be at least 8 characters.")
        sys.exit(1)

    create_user(args.username, args.email, password)


if __name__ == "__main__":
    main()
