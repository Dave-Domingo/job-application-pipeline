# pipeline/db.py
# Core database module for the Job Application Pipeline.
# Contains schema definitions and all CRUD functions.
# All other pipeline modules import from here.
#
# Schema version: 2.0
# Rebuilt in Milestone 12a to support batch operations, full application
# status tracking, and BI-ready relational keys.

import os
import sqlite3
import json
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime

DB_PATH = Path(__file__).parent.parent / "data" / "job_pipeline.sqlite"

# ==============================================================================
# VALID STATUS VOCABULARY
# ==============================================================================

VALID_STATUSES = [
    "intake_complete",
    "parsed_jd_complete",
    "fit_scored",
    "source_retrieval_complete",
    "draft1_complete",
    "gap_analysis_complete",
    "clarification_needed",
    "clarification_answered",
    "ready_for_draft2",
    "draft2_complete",
    "independent_review_complete",
    "draft3_complete",
    "audit_complete",
    "cover_letter_brief_complete",
    "cover_letter_plan_complete",
    "cover_letter_plan_validated",
    "waiting_for_opening_selection",
    "opening_selected",
    "cover_letter_complete",
    "cover_letter_review_pending",
    "cover_letter_review_submitted",
    "cover_letter_revised",
    "cover_letter_replan_required",
    "custom_answers_complete",
    "custom_answers_written",
    "resume_rendered",
    "cover_letter_rendered",
    "review_package_complete",
    "submitted",
    "skipped_low_fit",
    "skipped_hard_gap",
    "manual_review_skip",
    "deprioritized",
    "error",
]


# ==============================================================================
# CONNECTION
# ==============================================================================

