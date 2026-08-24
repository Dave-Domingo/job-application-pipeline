# pipeline/clarification_gate.py
# Clarification gate node for the job application pipeline.
#
# Checks the gap report for questions requiring Joe's input.
# Writes questions to the database with deduplication logic.
# Sets application status to clarification_needed if input is required.
# Allows the batch to continue processing other applications.
#
# V1: Deterministic question generation and deduplication.
# V2: Same gate logic — model calls happen in gap_analyzer, not here.

import uuid
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.db import (
    save_clarification_question,
    get_pending_clarifications,
    update_application_status,
    legacy_connection,
)


# ==============================================================================
# QUESTION DEDUPLICATION
# ==============================================================================

def question_group_already_answered(
    question_group_id: str,
    batch_id: str,
) -> tuple[bool, str | None]:
    """
    Check if a question group has already been answered in this batch.
    Returns (is_answered, answer_text).
    """
    if not question_group_id:
        return False, None

    with legacy_connection() as conn:
        row = conn.execute("""
            SELECT answer_text FROM clarification_questions
            WHERE batch_id = ?
              AND question_group_id = ?
              AND status = 'answered'
              AND apply_to_similar = 1
            ORDER BY answered_at DESC
            LIMIT 1
        """, (batch_id, question_group_id)).fetchone()

    if row:
        return True, row["answer_text"]
    return False, None


def question_already_exists(
    application_id: str,
    question_group_id: str,
) -> bool:
    """Check if this question already exists for this application."""
    with legacy_connection() as conn:
        row = conn.execute("""
            SELECT question_id FROM clarification_questions
            WHERE application_id = ?
              AND question_group_id = ?
            LIMIT 1
        """, (application_id, question_group_id)).fetchone()
    return row is not None


# ==============================================================================
# ANSWER PROPAGATION
# ==============================================================================

def propagate_group_answer(
    question_group_id: str,
    batch_id: str,
    answer_text: str,
):
    """
    Apply an existing group answer to a new question in the same group.
    Marks the question as answered immediately without Joe's input.
    """
    from pipeline.db import now
    with legacy_connection() as conn:
        conn.execute("""
            UPDATE clarification_questions
            SET answer_text = ?,
                status = 'answered',
                apply_to_similar = 1,
                answered_at = ?
            WHERE batch_id = ?
              AND question_group_id = ?
              AND status = 'pending'
        """, (answer_text, now(), batch_id, question_group_id))
        conn.commit()


# ==============================================================================
# PENDING FACT STORAGE
# ==============================================================================

def save_pending_fact_from_answer(
    application_id: str,
    batch_id: str,
    requirement: str,
    answer_text: str,
    question_group_id: str,
):
    """
    Queue a clarification answer as a pending master update if it
    reveals a reusable fact. Does not automatically update inventory.
    """
    from pipeline.db import save_pending_master_update

    # Only queue reusable global answers as pending updates
    global_groups = {
        "group_salesforce_direct_experience",
        "group_tableau_proficiency_level",
        "group_powerbi_proficiency_level",
        "group_sql_proficiency_level",
        "group_python_proficiency_level",
        "group_data_analysis_depth",
        "group_healthcare_domain_experience",
        "group_crm_stack_experience",
    }

    if question_group_id in global_groups:
        pending_id = f"pending_{uuid.uuid4().hex[:8]}"
        save_pending_master_update(
            pending_id=pending_id,
            application_id=application_id,
            batch_id=batch_id,
            update_type="user_confirmation_answer",
            proposed_text=f"Re: {requirement}\nAnswer: {answer_text}",
            source_context=(
                f"Clarification answer from batch {batch_id}. "
                f"Review for potential master inventory update."
            ),
        )


# ==============================================================================
# MAIN GATE FUNCTION
# ==============================================================================

def run_clarification_gate(
    gap_report: dict,
    application_id: str,
    job_id: str,
    batch_id: str,
    company_name: str,
    job_title: str,
) -> dict:
    """
    Check gap report for questions requiring Joe's input.
    Write questions to database. Return gate result.

    Returns dict with:
        needs_clarification: bool
        questions_written: int
        questions_auto_answered: int
        gate_status: 'clear' | 'paused'
    """
    questions = gap_report.get("questions_for_user", [])

    if not questions:
        return {
            "needs_clarification": False,
            "questions_written": 0,
            "questions_auto_answered": 0,
            "gate_status": "clear",
        }

    questions_written = 0
    questions_auto_answered = 0
    has_unanswered = False

    for q in questions:
        requirement = q.get("requirement", "")
        question_text = q.get("question", "")
        question_group_id = q.get("question_group_id")
        suggested_default = q.get("suggested_default", "")

        # Determine answer scope
        global_groups = {
            "group_salesforce_direct_experience",
            "group_tableau_proficiency_level",
            "group_powerbi_proficiency_level",
            "group_sql_proficiency_level",
            "group_python_proficiency_level",
            "group_crm_stack_experience",
            "group_data_analysis_depth",
            "group_healthcare_domain_experience",
        }
        answer_scope = (
            "global_reusable"
            if question_group_id in global_groups
            else "application_specific"
        )

        # Check if already answered in this batch
        already_answered, existing_answer = question_group_already_answered(
            question_group_id, batch_id
        )

        if already_answered and existing_answer:
            # Auto-apply existing answer
            question_id = f"q_{uuid.uuid4().hex[:8]}"
            save_clarification_question(
                question_id=question_id,
                question_group_id=question_group_id,
                batch_id=batch_id,
                application_id=application_id,
                job_id=job_id,
                company=company_name,
                role_title=job_title,
                jd_requirement=requirement,
                gap_type="user_confirmation_needed",
                question_text=question_text,
                suggested_default=suggested_default,
                answer_scope=answer_scope,
            )
            # Immediately mark as answered with propagated answer
            from pipeline.db import answer_clarification_question, now
            answer_clarification_question(
                question_id=question_id,
                answer_text=existing_answer,
                apply_to_similar=True,
            )
            questions_auto_answered += 1
            continue

        # Check if question already exists for this application
        if question_group_id and question_already_exists(
            application_id, question_group_id
        ):
            continue

        # Write new pending question
        if not question_already_exists(application_id,
                                        question_group_id or requirement):
            question_id = f"q_{uuid.uuid4().hex[:8]}"
            save_clarification_question(
                question_id=question_id,
                question_group_id=question_group_id or f"app_{application_id}",
                batch_id=batch_id,
                application_id=application_id,
                job_id=job_id,
                company=company_name,
                role_title=job_title,
                jd_requirement=requirement,
                gap_type="user_confirmation_needed",
                question_text=question_text,
                suggested_default=suggested_default,
                answer_scope=answer_scope,
            )
            questions_written += 1
            has_unanswered = True

    if has_unanswered:
        update_application_status(
            application_id=application_id,
            status="clarification_needed",
            last_completed_node="gap_analysis",
            next_node="generate_draft_2",
        )

    return {
        "needs_clarification": has_unanswered,
        "questions_written": questions_written,
        "questions_auto_answered": questions_auto_answered,
        "gate_status": "paused" if has_unanswered else "clear",
    }