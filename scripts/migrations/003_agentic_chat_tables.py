"""
Migration 003 — Agentic chat tables
Created: 2026-07-29

Creates agentic_chat_sessions and agentic_chat_turns in job_pipeline.db
(internal design notes (not in this public copy) §3). First real DB backing for the turn-based
chat architecture — Phase 6 Stage 2 (inventory_intake) is the first
session_type to use it; the mechanism it writes through
(pipeline/onboarding_promotion.py::promote_confirmed_turns,
sync_session_status) was already built and proof-run against real code
before this migration existed (internal design notes (not in this public copy)
§8.2).

Run: python scripts/migrations/003_agentic_chat_tables.py
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from datetime import datetime, timezone
from api.database import engine, SessionLocal
from api.models import Base, SchemaMigration

SCRIPT_NAME = "003_agentic_chat_tables.py"
SCRIPT_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


def already_applied(db) -> bool:
    row = db.query(SchemaMigration).filter_by(script_name=SCRIPT_NAME).first()
    return row is not None


def run():
    # Create all new tables (idempotent — skips tables that already exist)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        if already_applied(db):
            print(f"[003] Already applied — skipping.")
            return

        db.add(SchemaMigration(
            script_name=SCRIPT_NAME,
            script_hash=SCRIPT_HASH,
            applied_at=datetime.now(timezone.utc),
            status="applied",
            notes="Agentic chat: agentic_chat_sessions, agentic_chat_turns created.",
        ))
        db.commit()
        print(f"[003] Done. Tables created; migration logged.")

    except Exception as e:
        db.rollback()
        print(f"[003] ERROR: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run()
