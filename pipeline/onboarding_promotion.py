# pipeline/onboarding_promotion.py
# DB-backed layer between OnboardingCandidate rows (api/models.py) and the
# low-level write mechanism in pipeline/master_update_applier.py.
# internal design notes (not in this public copy) §9.9 — "the actual glue between an approved
# onboarding_candidates row and a written YAML file."
#
# Follows the existing pipeline convention of accepting an explicit
# db_session parameter rather than owning its own DB connection (see
# pipeline/nodes.py's generate_cover_letter_brief(packet, db_session)) —
# the caller (an API router, or a one-off script) owns the session
# lifecycle, this module doesn't import api.database.SessionLocal itself.

import json
from datetime import datetime, timezone

from api.models import OnboardingSession, OnboardingCandidate

from pipeline.master_update_applier import (
    ensure_user_bundle_exists, validate_change, apply_change,
)

# Promotion order: chapters must exist before facts/bullets that
# reference them via fact_pool/bullet_pool, and facts should exist before
# bullets that cite them via source_facts. role_family/skill/claim_boundary
# have no dependency on chapters or on each other, so their relative
# order doesn't matter — placed last for a predictable, readable run.
_CANDIDATE_TYPE_ORDER = [
    "chapter", "fact", "bullet", "role_family", "skill", "claim_boundary", "resume_config",
]

_CANDIDATE_TYPE_TO_CHANGE_TYPE = {
    "chapter":        "add_chapter",
    "fact":           "add_fact",
    "bullet":         "add_bullet",
    "role_family":    "add_role_family",
    "skill":          "add_skill",
    "claim_boundary": "add_claim_boundary",
    "resume_config":  "add_resume_config",
}


def create_session(db_session, user_id: int) -> OnboardingSession:
    """Create a new onboarding session for this user's DB id (not username)."""
    session = OnboardingSession(user_id=user_id, status="in_progress")
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)
    return session


def create_candidate(
    db_session,
    session: OnboardingSession,
    user_id: int,
    candidate_type: str,
    payload: dict,
    source_refs: list[str] | None = None,
    confidence: str | None = None,
    reviewer_approved: bool = False,
) -> OnboardingCandidate:
    """
    Create one OnboardingCandidate row. reviewer_approved=True marks it
    ready for promote_session() to pick up — used here for content Joe
    has already approved conversationally, not a shortcut around review.
    """
    candidate = OnboardingCandidate(
        session_id=session.id,
        user_id=user_id,
        candidate_type=candidate_type,
        status="reviewer_approved" if reviewer_approved else "candidate",
        payload_json=json.dumps(payload),
        source_refs_json=json.dumps(source_refs or []),
        confidence=confidence,
        reviewer_approved=reviewer_approved,
    )
    db_session.add(candidate)
    db_session.commit()
    db_session.refresh(candidate)
    return candidate


