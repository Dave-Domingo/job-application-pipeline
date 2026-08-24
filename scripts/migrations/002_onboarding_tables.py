"""
Migration 002 — Onboarding tables
Created: 2026-07-27

Creates onboarding_sessions and onboarding_candidates in job_pipeline.db
(internal design notes (not in this public copy) §9.9). The model classes were added to
api/models.py earlier, but no migration script or app startup ever ran
Base.metadata.create_all() against the live DB since then — the tables
never actually existed until this script runs. Found while running
the second user's real Phase 5 promotion dry-run: create_session() failed with
"no such table: onboarding_sessions".

Run: python scripts/migrations/002_onboarding_tables.py
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from datetime import datetime, timezone
from api.database import engine, SessionLocal
from api.models import Base, SchemaMigration

SCRIPT_NAME = "002_onboarding_tables.py"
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
            print(f"[002] Already applied — skipping.")
            return

        db.add(SchemaMigration(
            script_name=SCRIPT_NAME,
            script_hash=SCRIPT_HASH,
            applied_at=datetime.now(timezone.utc),
            status="applied",
            notes="Onboarding: onboarding_sessions, onboarding_candidates created.",
        ))
        db.commit()
        print(f"[002] Done. Tables created; migration logged.")

    except Exception as e:
        db.rollback()
        print(f"[002] ERROR: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run()
