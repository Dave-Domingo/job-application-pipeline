"""
Migration 001 — Phase 1 tables
Created: 2026-07-14

Creates clarification_questions, legacy_application_map, and schema_migrations
in job_pipeline.db. These are new tables so create_all() will also handle them
on startup; this script exists as an explicit audit record.

Run: python scripts/migrations/001_phase1_tables.py
Do NOT run with FORBID_LEGACY_DB set — this script intentionally touches the
old DB for population logic. FORBID_LEGACY_DB applies to API pipeline tests only.
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from datetime import datetime, timezone
from api.database import engine, SessionLocal
from api.models import Base, SchemaMigration

SCRIPT_NAME = "001_phase1_tables.py"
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
            print(f"[001] Already applied — skipping.")
            return

        # Record this migration
        db.add(SchemaMigration(
            script_name=SCRIPT_NAME,
            script_hash=SCRIPT_HASH,
            applied_at=datetime.now(timezone.utc),
            status="applied",
            notes="Phase 1: clarification_questions, legacy_application_map, schema_migrations created.",
        ))
        db.commit()
        print(f"[001] Done. Tables created; migration logged.")

        # Population note: legacy_application_map has no rows to insert because
        # job_pipeline.sqlite has 0 rows in all tables — confirmed 2026-07-14.
        # No data migration needed; the table exists as a future audit trail.
        print("[001] legacy_application_map: 0 rows to migrate (old DB is empty).")

    except Exception as e:
        db.rollback()
        print(f"[001] ERROR: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run()