def get_connection() -> sqlite3.Connection:
    """Open and return a connection to the legacy SQLite database.

    Set FORBID_LEGACY_DB=1 when running API pipeline tests to turn any
    accidental call here into a hard failure. Do NOT set it when running
    migration scripts, which intentionally read this file.
    """
    if os.environ.get("FORBID_LEGACY_DB"):
        raise RuntimeError(
            "Legacy DB access forbidden in API path (FORBID_LEGACY_DB is set). "
            "This call site has not been migrated to the new DB yet."
        )
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def legacy_connection():
    """Context manager for legacy DB connections. Guarantees conn.close() on exit,
    preventing Windows file-lock leaks that caused intermittent write errors."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def now() -> str:
    """Return current UTC timestamp as ISO string."""
    return datetime.utcnow().isoformat()


# ==============================================================================
# SCHEMA INITIALIZATION
# ==============================================================================

def initialize_database():
    """Create all tables if they do not already exist."""
    conn = get_connection()
    cursor = conn.cursor()

    # batches
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS batches (
            batch_id        TEXT PRIMARY KEY,
            batch_date      TEXT,
            batch_notes     TEXT,
            total_jobs      INTEGER DEFAULT 0,
            created_at      TEXT DEFAULT (datetime('now')),
            updated_at      TEXT DEFAULT (datetime('now'))
        )
    """)

    # jobs
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            job_id          TEXT PRIMARY KEY,
            company_name    TEXT NOT NULL,
            job_title       TEXT NOT NULL,
            job_url         TEXT,
            jd_text         TEXT,
            source          TEXT,
            salary_min      REAL,
            salary_max      REAL,
            location        TEXT,
            date_found      TEXT,
            created_at      TEXT DEFAULT (datetime('now')),
            updated_at      TEXT DEFAULT (datetime('now'))
        )
    """)

    # applications
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            application_id              TEXT PRIMARY KEY,
            batch_id                    TEXT,
            job_id                      TEXT NOT NULL,
            company_name                TEXT,
            job_title                   TEXT,
            role_family                 TEXT,
            sub_family                  TEXT,
            fit_score                   REAL,
            priority_score              REAL,
            screen_success_score        REAL,
            tailoring_efficiency_score  REAL,
            fit_category                TEXT,
            generation_status           TEXT DEFAULT 'intake_complete',
            last_completed_node         TEXT,
            next_node                   TEXT,
            cover_letter_required       INTEGER DEFAULT 0,
            cover_letter_type           TEXT DEFAULT 'none',
            custom_questions_json       TEXT,
            notes                       TEXT,
            company_signal_type         TEXT,
            company_signal_text         TEXT,
            company_signal_source       TEXT,
            company_signal_auto_curated INTEGER DEFAULT 0,
            follow_up_date              TEXT,
            final_output_path           TEXT,
            created_at                  TEXT DEFAULT (datetime('now')),
            updated_at                  TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (batch_id) REFERENCES batches (batch_id),
            FOREIGN KEY (job_id)   REFERENCES jobs (job_id)
        )
    """)

    # parsed_jds
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parsed_jds (
            parsed_jd_id    TEXT PRIMARY KEY,
            application_id  TEXT NOT NULL,
            job_id          TEXT NOT NULL,
            batch_id        TEXT,
            role_family     TEXT,
            sub_family      TEXT,
            confidence      TEXT,
            seniority_level TEXT,
            parsed_json     TEXT,
            parsing_method  TEXT DEFAULT 'deterministic',
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # fit_scores
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fit_scores (
            score_id                    TEXT PRIMARY KEY,
            application_id              TEXT NOT NULL,
            job_id                      TEXT NOT NULL,
            batch_id                    TEXT,
            fit_score                   REAL,
            fit_category                TEXT,
            salary_score                REAL,
            salary_band                 TEXT,
            screen_success_score        REAL,
            tailoring_efficiency_score  REAL,
            priority_score              REAL,
            recommended_action          TEXT,
            scores_json                 TEXT,
            scoring_method              TEXT DEFAULT 'deterministic',
            created_at                  TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # retrieved_blocks
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS retrieved_blocks (
            retrieval_id        TEXT PRIMARY KEY,
            application_id      TEXT NOT NULL,
            job_id              TEXT NOT NULL,
            batch_id            TEXT,
            primary_block_ids   TEXT,
            alternate_block_ids TEXT,
            slot_allocation     TEXT,
            coverage_summary    TEXT,
            retrieval_json      TEXT,
            retrieval_method    TEXT DEFAULT 'deterministic',
            created_at          TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # drafts
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS drafts (
            draft_id        TEXT PRIMARY KEY,
            application_id  TEXT NOT NULL,
            job_id          TEXT NOT NULL,
            batch_id        TEXT,
            draft_type      TEXT,
            draft_version   INTEGER,
            total_bullets   INTEGER,
            rule_violations INTEGER DEFAULT 0,
            draft_json      TEXT,
            file_path       TEXT,
            status          TEXT DEFAULT 'generated',
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # gap_reports
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gap_reports (
            gap_report_id           TEXT PRIMARY KEY,
            application_id          TEXT NOT NULL,
            job_id                  TEXT NOT NULL,
            batch_id                TEXT,
            covered_count           INTEGER DEFAULT 0,
            weak_count              INTEGER DEFAULT 0,
            missing_count           INTEGER DEFAULT 0,
            needs_user_input        INTEGER DEFAULT 0,
            questions_count         INTEGER DEFAULT 0,
            gap_report_json         TEXT,
            created_at              TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # clarification_questions
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS clarification_questions (
            question_id             TEXT PRIMARY KEY,
            question_group_id       TEXT,
            batch_id                TEXT,
            application_id          TEXT NOT NULL,
            job_id                  TEXT NOT NULL,
            company                 TEXT,
            role_title              TEXT,
            jd_requirement          TEXT,
            gap_type                TEXT,
            question_text           TEXT,
            suggested_default       TEXT,
            answer_scope            TEXT DEFAULT 'application_specific',
            status                  TEXT DEFAULT 'pending',
            answer_text             TEXT,
            apply_to_similar        INTEGER DEFAULT 0,
            created_at              TEXT DEFAULT (datetime('now')),
            answered_at             TEXT,
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # audit_reports
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_reports (
            audit_id        TEXT PRIMARY KEY,
            application_id  TEXT NOT NULL,
            job_id          TEXT NOT NULL,
            batch_id        TEXT,
            severity        TEXT,
            issue_type      TEXT,
            claim_text      TEXT,
            evidence        TEXT,
            resolution      TEXT DEFAULT 'pending',
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # pending_master_updates
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pending_master_updates (
            pending_id      TEXT PRIMARY KEY,
            application_id  TEXT,
            batch_id        TEXT,
            update_type     TEXT,
            proposed_text   TEXT,
            source_context  TEXT,
            status          TEXT DEFAULT 'pending',
            approved_text   TEXT,
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # run_logs
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS run_logs (
            run_id          TEXT PRIMARY KEY,
            application_id  TEXT,
            batch_id        TEXT,
            node_name       TEXT,
            status          TEXT,
            model_used      TEXT,
            input_tokens    INTEGER,
            output_tokens   INTEGER,
            cost_estimate   REAL,
            error_message   TEXT,
            created_at      TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (application_id)
        )
    """)

    # Migrations — add columns to existing tables that predate schema additions
    _migrations = [
        "ALTER TABLE applications ADD COLUMN company_signal_type TEXT",
        "ALTER TABLE applications ADD COLUMN company_signal_text TEXT",
        "ALTER TABLE applications ADD COLUMN company_signal_source TEXT",
        "ALTER TABLE applications ADD COLUMN company_signal_auto_curated INTEGER DEFAULT 0",
        # Submission tracking is a separate axis from generation_status —
        # pipeline progress and "did the employer receive this" can diverge
        # (e.g. revising a cover letter after submission). Kept as distinct
        # columns rather than overloading the "submitted" value already in
        # the generation_status enum.
        "ALTER TABLE applications ADD COLUMN submission_status TEXT DEFAULT 'not_submitted'",
        "ALTER TABLE applications ADD COLUMN submitted_at TEXT",
        "ALTER TABLE applications ADD COLUMN submission_note TEXT",
    ]

    # jobs-table migrations — salary_min/salary_max live on jobs, not
    # applications, so salary_source belongs there too.
    _job_migrations = [
        # Distinguishes a posted salary (fact from the JD) from an
        # estimated one (model guess when the JD didn't state a range) —
        # without forking salary_min/salary_max into separate field sets,
        # since every existing consumer (fit_scorer, dashboard displays)
        # already reads those two columns directly.
        "ALTER TABLE jobs ADD COLUMN salary_source TEXT DEFAULT 'unknown'",
    ]
    for stmt in _job_migrations:
        try:
            cursor.execute(stmt)
        except Exception:
            pass  # column already exists
    for stmt in _migrations:
        try:
            cursor.execute(stmt)
        except Exception:
            pass  # column already exists

    conn.commit()
    conn.close()
    print("Database initialized successfully.")
    print("Tables created: batches, jobs, applications, parsed_jds, fit_scores,")
    print("                retrieved_blocks, drafts, gap_reports,")
    print("                clarification_questions, audit_reports,")
    print("                pending_master_updates, run_logs")


# ==============================================================================
# BATCH FUNCTIONS
# ==============================================================================

def generate_batch_id(date_str: str = None) -> str:
    """
    Generate a new unique batch_id using date + sequence number.
    Format: YYYY-MM-DD_batch_NNN
    """
    if not date_str:
        date_str = datetime.utcnow().strftime("%Y-%m-%d")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT batch_id FROM batches WHERE batch_id LIKE ? ORDER BY batch_id DESC LIMIT 1",
        (f"{date_str}_batch_%",)
    )
    row = cursor.fetchone()
    conn.close()

    if row:
        last = row["batch_id"]
        try:
            seq = int(last.split("_batch_")[-1]) + 1
        except ValueError:
            seq = 1
    else:
        seq = 1

    return f"{date_str}_batch_{seq:03d}"


def create_batch(batch_id: str, batch_notes: str = None) -> str:
    """Create a new batch record. Returns the batch_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR IGNORE INTO batches (batch_id, batch_date, batch_notes)
        VALUES (?, ?, ?)
    """, (batch_id, batch_id.split("_batch_")[0], batch_notes))
    conn.commit()
    conn.close()
    return batch_id


def get_batch(batch_id: str) -> dict | None:
    """Return a batch record by batch_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def update_batch_counts(batch_id: str):
    """Update total_jobs count for a batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE batches
        SET total_jobs = (
            SELECT COUNT(*) FROM applications WHERE batch_id = ?
        ),
        updated_at = ?
        WHERE batch_id = ?
    """, (batch_id, now(), batch_id))
    conn.commit()
    conn.close()


def get_batch_status_counts(batch_id: str) -> dict:
    """Return status counts for all applications in a batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT generation_status, COUNT(*) as count
        FROM applications
        WHERE batch_id = ?
        GROUP BY generation_status
        ORDER BY count DESC
    """, (batch_id,))
    rows = cursor.fetchall()
    conn.close()
    return {row["generation_status"]: row["count"] for row in rows}


def get_all_batches() -> list:
    """Return all batch records ordered by creation date."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM batches ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


# ==============================================================================
# JOB FUNCTIONS
# ==============================================================================

def insert_job(job_id, company_name, job_title, job_url=None, jd_text=None,
               source=None, salary_min=None, salary_max=None,
               location=None, date_found=None, salary_source="unknown"):
    """Insert a new job record."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO jobs (job_id, company_name, job_title, job_url, jd_text,
                          source, salary_min, salary_max, location, date_found,
                          salary_source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (job_id, company_name, job_title, job_url, jd_text,
          source, salary_min, salary_max, location, date_found, salary_source))
    conn.commit()
    conn.close()


def get_job(job_id: str) -> dict | None:
    """Return a job record by job_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_jobs() -> list:
    """Return all job records."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM jobs ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


# ==============================================================================
# APPLICATION FUNCTIONS
# ==============================================================================

def insert_application(application_id, job_id, batch_id,
                        company_name=None, job_title=None,
                        cover_letter_required=False,
                        cover_letter_type="none",
                        custom_questions_json=None,
                        notes=None,
                        company_signal_type=None,
                        company_signal_text=None,
                        company_signal_source=None,
                        company_signal_auto_curated=False):
    """Insert a new application record linked to a job and batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO applications (
            application_id, batch_id, job_id, company_name, job_title,
            cover_letter_required, cover_letter_type,
            custom_questions_json, notes,
            company_signal_type, company_signal_text,
            company_signal_source, company_signal_auto_curated,
            generation_status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'intake_complete')
    """, (application_id, batch_id, job_id, company_name, job_title,
          int(cover_letter_required), cover_letter_type,
          custom_questions_json, notes,
          company_signal_type, company_signal_text,
          company_signal_source, int(company_signal_auto_curated)))
    conn.commit()
    conn.close()


def get_application(application_id: str) -> dict | None:
    """Return an application record by application_id."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM applications WHERE application_id = ?",
        (application_id,)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_job_salary(job_id: str) -> dict | None:
    """
    Returns salary_min/salary_max/salary_source for a job (M91, 2026-06-30).
    Real gap caught live: this data is captured at intake and stored on
    jobs (not applications - applications.salary_source is a separate,
    unused column), but nothing in Application Detail ever surfaced it -
    Joe had no visibility into whether a salary figure was posted or
    estimated without going around the dashboard entirely.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT salary_min, salary_max, salary_source FROM jobs WHERE job_id = ?",
        (job_id,)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_applications_by_batch(batch_id: str) -> list:
    """Return all applications in a batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM applications WHERE batch_id = ? ORDER BY created_at",
        (batch_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_applications_by_status(batch_id: str, status: str) -> list:
    """Return applications in a batch with a specific status."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM applications
        WHERE batch_id = ? AND generation_status = ?
        ORDER BY priority_score DESC
    """, (batch_id, status))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def update_application_status(application_id: str, status: str,
                               last_completed_node: str = None,
                               next_node: str = None):
    """Update application generation status and node tracking."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Must be one of {VALID_STATUSES}")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET generation_status = ?,
            last_completed_node = COALESCE(?, last_completed_node),
            next_node = ?,
            updated_at = ?
        WHERE application_id = ?
    """, (status, last_completed_node, next_node, now(), application_id))
    conn.commit()
    conn.close()


def update_cover_letter_requirement(application_id: str, cover_letter_required: bool,
                                     cover_letter_type: str):
    """
    Retroactively mark an application as needing (or not needing) a
    cover letter, after intake. Real gap caught live (Joe, 2026-06-28):
    bulk/auto intake extracts cover_letter_required automatically, but
    there was never a way to correct it after the fact - if the
    extraction got it wrong, or the JD genuinely didn't state it and the
    application had already moved past the resume stage without one,
    there was no path back to add a cover letter requirement
    retroactively.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET cover_letter_required = ?,
            cover_letter_type = ?,
            updated_at = ?
        WHERE application_id = ?
    """, (1 if cover_letter_required else 0, cover_letter_type, now(), application_id))
    conn.commit()
    conn.close()


def mark_submitted(application_id: str, note: str = None):
    """
    Record that an application was submitted to the employer. Separate
    from generation_status — submission is a fact about the world, not a
    pipeline stage, so it can be set (or the application can be revised
    afterward) independent of where generation_status sits.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET submission_status = 'submitted',
            submitted_at = ?,
            submission_note = ?,
            updated_at = ?
        WHERE application_id = ?
    """, (now(), note, now(), application_id))
    conn.commit()
    conn.close()


def unmark_submitted(application_id: str):
    """Revert a submission mark — e.g. it was set in error."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET submission_status = 'not_submitted',
            submitted_at = NULL,
            submission_note = NULL,
            updated_at = ?
        WHERE application_id = ?
    """, (now(), application_id))
    conn.commit()
    conn.close()


def update_final_output_path(application_id: str, path: str):
    """Set final_output_path on an application record (review package manifest path)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET final_output_path = ?,
            updated_at = ?
        WHERE application_id = ?
    """, (path, now(), application_id))
    conn.commit()
    conn.close()


def update_application_scores(application_id: str, fit_score: float,
                               priority_score: float, screen_success_score: float,
                               tailoring_efficiency_score: float,
                               fit_category: str, role_family: str,
                               sub_family: str = None):
    """Update application score fields after fit scoring."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE applications
        SET fit_score = ?,
            priority_score = ?,
            screen_success_score = ?,
            tailoring_efficiency_score = ?,
            fit_category = ?,
            role_family = ?,
            sub_family = ?,
            updated_at = ?
        WHERE application_id = ?
    """, (fit_score, priority_score, screen_success_score,
          tailoring_efficiency_score, fit_category, role_family,
          sub_family, now(), application_id))
    conn.commit()
    conn.close()


def get_all_applications() -> list:
    """Return all application records."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM applications ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


# ==============================================================================
# PARSED JD FUNCTIONS
# ==============================================================================

def save_parsed_jd(parsed_jd_id: str, application_id: str, job_id: str,
                   batch_id: str, parsed_dict: dict):
    """Save parsed JD output to database."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR REPLACE INTO parsed_jds (
            parsed_jd_id, application_id, job_id, batch_id,
            role_family, sub_family, confidence, seniority_level,
            parsed_json, parsing_method
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        parsed_jd_id, application_id, job_id, batch_id,
        parsed_dict.get("role_family"),
        parsed_dict.get("sub_family"),
        parsed_dict.get("confidence"),
        parsed_dict.get("seniority_level"),
        json.dumps(parsed_dict),
        parsed_dict.get("parsing_method", "deterministic"),
    ))
    conn.commit()
    conn.close()


def get_parsed_jd(application_id: str) -> dict | None:
    """Return the parsed JD for an application."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM parsed_jds WHERE application_id = ?",
        (application_id,)
    )
    row = cursor.fetchone()
    conn.close()
    if row:
        result = dict(row)
        result["parsed_dict"] = json.loads(result["parsed_json"])
        return result
    return None


# ==============================================================================
# FIT SCORE FUNCTIONS
# ==============================================================================

def save_fit_score(score_id: str, application_id: str, job_id: str,
                   batch_id: str, scores_dict: dict):
    """Save fit score output to database."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR REPLACE INTO fit_scores (
            score_id, application_id, job_id, batch_id,
            fit_score, fit_category, salary_score, salary_band,
            screen_success_score, tailoring_efficiency_score,
            priority_score, recommended_action,
            scores_json, scoring_method
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        score_id, application_id, job_id, batch_id,
        scores_dict.get("fit_score"),
        scores_dict.get("fit_category"),
        scores_dict.get("salary_score"),
        scores_dict.get("salary_band"),
        scores_dict.get("screen_success_score"),
        scores_dict.get("tailoring_efficiency_score"),
        scores_dict.get("priority_score"),
        scores_dict.get("recommended_action"),
        json.dumps(scores_dict),
        scores_dict.get("scoring_method", "deterministic"),
    ))
    conn.commit()
    conn.close()


# ==============================================================================
# RETRIEVAL FUNCTIONS
# ==============================================================================

def save_retrieval(retrieval_id: str, application_id: str, job_id: str,
                   batch_id: str, retrieval_dict: dict):
    """Save retrieval package to database."""
    conn = get_connection()
    cursor = conn.cursor()
    primary_ids = json.dumps([
        b["block_id"] for b in retrieval_dict.get("selected_resume_blocks", [])
    ])
    alternate_ids = json.dumps([
        b["block_id"] for b in retrieval_dict.get("alternate_blocks", [])
    ])
    cursor.execute("""
        INSERT OR REPLACE INTO retrieved_blocks (
            retrieval_id, application_id, job_id, batch_id,
            primary_block_ids, alternate_block_ids,
            slot_allocation, coverage_summary, retrieval_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        retrieval_id, application_id, job_id, batch_id,
        primary_ids, alternate_ids,
        json.dumps(retrieval_dict.get("slot_allocation", {})),
        retrieval_dict.get("coverage_summary", ""),
        json.dumps(retrieval_dict),
    ))
    conn.commit()
    conn.close()


# ==============================================================================
# DRAFT FUNCTIONS
# ==============================================================================

def save_draft(draft_id: str, application_id: str, job_id: str,
               batch_id: str, draft_type: str, draft_version: int,
               draft_dict: dict, file_path: str = None):
    """Save a resume or cover letter draft to database."""
    conn = get_connection()
    cursor = conn.cursor()
    violations = draft_dict.get("rule_violations", [])
    cursor.execute("""
        INSERT OR REPLACE INTO drafts (
            draft_id, application_id, job_id, batch_id,
            draft_type, draft_version, total_bullets,
            rule_violations, draft_json, file_path
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        draft_id, application_id, job_id, batch_id,
        draft_type, draft_version,
        draft_dict.get("total_bullets", 0),
        len(violations),
        json.dumps(draft_dict),
        file_path,
    ))
    conn.commit()
    conn.close()


def save_retrieval_manifest(application_id: str, manifest_dict: dict):
    """
    Save an approved retrieval manifest (final bullet selection + page fit
    result) to the drafts table. Called when Joe approves the selection in
    the Retrieval tab. Overwrites any prior manifest for this application.
    """
    import uuid
    app = get_application(application_id)
    if not app:
        raise ValueError(f"Application not found: {application_id}")
    draft_id = f"retrieval_manifest_{application_id}_{uuid.uuid4().hex[:8]}"
    save_draft(
        draft_id=draft_id,
        application_id=application_id,
        job_id=app.get("job_id", ""),
        batch_id=app.get("batch_id", ""),
        draft_type="retrieval_manifest",
        draft_version=1,
        draft_dict=manifest_dict,
    )


def get_latest_draft(application_id: str, draft_type: str) -> dict | None:
    """
    Return the most recent draft row of the given type for an application,
    as a dict with the parsed draft_json under 'draft' plus the row's own
    fields (draft_id, draft_version, created_at, file_path, etc.).
    """
    with legacy_connection() as conn:
        row = conn.execute("""
            SELECT * FROM drafts
            WHERE application_id = ? AND draft_type = ?
            ORDER BY created_at DESC LIMIT 1
        """, (application_id, draft_type)).fetchone()
    if not row:
        return None
    result = dict(row)
    result["draft"] = json.loads(result["draft_json"]) if result.get("draft_json") else {}
    return result


def count_drafts(application_id: str, draft_type: str) -> int:
    """
    Count existing draft rows of a given type for an application. Used to
    compute the next revision_round/draft_version deterministically rather
    than trusting the model's self-reported round number (it has no
    reliable way to know what round it's actually on — see M62).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM drafts WHERE application_id = ? AND draft_type = ?",
        (application_id, draft_type),
    )
    count = cursor.fetchone()[0]
    conn.close()
    return count


def get_draft_by_id(draft_id: str) -> dict | None:
    """
    Return a specific draft row by its exact draft_id, not "latest" —
    needed when a downstream artifact (e.g. PDF export) must trace back
    to the exact draft Joe approved (judged_version), not whatever the
    most recent draft happens to be at export time.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    result = dict(row)
    result["draft"] = json.loads(result["draft_json"]) if result.get("draft_json") else {}
    return result


# ==============================================================================
# GAP REPORT FUNCTIONS
# ==============================================================================

def save_gap_report(gap_report_id: str, application_id: str, job_id: str,
                    batch_id: str, gap_dict: dict):
    """Save gap analysis report to database."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR REPLACE INTO gap_reports (
            gap_report_id, application_id, job_id, batch_id,
            covered_count, weak_count, missing_count,
            needs_user_input, questions_count, gap_report_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        gap_report_id, application_id, job_id, batch_id,
        len(gap_dict.get("covered_requirements", [])),
        len(gap_dict.get("weak_requirements", [])),
        len(gap_dict.get("missing_requirements", [])),
        int(gap_dict.get("needs_user_input", False)),
        len(gap_dict.get("questions_for_user", [])),
        json.dumps(gap_dict),
    ))
    conn.commit()
    conn.close()


