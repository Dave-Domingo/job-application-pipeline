"""
Migration 004 — Draft.purpose column
Created: 2026-07-30

Adds a nullable `purpose` column to `drafts`. Existing rows stay NULL
(meaning "a real draft"). Stage 3 (schematic_builder) sample-generation
passes tag every cover-letter draft they write with
purpose="schematic_calibration", so onboarding iteration doesn't sit
indistinguishable from real generation in a user's real draft-version
history (internal design notes (not in this public copy) §4.1).

Base.metadata.create_all() (the pattern every prior migration in this
folder uses) only creates missing tables — it does not alter existing
ones, so `drafts` needs an explicit ALTER TABLE. Guarded by both the
usual SchemaMigration idempotency row and a direct column-existence
check, since a second ALTER TABLE ADD COLUMN on SQLite errors outright
rather than no-op'ing.

Run: python scripts/migrations/004_draft_purpose_column.py
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from datetime import datetime, timezone
from sqlalchemy import text
from api.database import engine, SessionLocal
from api.models import Base, SchemaMigration

SCRIPT_NAME = "004_draft_purpose_column.py"
SCRIPT_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


def already_applied(db) -> bool:
    row = db.query(SchemaMigration).filter_by(script_name=SCRIPT_NAME).first()
    return row is not None


def _column_exists(conn, table: str, column: str) -> bool:
    rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return any(r[1] == column for r in rows)


def run():
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        if already_applied(db):
            print(f"[004] Already applied — skipping.")
            return

        with engine.begin() as conn:
            if not _column_exists(conn, "drafts", "purpose"):
                conn.execute(text("ALTER TABLE drafts ADD COLUMN purpose VARCHAR(64)"))
                print("[004] Added drafts.purpose column.")
            else:
                print("[004] drafts.purpose already exists — skipping ALTER.")

        db.add(SchemaMigration(
            script_name=SCRIPT_NAME,
            script_hash=SCRIPT_HASH,
            applied_at=datetime.now(timezone.utc),
            status="applied",
            notes="Added nullable drafts.purpose column (schematic_calibration tagging).",
        ))
        db.commit()
        print(f"[004] Done. Column added; migration logged.")

    except Exception as e:
        db.rollback()
        print(f"[004] ERROR: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run()