def _promote_items(items_by_type: dict, mark_promoted, user_slug: str) -> tuple[list, list]:
    """
    Shared validate/apply core, used by both the candidate-based flow
    (promote_session, below) and the turn-based flow
    (promote_confirmed_turns, internal design notes (not in this public copy)
    §3/§8.1). Neither this function nor its caller needs to know whether
    an "item" is an OnboardingCandidate row or a confirmed AgenticChatTurn
    dict — only two things about it: `.candidate_type` grouping (done by
    the caller, via items_by_type) and `.payload`/`.id` (via the adapter
    classes below). `mark_promoted(item, candidate_type)` is the one
    piece that differs per flow — SQLAlchemy column mutation for
    candidates, collecting turn_ids for turns — everything else is
    identical, including the dependency ordering (_CANDIDATE_TYPE_ORDER),
    which is imposed here regardless of what order items were created in.
    """
    promoted, failed = [], []
    for candidate_type in _CANDIDATE_TYPE_ORDER:
        change_type = _CANDIDATE_TYPE_TO_CHANGE_TYPE.get(candidate_type)
        if not change_type:
            continue
        for item in items_by_type.get(candidate_type, []):
            # A malformed payload (e.g. a list where a single candidate dict
            # is expected) can reach here from a source validate_change/
            # apply_change never had to defend against before the turn-based
            # flow existed — an LLM-produced payload, unlike a candidate a
            # human reviewer already approved. Found for real: a live
            # inventory_intake run had the model propose multiple skills
            # under one turn, and _check_required_fields' entry.get(...)
            # crashed with AttributeError on the list, taking the whole
            # promotion request down with it instead of just this one item.
            # Catching broadly here, not just the two expected failure
            # shapes above, keeps one bad item from costing everything else
            # in the same pass that validated and applied cleanly.
            try:
                v = validate_change(item.payload, change_type, user_slug, run_llm=False)
                if not v["can_apply"]:
                    failed.append({
                        "item_id": item.id,
                        "candidate_type": candidate_type,
                        "stage": "validate",
                        "error": v["deterministic"]["errors"],
                    })
                    continue
                r = apply_change(item.payload, change_type, v, user_slug)
                if not r["success"]:
                    failed.append({
                        "item_id": item.id,
                        "candidate_type": candidate_type,
                        "stage": "apply",
                        "error": r["error"],
                    })
                    continue
            except Exception as e:
                failed.append({
                    "item_id": item.id,
                    "candidate_type": candidate_type,
                    "stage": "unexpected_error",
                    "error": f"{type(e).__name__}: {e}",
                })
                continue
            mark_promoted(item, candidate_type)
            promoted.append({"item_id": item.id, "candidate_type": candidate_type})
    return promoted, failed


class _CandidateAdapter:
    """Wraps an OnboardingCandidate row with the uniform .id/.payload
    shape _promote_items expects, and keeps the raw row around so the
    candidate-based sink can mutate its real columns."""
    def __init__(self, candidate: OnboardingCandidate):
        self.raw = candidate
        self.id = candidate.id
        self.payload = json.loads(candidate.payload_json)


def promote_session(
    db_session, session: OnboardingSession, user_slug: str, identity: dict | None = None,
) -> dict:
    """
    Promote every reviewer_approved candidate in this session: bootstrap
    the user's Layer 1 file bundle if needed, then write each candidate's
    payload via master_update_applier.py in dependency order, flipping
    each to promoted on success. Does not stop on the first failure —
    collects every failure so a bad candidate doesn't silently block
    everything after it, but nothing succeeds silently either; every
    outcome (promoted or failed) is reported.

    Unchanged behavior from before the pluggable-source/sink refactor —
    this is still the exact candidate-based flow the second user's real onboarding
    used, just with its core loop now shared via _promote_items rather
    than duplicated for the new turn-based flow (promote_confirmed_turns).
    """
    bootstrap_result = ensure_user_bundle_exists(user_slug, identity=identity)

    candidates = (
        db_session.query(OnboardingCandidate)
        .filter(
            OnboardingCandidate.session_id == session.id,
            OnboardingCandidate.status == "reviewer_approved",
        )
        .all()
    )
    by_type: dict[str, list] = {t: [] for t in _CANDIDATE_TYPE_ORDER}
    for c in candidates:
        by_type.setdefault(c.candidate_type, []).append(_CandidateAdapter(c))

    def mark_promoted(item: _CandidateAdapter, candidate_type: str) -> None:
        item.raw.status = "promoted"
        item.raw.promoted_at = datetime.now(timezone.utc)
        db_session.add(item.raw)

    promoted, failed = _promote_items(by_type, mark_promoted, user_slug)
    db_session.commit()
    return {"bootstrap": bootstrap_result, "promoted": promoted, "failed": failed}


class _TurnAdapter:
    """Wraps a confirmed-turn dict (shape: {turn_id, candidate_type,
    payload}) with the same uniform .id/.payload interface
    _CandidateAdapter gives OnboardingCandidate rows. No SQLAlchemy row
    to mutate — turns don't have a status column the way candidates do,
    which is exactly why promote_session() couldn't be reused unchanged
    for this flow (internal design notes (not in this public copy) §3)."""
    def __init__(self, turn: dict):
        self.raw = turn
        self.id = turn["turn_id"]
        self.payload = turn["payload"]


