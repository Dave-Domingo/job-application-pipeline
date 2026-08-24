from datetime import datetime, timezone
from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Float, ForeignKey, Integer, String, Text
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from api.database import Base


# Migration phases add new tables here; create_all() picks them up on next startup.
# Column additions to existing tables go in scripts/migrations/ instead.


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id:            Mapped[int]  = mapped_column(Integer, primary_key=True)
    username:      Mapped[str]  = mapped_column(String(64), unique=True, index=True)
    email:         Mapped[str]  = mapped_column(String(256), unique=True, index=True)
    password_hash: Mapped[str]  = mapped_column(String(256))
    created_at:    Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    applications:  Mapped[list["Application"]] = relationship(back_populates="user")
    tracker_cards: Mapped[list["TrackerCard"]] = relationship(back_populates="user")


class Application(Base):
    __tablename__ = "applications"

    id:             Mapped[int]  = mapped_column(Integer, primary_key=True)
    user_id:        Mapped[int]  = mapped_column(ForeignKey("users.id"), index=True)
    company_name:   Mapped[str]  = mapped_column(String(256))
    job_title:      Mapped[str]  = mapped_column(String(256))
    role_family:    Mapped[str | None] = mapped_column(String(64))
    salary_min:     Mapped[float | None] = mapped_column(Float)
    salary_max:     Mapped[float | None] = mapped_column(Float)
    salary_source:  Mapped[str | None]  = mapped_column(String(16))  # posted|estimated|unknown
    job_description: Mapped[str | None] = mapped_column(Text)
    status:         Mapped[str]  = mapped_column(String(64), default="intake_complete")
    next_step:      Mapped[str | None]  = mapped_column(String(64))
    cover_letter_required: Mapped[bool] = mapped_column(Boolean, default=False)
    notes:              Mapped[str | None]  = mapped_column(Text)
    custom_questions:   Mapped[str | None]  = mapped_column(Text)   # JSON list of {question, answer}
    date_found:             Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    output_folder:          Mapped[str | None]      = mapped_column(String(512))
    company_signal_type:    Mapped[str | None]      = mapped_column(String(64))
    company_signal_text:    Mapped[str | None]      = mapped_column(Text)
    company_signal_source:  Mapped[str | None]      = mapped_column(String(256))
    dismissed_gap_requirements: Mapped[str | None]  = mapped_column(Text)  # JSON list of requirement strings
    created_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    user:    Mapped["User"]        = relationship(back_populates="applications")
    drafts:  Mapped[list["Draft"]] = relationship(back_populates="application")
    tracker: Mapped["TrackerCard | None"] = relationship(back_populates="application")


class Draft(Base):
    __tablename__ = "drafts"

    id:             Mapped[int]  = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int]  = mapped_column(ForeignKey("applications.id"), index=True)
    draft_type:     Mapped[str]  = mapped_column(String(32))   # resume | cover_letter
    draft_version:  Mapped[int]  = mapped_column(Integer, default=1)
    draft_json:     Mapped[str | None] = mapped_column(Text)
    file_path:      Mapped[str | None] = mapped_column(String(512))
    # Null = a real draft. Non-null tags a draft written as a side effect
    # of something other than the user actually working their real
    # application — e.g. "schematic_calibration" for Stage 3 sample-
    # generation passes during onboarding (docs/phase6_self_serve_intake_
    # subspec.md §4.1). Lets Tracker/draft-history UI filter these out by
    # default without touching the append-only versioning mechanism itself.
    purpose:        Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    application: Mapped["Application"] = relationship(back_populates="drafts")


class TrackerCard(Base):
    __tablename__ = "tracker_cards"

    id:             Mapped[int]  = mapped_column(Integer, primary_key=True)
    user_id:        Mapped[int]  = mapped_column(ForeignKey("users.id"), index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id"))
    company_name:   Mapped[str]  = mapped_column(String(256))
    job_title:      Mapped[str]  = mapped_column(String(256))
    salary_min:     Mapped[float | None] = mapped_column(Float)
    salary_max:     Mapped[float | None] = mapped_column(Float)
    salary_source:  Mapped[str | None]  = mapped_column(String(16))
    funnel_status:  Mapped[str]  = mapped_column(String(32), default="applied")
    # applied | screening | interview | offer | rejected
    applied_date:   Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    user:        Mapped["User"]        = relationship(back_populates="tracker_cards")
    application: Mapped["Application | None"] = relationship(back_populates="tracker")
    notes:       Mapped[list["Note"]]  = relationship(back_populates="card",
                                                       order_by="Note.created_at")


class Note(Base):
    __tablename__ = "notes"

    id:       Mapped[int]  = mapped_column(Integer, primary_key=True)
    card_id:  Mapped[int]  = mapped_column(ForeignKey("tracker_cards.id"), index=True)
    body:     Mapped[str]  = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    card: Mapped["TrackerCard"] = relationship(back_populates="notes")


# ==============================================================================
# MIGRATION PHASE 1 — added 2026-07-14
# ==============================================================================

class ClarificationQuestion(Base):
    """Clarification questions raised during resume pipeline gap analysis."""
    __tablename__ = "clarification_questions"

    id:                 Mapped[int]       = mapped_column(Integer, primary_key=True)
    application_id:     Mapped[int]       = mapped_column(ForeignKey("applications.id"), index=True)
    question_id:        Mapped[str]       = mapped_column(String(128), unique=True, index=True)
    question_group_id:  Mapped[str | None] = mapped_column(String(128), index=True)
    batch_id:           Mapped[str | None] = mapped_column(String(128))
    jd_requirement:     Mapped[str | None] = mapped_column(Text)
    gap_type:           Mapped[str | None] = mapped_column(String(64))
    question_text:      Mapped[str | None] = mapped_column(Text)
    status:             Mapped[str]        = mapped_column(String(32), default="pending")
    answer_text:        Mapped[str | None] = mapped_column(Text)
    answer_scope:       Mapped[str | None] = mapped_column(String(32))
    apply_to_similar:   Mapped[bool]       = mapped_column(Boolean, default=False)
    answered_at:        Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at:         Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)

    application: Mapped["Application"] = relationship()