# ==============================================================================
# CLARIFICATION QUESTION FUNCTIONS
# ==============================================================================

def save_clarification_question(question_id: str, question_group_id: str,
                                  batch_id: str, application_id: str,
                                  job_id: str, company: str, role_title: str,
                                  jd_requirement: str, gap_type: str,
                                  question_text: str, suggested_default: str,
                                  answer_scope: str = "application_specific"):
    """Save a clarification question to the database."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR IGNORE INTO clarification_questions (
            question_id, question_group_id, batch_id, application_id,
            job_id, company, role_title, jd_requirement, gap_type,
            question_text, suggested_default, answer_scope
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        question_id, question_group_id, batch_id, application_id,
        job_id, company, role_title, jd_requirement, gap_type,
        question_text, suggested_default, answer_scope,
    ))
    conn.commit()
    conn.close()


def get_pending_clarifications(batch_id: str) -> list:
    """Return all pending clarification questions for a batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM clarification_questions
        WHERE batch_id = ? AND status = 'pending'
        ORDER BY question_group_id, application_id
    """, (batch_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def answer_clarification_question(question_id: str, answer_text: str,
                                    apply_to_similar: bool = False):
    """Record an answer to a clarification question."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE clarification_questions
        SET answer_text = ?,
            apply_to_similar = ?,
            status = 'answered',
            answered_at = ?
        WHERE question_id = ?
    """, (answer_text, int(apply_to_similar), now(), question_id))
    conn.commit()
    conn.close()


# ==============================================================================
# RUN LOG FUNCTIONS
# ==============================================================================

def insert_run_log(run_id: str, application_id: str, node_name: str,
                   status: str, error_message: str = None,
                   batch_id: str = None, model_used: str = None,
                   input_tokens: int = None, output_tokens: int = None,
                   cost_estimate: float = None):
    """Log a pipeline node run."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO run_logs (
            run_id, application_id, batch_id, node_name, status,
            model_used, input_tokens, output_tokens, cost_estimate,
            error_message
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (run_id, application_id, batch_id, node_name, status,
          model_used, input_tokens, output_tokens, cost_estimate,
          error_message))
    conn.commit()
    conn.close()


