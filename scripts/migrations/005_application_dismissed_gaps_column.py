"""
Migration 005 — Application.dismissed_gap_requirements column
Created: 2026-07-31

Adds a nullable `dismissed_gap_requirements` column to `applications` — a
JSON list of hard-requirement strings the user has explicitly marked "not
applicable" for that application, so gap_analyzer's flagged gaps can be
dismissed without a durable inventory write (docs/phase6... gap-answer
write-back mechanism, v1 scope). Existing rows stay NULL (no gaps
dismissed yet).

Base.metadata.create_all() only creates missing tables — it does not alter
existing ones, so `applications` needs an explicit ALTER TABLE. Guarded by
both the usual SchemaMigration idempotency row and a direct column-existence
check, since a second ALTER TABLE ADD COLUMN on SQLite errors outright
rather than no-op'ing (same pattern as 004_draft_purpose_column.py).

Run: python scripts/migrations/005_application_dismissed_gaps_column.py
"""
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from datetime import datetime, timezone
from sqlalchemy import text
from api.database import engine, SessionLocal
from api.models import Base, SchemaMigration

SCRIPT_NAME = "005_application_dismissed_gaps_column.py"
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
            print(f"[005] Already applied — skipping.")
            return

        with engine.begin() as conn:
            if not _column_exists(conn, "applications", "dismissed_gap_requirements"):
                conn.execute(text("ALTER TABLE applications ADD COLUMN dismissed_gap_requirements TEXT"))
                print("[005] Added applications.dismissed_gap_requirements column.")
            else:
                print("[005] applications.dismissed_gap_requirements already exists — skipping ALTER.")

        db.add(SchemaMigration(
            script_name=SCRIPT_NAME,
            script_hash=SCRIPT_HASH,
            applied_at=datetime.now(timezone.utc),
            status="applied",
            notes="Added nullable applications.dismissed_gap_requirements column (gap-response v1).",
        ))
        db.commit()
        print(f"[005] Done. Column added; migration logged.")

    except Exception as e:
        db.rollback()
        print(f"[005] ERROR: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    run()