def promote_confirmed_turns(
    user_slug: str, confirmed_turns: list[dict], identity: dict | None = None,
) -> dict:
    """
    Turn-based counterpart to promote_session() — same validate/apply
    core (_promote_items), fed by confirmed AgenticChatTurn-shaped data
    instead of OnboardingCandidate rows. `confirmed_turns` is a list of
    {turn_id, candidate_type, payload} dicts — the shape a real Stage 2
    driver would build from AgenticChatTurn rows where
    response.action in ("confirm", "edit"), using response.edited_content
    when present (internal design notes (not in this public copy) §2).

    No `db_session` here deliberately — this proof run doesn't require
    real AgenticChatTurn DB rows to exist yet (matching how Stage 3's
    original emulation didn't need them either); the caller is
    responsible for however it assembled `confirmed_turns`. The sink
    just collects promoted turn_ids into `candidate_turn_ids`, mirroring
    `final_review`'s own field — not new state, per the ninth-pass
    finding in the subspec.
    """
    bootstrap_result = ensure_user_bundle_exists(user_slug, identity=identity)

    by_type: dict[str, list] = {t: [] for t in _CANDIDATE_TYPE_ORDER}
    for turn in confirmed_turns:
        by_type.setdefault(turn["candidate_type"], []).append(_TurnAdapter(turn))

    candidate_turn_ids: list = []

    def mark_promoted(item: _TurnAdapter, candidate_type: str) -> None:
        candidate_turn_ids.append(item.id)

    promoted, failed = _promote_items(by_type, mark_promoted, user_slug)
    return {
        "bootstrap": bootstrap_result,
        "promoted": promoted,
        "failed": failed,
        "candidate_turn_ids": candidate_turn_ids,
    }


def resolve_user_slug(db_session, user_id: int) -> str:
    """
    AgenticChatSession.user_id is an int FK; ensure_user_bundle_exists()/
    master_update_applier.py's functions require the real username
    string. Named checkpoint from
    internal design notes (not in this public copy) §3 and
    internal design notes (not in this public copy) — traced explicitly here, not assumed,
    per the bug class (route_branch(), start_pipeline()) that's already
    hit this codebase more than once from exactly this kind of
    unresolved identity handoff.
    """
    from api.models import User
    user = db_session.query(User).filter(User.id == user_id).first()
    if user is None:
        raise ValueError(f"No User row for id={user_id} — cannot resolve user_slug")
    return user.username


def ensure_onboarding_session(db_session, user_id: int) -> OnboardingSession:
    """
    Get or create the one OnboardingSession row for this user. Stage 2's
    chat-based flow (AgenticChatSession) needs this link so cross-stage
    resumption (internal design notes (not in this public copy) §6) has real
    state to read — found missing entirely in the ninth review pass.
    """
    session = (
        db_session.query(OnboardingSession)
        .filter(OnboardingSession.user_id == user_id)
        .first()
    )
    if session is None:
        session = create_session(db_session, user_id)
    return session


# turn_type -> OnboardingSession.status, per the tenth/eleventh-pass
# fine-grained mapping (internal design notes (not in this public copy) §3).
# candidate_type is only consulted for the role-family special case;
# every other turn_type maps independent of what it's about.
_TURN_STATUS_MAP = {
    "clarify": "awaiting_user_input",
    "propose": "pending_user_confirmation",
    "final_review": "pending_user_confirmation",  # NOT pending_human_approval — eleventh-pass fix; that's reserved for genuine Stage 4, after Stage 2 fully completes.
    "error": "blocked_system_issue",
}


def sync_session_status(
    db_session, onboarding_session: OnboardingSession, turn_type: str, candidate_type: str | None = None,
) -> str:
    """
    Update OnboardingSession.status to match the turn that just became
    pending, per the resolved mapping. Returns the status actually set,
    for the caller to log/verify against.
    """
    if turn_type in ("clarify", "propose") and candidate_type == "role_family":
        status = "awaiting_role_family_definition"
    else:
        status = _TURN_STATUS_MAP.get(turn_type, "in_progress")
    onboarding_session.status = status
    db_session.add(onboarding_session)
    db_session.commit()
    return status