# ==============================================================================
# PENDING MASTER UPDATES
# ==============================================================================

def save_pending_master_update(pending_id: str, application_id: str,
                                batch_id: str, update_type: str,
                                proposed_text: str, source_context: str):
    """Queue a new fact for Joe's approval before entering master inventory."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO pending_master_updates (
            pending_id, application_id, batch_id,
            update_type, proposed_text, source_context
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (pending_id, application_id, batch_id,
          update_type, proposed_text, source_context))
    conn.commit()
    conn.close()


def get_pending_master_updates(status: str = None) -> list:
    """Return pending master update records, optionally filtered by status."""
    conn = get_connection()
    cursor = conn.cursor()
    if status:
        cursor.execute(
            "SELECT * FROM pending_master_updates WHERE status = ? ORDER BY created_at DESC",
            (status,)
        )
    else:
        cursor.execute(
            "SELECT * FROM pending_master_updates ORDER BY created_at DESC"
        )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_pending_updates_for_app(application_id: str) -> list:
    """Return pending updates linked to a specific application."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM pending_master_updates WHERE application_id = ? ORDER BY created_at DESC",
        (application_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_pending_updates_for_batch(batch_id: str) -> list:
    """Return pending updates linked to a specific batch."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM pending_master_updates WHERE batch_id = ? ORDER BY created_at DESC",
        (batch_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_pending_updates_global_count(statuses: list = None) -> int:
    """Return count of pending updates matching given statuses (default: pending + approved)."""
    if statuses is None:
        statuses = ["pending", "approved", "needs_conflict_review", "model_review_recommended"]
    conn = get_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" * len(statuses))
    cursor.execute(
        f"SELECT COUNT(*) FROM pending_master_updates WHERE status IN ({placeholders})",
        statuses
    )
    count = cursor.fetchone()[0]
    conn.close()
    return count


def update_pending_update_status(pending_id: str, status: str,
                                  approved_text: str = None) -> bool:
    """
    Update a pending master update record's status and optionally approved_text.
    Valid statuses: pending, approved, dismissed, applied,
                    needs_conflict_review, model_review_recommended
    Returns True if a row was updated.
    """
    valid = {
        "pending", "approved", "dismissed", "applied",
        "needs_conflict_review", "model_review_recommended",
    }
    if status not in valid:
        raise ValueError(f"Invalid pending update status '{status}'. Must be one of {valid}")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE pending_master_updates
        SET status = ?,
            approved_text = COALESCE(?, approved_text)
        WHERE pending_id = ?
    """, (status, approved_text, pending_id))
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def get_pending_update_by_id(pending_id: str) -> dict | None:
    """Return a single pending update record by ID."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM pending_master_updates WHERE pending_id = ?",
        (pending_id,)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


# ==============================================================================
# AUDIT REPORT FUNCTIONS
# ==============================================================================

def save_audit_report(
    audit_id: str,
    application_id: str,
    job_id: str,
    batch_id: str,
    audit_dict: dict,
):
    """
    Save audit report to the audit_reports table.

    Inserts one summary row (issue_type='audit_summary', claim_text=full JSON)
    for diagnostic retrieval, plus one row per fail or warning result so
    individual issues are queryable without deserializing the JSON.
    """
    conn = get_connection()
    cursor = conn.cursor()

    overall = "pass" if audit_dict.get("audit_passed") else "fail"
    cursor.execute("""
        INSERT OR REPLACE INTO audit_reports (
            audit_id, application_id, job_id, batch_id,
            severity, issue_type, claim_text, evidence, resolution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        audit_id, application_id, job_id, batch_id,
        overall,
        "audit_summary",
        json.dumps(audit_dict),
        "audit_report",
        overall,
    ))

    for i, result in enumerate(audit_dict.get("results", [])):
        if result.get("status") in ("fail", "warning"):
            resolution = "pending" if result.get("status") == "fail" else "review"
            cursor.execute("""
                INSERT INTO audit_reports (
                    audit_id, application_id, job_id, batch_id,
                    severity, issue_type, claim_text, evidence, resolution
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"{audit_id}_r{i:03d}",
                application_id, job_id, batch_id,
                result.get("status"),
                result.get("check_id"),
                result.get("detail", ""),
                result.get("location", ""),
                resolution,
            ))

    conn.commit()
    conn.close()


def get_audit_report(application_id: str) -> dict | None:
    """Return the most recent audit summary for an application."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM audit_reports
        WHERE application_id = ? AND issue_type = 'audit_summary'
        ORDER BY created_at DESC LIMIT 1
    """, (application_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        result = dict(row)
        result["audit_dict"] = json.loads(result["claim_text"])
        return result
    return None


# ==============================================================================
# LEGACY MIGRATION HELPER
# ==============================================================================

def assign_legacy_batch(legacy_batch_id: str = "legacy_unbatched"):
    """
    Assign any existing applications without a batch_id to a legacy batch.
    Called during database migration to preserve existing records.
    """
    conn = get_connection()
    cursor = conn.cursor()

    # Create legacy batch if it does not exist
    cursor.execute("""
        INSERT OR IGNORE INTO batches (batch_id, batch_date, batch_notes)
        VALUES (?, ?, ?)
    """, (legacy_batch_id, "2026-01-01",
          "Legacy applications from before batch system was implemented."))

    # Update applications with no batch_id
    cursor.execute("""
        UPDATE applications
        SET batch_id = ?
        WHERE batch_id IS NULL
    """, (legacy_batch_id,))

    updated = cursor.rowcount
    conn.commit()
    conn.close()
    return updated