class LegacyApplicationMap(Base):
    """Audit trail mapping old string application_ids to new integer ids.
    Used to resolve the primary key collision between the two DB namespaces."""
    __tablename__ = "legacy_application_map"

    id:                    Mapped[int]       = mapped_column(Integer, primary_key=True)
    legacy_db_name:        Mapped[str]       = mapped_column(String(128))
    legacy_application_id: Mapped[str]       = mapped_column(String(256), index=True)
    new_application_id:    Mapped[int | None] = mapped_column(ForeignKey("applications.id"))
    migrated_at:           Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)
    notes:                 Mapped[str | None] = mapped_column(Text)


class SchemaMigration(Base):
    """Tracks which numbered migration scripts have been applied.
    Prevents double-runs and provides a permanent audit trail."""
    __tablename__ = "schema_migrations"

    id:          Mapped[int]       = mapped_column(Integer, primary_key=True)
    script_name: Mapped[str]       = mapped_column(String(256), unique=True, index=True)
    script_hash: Mapped[str | None] = mapped_column(String(64))
    applied_at:  Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)
    status:      Mapped[str]        = mapped_column(String(32), default="applied")
    notes:       Mapped[str | None] = mapped_column(Text)


# ==============================================================================
# MIGRATION PHASE 2 — added 2026-07-21
# Onboarding workflow tracking (internal design notes (not in this public copy) §9.9).
#
# Companion to, not a modification of, ClarificationQuestion — that table is
# foreign-keyed to application_id and exists for gaps found while processing
# a specific job application. Onboarding happens before any Application row
# exists for a new user, so it needs its own tables, keyed to users.id.
#
# This is workflow/session state, not profile content — the actual profile
# (master_inventory.yaml and the rest of the per-user Layer 1 bundle) stays
# YAML under users/{username}/, unaffected by these tables. Once a candidate
# here reaches "promoted", pipeline/master_update_applier.py writes its
# payload into that live YAML — these rows are the audit trail of how it
# got there, not something the pipeline ever reads at runtime.
# ==============================================================================

class OnboardingSession(Base):
    """
    Session-level onboarding progress for one user. Deliberately small —
    tracks overall progress only. Per-candidate status (OnboardingCandidate
    below) moves independently; a session can be "in_progress" while one
    candidate is "promoted" and another is "needs_user_input".

    status values: not_started | in_progress | awaiting_user_input |
    awaiting_role_family_definition | pending_user_confirmation |
    pending_human_approval | active | abandoned | blocked_system_issue
    """
    __tablename__ = "onboarding_sessions"

    id:         Mapped[int]       = mapped_column(Integer, primary_key=True)
    user_id:    Mapped[int]       = mapped_column(ForeignKey("users.id"), index=True)
    status:     Mapped[str]       = mapped_column(String(32), default="not_started")
    notes:      Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    user:       Mapped["User"] = relationship()
    candidates: Mapped[list["OnboardingCandidate"]] = relationship(back_populates="session")


