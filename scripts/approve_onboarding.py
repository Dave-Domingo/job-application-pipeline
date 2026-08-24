"""
Stage 4 approval action — the minimum viable pairing for the enforcement
check in api/routers/pipeline.py::_require_onboarding_approved(). No HTTP
endpoint on purpose: there's no admin/role concept anywhere in this
codebase, so an API route reachable by any authenticated user would let
someone approve their own account, which is worse than no enforcement at
all. This script requires local/server access instead, sidestepping that
question rather than answering it with a hardcoded username check.

Not the Stage 4 dashboard (internal design notes (not in this public copy) §5) —
that's a real UI for reviewing what got extracted (facts, bullets, skills,
compiled schematic, sample letter) before approving. This is just the
underlying action once that review has happened by whatever means
(reading the files directly, running the check scripts already in this
folder, etc.) — the dashboard would be a nicer wrapper around this same
write, not a replacement for it.

Usage:
    python scripts/approve_onboarding.py <username>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.database import SessionLocal
from api.models import User, OnboardingSession


def approve(username: str) -> None:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            print(f"No user '{username}'.")
            return

        session = db.query(OnboardingSession).filter(
            OnboardingSession.user_id == user.id
        ).first()
        if session is None:
            print(f"'{username}' has no OnboardingSession row — "
                  "never gated in the first place, nothing to approve.")
            return

        print(f"'{username}' current status: {session.status}")
        if session.status == "active":
            print("Already active — nothing to do.")
            return

        session.status = "active"
        db.commit()
        print(f"'{username}' -> active. They can now generate real documents.")
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python scripts/approve_onboarding.py <username>")
        sys.exit(1)
    approve(sys.argv[1])