class OnboardingCandidate(Base):
    """
    One collapsed table for every candidate type, discriminated by
    candidate_type — not a separate table per type. Mirrors
    ClarificationQuestion's proven shape: one row holds both a question and
    its answer inline, no separate answers table.

    candidate_type values: fact | skill | claim_boundary | role_family |
    branch | positioning_thesis | cover_letter_story

    status values: candidate | needs_review | needs_user_input |
    user_confirmed | reviewer_approved | promoted | rejected | superseded

    payload_json is shaped like the *live* schema this candidate will
    become (e.g. a candidate fact looks like a master_inventory.yaml fact
    section) — promotion strips this row's workflow metadata and writes
    payload_json's content into the live file, it doesn't transform it.

    source_refs_json is a JSON list, not a single reference — a claim is
    often corroborated across multiple documents (e.g. both a resume bullet
    and a separate skills-list entry), which is stronger evidence than one
    source and shouldn't be collapsed to it.
    """
    __tablename__ = "onboarding_candidates"

    id:                  Mapped[int]       = mapped_column(Integer, primary_key=True)
    session_id:          Mapped[int]       = mapped_column(ForeignKey("onboarding_sessions.id"), index=True)
    user_id:             Mapped[int]       = mapped_column(ForeignKey("users.id"), index=True)
    candidate_type:      Mapped[str]       = mapped_column(String(32), index=True)
    status:              Mapped[str]       = mapped_column(String(32), default="candidate", index=True)
    payload_json:        Mapped[str | None] = mapped_column(Text)
    source_refs_json:    Mapped[str | None] = mapped_column(Text)
    confidence:          Mapped[str | None] = mapped_column(String(16))
    user_confirmed:      Mapped[bool]       = mapped_column(Boolean, default=False)
    reviewer_approved:   Mapped[bool]       = mapped_column(Boolean, default=False)
    question_text:       Mapped[str | None] = mapped_column(Text)
    answer_text:         Mapped[str | None] = mapped_column(Text)
    answered_at:         Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    promoted_at:         Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at:          Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)
    updated_at:          Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    session: Mapped["OnboardingSession"] = relationship(back_populates="candidates")
    user:    Mapped["User"] = relationship()


# ==============================================================================
# MIGRATION PHASE 3 — added 2026-07-29
# Agentic chat sessions (internal design notes (not in this public copy) §3).
#
# Generic, reusable turn-based chat architecture — session_type is what
# specializes a session (e.g. "inventory_intake" for Phase 6 Stage 2; later
# "schematic_builder" for Stage 3, currently still a manual emulation with
# no real DB backing, per internal design notes (not in this public copy) §8), not a separate
# table per use case.
#
# Distinct from OnboardingSession/OnboardingCandidate above: those track
# candidate-shaped profile content and its promotion status. These track
# the turn-by-turn conversation that produces that confirmed content in the
# first place. A session here links to an OnboardingSession by shared
# user_id, kept in sync by the driver code
# (pipeline/onboarding_promotion.py::ensure_onboarding_session,
# sync_session_status) rather than a FK — OnboardingSession already existed
# before this table and isn't owned by it.
# ==============================================================================

class AgenticChatSession(Base):
    """
    One turn-based chat session. status is deliberately coarse
    (active/completed/abandoned) — the finer-grained "what's the user
    stuck on right now" state lives on the linked OnboardingSession.status
    (pipeline/onboarding_promotion.py::sync_session_status), not here.
    """
    __tablename__ = "agentic_chat_sessions"

    id:             Mapped[int]       = mapped_column(Integer, primary_key=True)
    user_id:        Mapped[int]       = mapped_column(ForeignKey("users.id"), index=True)
    session_type:   Mapped[str]       = mapped_column(String(64), index=True)
    status:         Mapped[str]       = mapped_column(String(16), default="active")
    target_context: Mapped[str | None] = mapped_column(Text)   # JSON
    created_at:     Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)

    user:  Mapped["User"] = relationship()
    turns: Mapped[list["AgenticChatTurn"]] = relationship(
        back_populates="session", order_by="AgenticChatTurn.turn_index"
    )


class AgenticChatTurn(Base):
    """
    One atomic turn in a session (internal design notes (not in this public copy) §2).
    turn_type is constrained at the DB level against the 5 real values —
    cheap insurance against a typo silently producing a turn nothing
    downstream can match (§3's explicit ask).
    """
    __tablename__ = "agentic_chat_turns"
    __table_args__ = (
        CheckConstraint(
            "turn_type IN ('propose','clarify','flag_rule','final_review','error')",
            name="ck_agentic_chat_turns_turn_type",
        ),
    )

    id:                Mapped[int]       = mapped_column(Integer, primary_key=True)
    session_id:        Mapped[int]       = mapped_column(ForeignKey("agentic_chat_sessions.id"), index=True)
    turn_index:        Mapped[int]       = mapped_column(Integer)
    turn_type:         Mapped[str]       = mapped_column(String(16))
    narration:         Mapped[str | None] = mapped_column(Text)
    payload:           Mapped[str | None] = mapped_column(Text)   # JSON
    requires_response: Mapped[bool]      = mapped_column(Boolean, default=True)
    response:          Mapped[str | None] = mapped_column(Text)   # JSON, nullable
    created_at:        Mapped[datetime]   = mapped_column(DateTime(timezone=True), default=_now)
    responded_at:      Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    session: Mapped["AgenticChatSession"] = relationship(back_populates="turns")
