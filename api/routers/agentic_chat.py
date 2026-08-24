"""
Agentic chat router (internal design notes (not in this public copy) §4).

Session-oriented turn-based chat. First real session_type is
"inventory_intake" (Phase 6 Stage 2,
internal design notes (not in this public copy) §3) — session/turn persistence,
auth, response validation, promotion wiring, and turn generation (the
real model call, via pipeline/agentic_chat_driver.py, structured output
verified live per internal design notes (not in this public copy) §5.1) are all real for
this session_type. Other session_types (e.g. schematic_builder) have no
agent configured yet and hit a 501 from generate_next_turn() — see
pipeline/agentic_chat_driver.py's docstring.
"""

import json
import threading
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import get_db
from api.models import AgenticChatSession, AgenticChatTurn, Application, User

from pipeline.agentic_chat_driver import generate_next_turn
from pipeline.inventory_validator import CLAIM_BOUNDARY_KEY_FIELDS, get_existing_entry
from pipeline.onboarding_promotion import (
    ensure_onboarding_session, resolve_user_slug, sync_session_status,
    promote_confirmed_turns, _CANDIDATE_TYPE_TO_CHANGE_TYPE,
)
from pipeline.master_update_applier import validate_change, apply_change
from pipeline.schematic_promotion import promote_schematic_session
from pipeline.json_repair import parse_json_with_repairs

router = APIRouter(prefix="/api/agentic-chat", tags=["agentic-chat"])

# Response shape contract per turn_type (internal design notes (not in this public copy) §2).
# Enforced server-side against the *pending* turn's turn_type before a
# response is accepted — same principle as master_update_applier.py's
# validate_change, applied to chat responses instead of inventory writes.
# "error" has no response shape defined in §2 (it's a system-recorded
# failure, not something the human answers the same way) — deliberately
# left out of this map; responding to one is rejected below.
_RESPONSE_REQUIRED_FIELDS = {
    "propose":      {"action"},   # action in confirm|edit|reject
    "clarify":      {"answer"},
    "flag_rule":    {"action"},   # action in durable|one_off
    "final_review": {"action"},   # action in approve|approve_partial|reject
}

_PROPOSE_ACTIONS = {"confirm", "edit", "reject"}
# Conflict-resolution actions (internal design notes (not in this public copy)
# §4.2) — the only actions that make sense on a propose turn whose
# payload carries a conflict field. A plain "confirm" against a
# conflict-flagged turn doesn't resolve anything (found live: it marks
# the turn responded, but the conflict just resurfaces at the next
# final_review pass) — rejected outright now rather than silently
# accepted, closing a real defensive gap found during implementation.
_CONFLICT_RESOLUTION_ACTIONS = {"replace", "keep_both", "discard_proposed", "reject"}
_FLAG_RULE_ACTIONS = {"durable", "one_off"}
_FINAL_REVIEW_ACTIONS = {"approve", "approve_partial", "reject"}

# Session types whose creation links to an OnboardingSession and keeps its
# status in sync (internal design notes (not in this public copy) §3, ninth pass).
# schematic_builder doesn't need this — it isn't a required step Stage 4
# gates on the way Stage 2 is (§4's soft-required, per-persona_group design).
_ONBOARDING_LINKED_SESSION_TYPES = {"inventory_intake"}

# Session types where one user can have multiple concurrent sessions
# scoped by something in target_context — schematic_builder, one per
# persona_group (internal design notes (not in this public copy) §4.1;
# _find_active_session's own comment originally flagged this as
# deferred until schematic_builder had real DB backing — it does now).
_PERSONA_GROUP_SCOPED_SESSION_TYPES = {"schematic_builder"}


class SessionCreateRequest(BaseModel):
    session_type: str
    target_context: dict = {}


class RespondRequest(BaseModel):
    response: dict


def _turn_to_dict(turn: AgenticChatTurn) -> dict:
    return {
        "turn_id": turn.id,
        "turn_index": turn.turn_index,
        "turn_type": turn.turn_type,
        "narration": turn.narration,
        "payload": json.loads(turn.payload) if turn.payload else None,
        "requires_response": turn.requires_response,
        "response": json.loads(turn.response) if turn.response else None,
        "created_at": turn.created_at,
        "responded_at": turn.responded_at,
    }


def _session_to_dict(session: AgenticChatSession, turns: list[AgenticChatTurn]) -> dict:
    return {
        "id": session.id,
        "session_type": session.session_type,
        "status": session.status,
        "target_context": json.loads(session.target_context) if session.target_context else None,
        "created_at": session.created_at,
        "turns": [_turn_to_dict(t) for t in turns],
    }


def _get_owned_session(db: Session, session_id: int, user: User) -> AgenticChatSession:
    session = db.query(AgenticChatSession).filter(AgenticChatSession.id == session_id).first()
    if session is None or session.user_id != user.id:
        # 404, not 403 — don't reveal whether another user's session id
        # exists (internal design notes (not in this public copy) §4's stated auth boundary).
        raise HTTPException(status_code=404, detail="Session not found")
    return session


def _validate_response_shape(turn_type: str, response: dict, payload: dict | None = None) -> None:
    if turn_type == "error":
        raise HTTPException(status_code=400, detail="error turns don't take a human response")
    required = _RESPONSE_REQUIRED_FIELDS.get(turn_type)
    if required is None:
        raise HTTPException(status_code=400, detail=f"Unknown turn_type {turn_type!r}")
    missing = required - response.keys()
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"response for a {turn_type!r} turn is missing required field(s): {sorted(missing)}",
        )
    action = response.get("action")
    if turn_type == "propose":
        has_conflict = bool((payload or {}).get("conflict"))
        allowed = _CONFLICT_RESOLUTION_ACTIONS if has_conflict else _PROPOSE_ACTIONS
        if action not in allowed:
            kind = "conflict-flagged propose" if has_conflict else "propose"
            raise HTTPException(status_code=400, detail=f"{kind} response.action must be one of {sorted(allowed)}")
    if turn_type == "flag_rule" and action not in _FLAG_RULE_ACTIONS:
        raise HTTPException(status_code=400, detail=f"flag_rule response.action must be one of {sorted(_FLAG_RULE_ACTIONS)}")
    if turn_type == "final_review" and action not in _FINAL_REVIEW_ACTIONS:
        raise HTTPException(status_code=400, detail=f"final_review response.action must be one of {sorted(_FINAL_REVIEW_ACTIONS)}")


def _generate_verified_turn(
    session: AgenticChatSession, turn_history: list, correction_note: str = None, user_slug: str = None,
) -> dict:
    """
    Drop-in replacement for a raw generate_next_turn() call — same
    signature and return shape — that verifies a `propose` turn's
    source_evidence against the real raw material before the turn is
    ever persisted or shown to the human
    (internal design notes (not in this public copy)'s source_evidence
    finding). Non-propose turns (clarify/final_review/error) pass
    through unchanged; they carry no checkable source_evidence.

    A failed check retries in-process, same request, with a
    system-authored "SYSTEM CORRECTION NEEDED" note — the exact
    convention both prompt files already handle (turn-selection-logic:
    "if the most recent message is a system correction note, propose a
    corrected version of exactly that one candidate"), just triggered
    here instead of after a promotion failure. Bounded at
    _MAX_SOURCE_EVIDENCE_RETRIES — a separate, smaller, in-process loop
    from _MAX_AGENT_MISTAKE_RETRIES's cross-request mechanism (see that
    constant's comment for why they're not the same thing). On
    exhaustion, the turn is still surfaced — never silently dropped,
    this pipeline's standing principle — but with a visible narration
    caveat so the human isn't misled into treating an unverified
    citation as checked.
    """
    target_context = json.loads(session.target_context) if session.target_context else {}
    raw_materials = target_context.get("raw_materials", [])

    active_note = correction_note
    turn_dict = None
    for attempt in range(1, _MAX_SOURCE_EVIDENCE_RETRIES + 1):
        turn_dict = generate_next_turn(session, turn_history, correction_note=active_note, user_slug=user_slug)
        if turn_dict.get("turn_type") != "propose":
            return turn_dict

        failures = _verify_source_evidence(turn_dict.get("payload") or {}, raw_materials)
        if not failures:
            return turn_dict

        if attempt >= _MAX_SOURCE_EVIDENCE_RETRIES:
            print(
                f"[agentic_chat] session {session.id}: source_evidence verification "
                f"exhausted {_MAX_SOURCE_EVIDENCE_RETRIES} attempt(s), still {len(failures)} "
                f"unverified excerpt(s) — surfacing to human with a narration caveat, not silently."
            )
            turn_dict["narration"] = (
                (turn_dict.get("narration") or "").rstrip()
                + "\n\n(Note: one or more citations for this proposal could not be "
                "automatically verified against the raw materials provided — review "
                "source_evidence before confirming.)"
            )
            return turn_dict

        print(
            f"[agentic_chat] session {session.id}: source_evidence verification failed on "
            f"attempt {attempt}/{_MAX_SOURCE_EVIDENCE_RETRIES} ({len(failures)} excerpt(s)) — retrying."
        )
        excerpt_lines = "\n".join(
            f"- source: {f.get('source', '(unknown)')} | excerpt: \"{(f.get('excerpt') or '')[:150]}\""
            for f in failures
        )
        active_note = (
            "SYSTEM CORRECTION NEEDED — the following source_evidence excerpt(s) in your "
            f"last proposal did not match anything in the raw materials actually provided "
            f"(attempt {attempt} of {_MAX_SOURCE_EVIDENCE_RETRIES}):\n{excerpt_lines}\n"
            "Re-propose the same candidate with a literal, verbatim excerpt from material "
            "you have actually read — no bracketed computed annotations, no paraphrase, no "
            "compound multi-fragment citations. If you cannot find a real supporting "
            "excerpt, propose a clarify instead."
        )

    return turn_dict


def _persist_generated_turn(db: Session, session: AgenticChatSession, turn_dict: dict) -> AgenticChatTurn:
    """Persists whatever generate_next_turn() returned as a real
    AgenticChatTurn row. turn_dict's shape is {turn_type, narration,
    payload, requires_response} -- including "error"-shaped dicts, which
    get persisted like any other turn (internal design notes (not in this public copy) §4's
    5th turn type), not treated as an exception."""
    next_index = max((t.turn_index for t in session.turns), default=0) + 1
    turn = AgenticChatTurn(
        session_id=session.id,
        turn_index=next_index,
        turn_type=turn_dict["turn_type"],
        narration=turn_dict.get("narration"),
        payload=json.dumps(turn_dict["payload"]) if turn_dict.get("payload") is not None else None,
        requires_response=turn_dict.get("requires_response", True),
    )
    db.add(turn)
    db.commit()
    db.refresh(turn)
    return turn


def _maybe_start_sample_generation(db: Session, session: AgenticChatSession, turn: AgenticChatTurn) -> None:
    """
    A schematic_builder final_review turn's sample_generation can't be
    computed inside this request — it means actually running the
    resume+cover-letter pipeline, tens of seconds and several model
    calls deep (internal design notes (not in this public copy) §5), the same reason
    api/routers/pipeline.py's start_pipeline() runs in a background
    thread instead of blocking. Holds this turn at requires_response=False
    until a background thread fills in the real sample_generation and
    flips it — the frontend discovers completion the same way it already
    discovers anything else about a session: polling GET /sessions/{id}
    (internal design notes (not in this public copy) §4.1), not a new mechanism.
    """
    if session.session_type != "schematic_builder" or turn.turn_type != "final_review":
        return
    turn.requires_response = False
    db.add(turn)
    db.commit()
    thread = threading.Thread(
        target=_run_schematic_sample_generation, args=(session.id, turn.id), daemon=True,
    )
    thread.start()


def _mark_sample_generation_failed(turn_id: int, message: str) -> None:
    """Own DB session, own commit — called from the background thread's
    except branch, never reusing a session that may have just rolled
    back (internal design notes (not in this public copy) §6: never leave the
    user guessing, even on a background-thread failure)."""
    from api.database import SessionLocal

    db = SessionLocal()
    try:
        turn = db.query(AgenticChatTurn).filter(AgenticChatTurn.id == turn_id).first()
        if turn is None:
            return
        payload = json.loads(turn.payload) if turn.payload else {}
        payload["sample_generation"] = {
            "jd_used": None, "application_id": None,
            "generated_letter": None, "generated_at": None,
            "error": message,
        }
        turn.payload = json.dumps(payload)
        turn.requires_response = True
        db.add(turn)
        db.commit()
    finally:
        db.close()


def _run_schematic_sample_generation(session_id: int, turn_id: int) -> None:
    """
    Background thread: runs the real resume+cover-letter pipeline for a
    schematic_builder final_review turn's sample_generation. Resume only
    runs once per referenced Application — reused if a draft already
    exists (e.g. an "already applied" reference JD), run once otherwise;
    only the retrieval/fit-score artifacts it produces are needed, not
    fresh resume content on every final_review pass
    (internal design notes (not in this public copy) §4.1). Cover letter runs
    every pass, tagged purpose="schematic_calibration" so it doesn't sit
    indistinguishable from a real generation in the user's real draft
    history (§4.1's Draft-pollution fix).
    """
    from api.database import SessionLocal
    from api.routers.pipeline import _get_latest_draft, _run_resume_pipeline, _run_cover_letter_pipeline

    db = SessionLocal()
    turn = None
    try:
        session = db.query(AgenticChatSession).filter(AgenticChatSession.id == session_id).first()
        turn = db.query(AgenticChatTurn).filter(AgenticChatTurn.id == turn_id).first()
        if session is None or turn is None:
            return

        target_context = json.loads(session.target_context) if session.target_context else {}
        application_id = target_context.get("application_id")
        # Ownership check here too, not just trusted from whatever wrote
        # application_id into target_context at session-creation time —
        # defense in depth, matching this project's audit standard
        # (internal design notes (not in this public copy)) rather than assuming a value
        # already in the DB is automatically safe to act on.
        app = (
            db.query(Application)
            .filter(Application.id == application_id, Application.user_id == session.user_id)
            .first()
            if application_id else None
        )
        if app is None:
            _mark_sample_generation_failed(
                turn_id, "No JD/application selected for this session — nothing to generate a sample against.",
            )
            return

        user_slug = resolve_user_slug(db, session.user_id)

        if _get_latest_draft(db, application_id, "resume") is None:
            resume_application = {
                "job_title": app.job_title,
                "company_name": app.company_name,
                "job_description": app.job_description,
                "salary_min": app.salary_min,
                "salary_max": app.salary_max,
                "cover_letter_required": app.cover_letter_required,
                "role_family_override": app.role_family,
                "user_id": user_slug,
            }
            _run_resume_pipeline(application_id, resume_application)

        payload = json.loads(turn.payload) if turn.payload else {}
        compiled_schematic = payload.get("compiled_content") or ""
        # Same pre-promotion preview treatment as compiled_schematic above —
        # trusts this final_review turn's own copy for a sample-generation
        # preview; the real ground-truth re-derivation (schematic_promotion.py's
        # _confirmed_word_count_ceiling) only runs once promotion actually
        # happens on approve.
        word_count_ceiling = payload.get("word_count_ceiling")

        cl_application = {
            "company_name": app.company_name,
            "job_title": app.job_title,
            "job_description": app.job_description,
            "role_family": app.role_family,
            "fit_score": None,
            "fit_category": None,
            "company_signal_type": app.company_signal_type,
            "company_signal_text": app.company_signal_text,
            "company_signal_source": app.company_signal_source,
        }
        cl_inputs = {
            "cover_letter_type": "standard",
            "branch_override": "auto",
            "user_id": user_slug,
            "schematic_override_text": compiled_schematic,
            "schematic_word_count_ceiling": word_count_ceiling,
            "draft_purpose": "schematic_calibration",
        }
        _run_cover_letter_pipeline(application_id, cl_application, cl_inputs)

        cl_draft = _get_latest_draft(db, application_id, "cover_letter")
        letter_text = None
        if cl_draft:
            letter_text = json.loads(cl_draft.draft_json).get("letter_text")

        # Found live (2026-07-31, the second user 4.0 real-content test): generate_cover_letter
        # silently returns an unmodified packet on a non-retryable hard error
        # (e.g. the model's final regeneration attempt failed to parse as
        # JSON at all) — no exception, so this path used to fall through and
        # write a false-shaped "success" payload with generated_letter: null
        # and no error field, indistinguishable from every other null case.
        # letter_text is only ever falsy here when generation truly never
        # produced usable output — even a deterministic-check-exhausted
        # draft still has real text — so this can't misfire on a legitimate
        # in-progress or degenerate-but-real result.
        if not letter_text:
            _mark_sample_generation_failed(
                turn_id,
                "Cover letter generation did not produce a usable draft after "
                "validation retries — no sample letter available for this preview.",
            )
            return

        payload["sample_generation"] = {
            "jd_used": f"{app.job_title} @ {app.company_name}",
            "application_id": application_id,
            "generated_letter": letter_text,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        turn.payload = json.dumps(payload)
        turn.requires_response = True
        db.add(turn)
        db.commit()
    except Exception as e:
        db.rollback()
        _mark_sample_generation_failed(turn_id, f"Sample generation failed: {e}")
    finally:
        db.close()


def _find_pending_turn(db: Session, session: AgenticChatSession) -> Optional[AgenticChatTurn]:
    return (
        db.query(AgenticChatTurn)
        .filter(
            AgenticChatTurn.session_id == session.id,
            AgenticChatTurn.requires_response == True,  # noqa: E712
            AgenticChatTurn.response.is_(None),
        )
        .order_by(AgenticChatTurn.turn_index.desc())
        .first()
    )


def _decode_content(source_payload: dict, source_response: dict | None) -> Optional[dict]:
    """
    proposed_content (and edited_content, if the human edited it) are
    JSON-encoded strings, not nested objects — Anthropic's structured
    output requires additionalProperties: false on every object node,
    which doesn't fit a field whose real shape varies by candidate_type
    (pipeline/agentic_chat_driver.py's schema comment). Parses back to a
    real dict, or returns None if there's nothing to decode or it still
    isn't valid JSON after attempting the known real repairs
    (pipeline/json_repair.py — malformed unicode escapes, unescaped
    control characters, and both together) — a None here is never
    silently dropped by the caller (internal design notes (not in this public copy)
    §6: never leave the user guessing), so returning it is safe.
    """
    content_str = None
    if source_response:
        content_str = source_response.get("edited_content")
    if content_str is None:
        content_str = source_payload.get("proposed_content")
    if content_str is None:
        return None
    if not isinstance(content_str, str):
        return content_str

    return parse_json_with_repairs(content_str)


def _candidate_identity_key(candidate_type: str, content: dict) -> str | None:
    """
    The real natural key per candidate_type, matching what
    pipeline/inventory_validator.py's own duplicate checks use — not a
    generic "id" fallback. Found live: role_family and claim_boundary
    payloads don't have an "id" field at all (role_family uses
    family_key; claim_boundary uses a claim_boundary_type-specific
    field), so the earlier generic-"id" extraction silently returned
    None for both — meaning two different role families (or two
    different claim boundaries) proposed in the same session would
    have collapsed into one dedupe bucket, same failure shape as the
    proposed_content-as-string bug this dedupe was already built to
    guard against. Skills are keyed by display_phrase in the real
    validator (_check_duplicate_skill), not by their own "id" field,
    even though skill payloads happen to carry one.
    """
    if candidate_type == "role_family":
        return content.get("family_key")
    if candidate_type == "skill":
        return content.get("display_phrase")
    if candidate_type == "claim_boundary":
        key_field = CLAIM_BOUNDARY_KEY_FIELDS.get(content.get("claim_boundary_type"))
        return content.get(key_field) if key_field else None
    if candidate_type == "resume_config":
        return content.get("role_family_key")
    return content.get("id")


def _set_candidate_identity_key(candidate_type: str, content: dict, identity_value: str) -> dict:
    """
    Inverse of _candidate_identity_key — overrides content's identity
    field to target a specific existing entry, used by conflict
    resolution's "replace" action when the existing entry's real id
    (existing_entry_id, from the conflict payload) differs from the new
    proposal's own id, which happens for a genuine semantic conflict
    (different entries, not a key collision) where nothing forces the
    two ids to match.
    """
    content = dict(content)
    if candidate_type == "role_family":
        content["family_key"] = identity_value
    elif candidate_type == "skill":
        content["display_phrase"] = identity_value
    elif candidate_type == "claim_boundary":
        key_field = CLAIM_BOUNDARY_KEY_FIELDS.get(content.get("claim_boundary_type"))
        if key_field:
            content[key_field] = identity_value
    elif candidate_type == "resume_config":
        content["role_family_key"] = identity_value
    else:
        content["id"] = identity_value
    return content


def _confirmed_candidate_turns(db: Session, session: AgenticChatSession) -> dict[tuple, AgenticChatTurn]:
    """
    Ground truth: every genuinely confirmed candidate proposal in this
    session, computed directly from the DB — not trusted from the
    model's own candidate_turn_ids list. Found live, twice, in separate
    sessions: the model's compiled list can silently omit real confirmed
    items (skills dropped both times, in longer sessions with error
    turns mixed into the numbering) — not model variance, a recurring
    pattern. This function is now the authoritative source for what
    gets promoted; the model's list is only used for a diagnostic
    comparison in _promote_final_review, never to decide inclusion.

    Dedupe by candidate identity (candidate_type, payload id), keeping
    only the highest turn_index — a chapter proposed, rejected, and
    re-proposed under the same id must not double-write; two different
    chapters must not collapse into each other just for sharing
    candidate_type="chapter".

    Turns whose content fails to decode (_decode_content returns None)
    are each kept as their own distinct entry, keyed by turn id — found
    live (2026-07-31): falling back to a shared `None` identity for
    every undecodable turn of a given candidate_type meant multiple
    genuinely different facts that all failed to decode (a real,
    separate model-output bug — literal unescaped control characters in
    narrative_anchor) silently collapsed into a single dedup slot,
    discarding all but the last one before promotion ever saw them —
    compounding the decode failure with a second, independent data-loss
    bug rather than surfacing each one.

    An undecodable turn whose id is already in
    session.target_context["reported_decode_failures"] is excluded
    entirely, not given a synthetic identity — found live (2026-07-31):
    that synthetic identity is permanent and turn-specific, so even
    after a corrected replacement is confirmed and promoted under its
    real, decodable identity, the original broken turn was never
    excluded — it kept getting rediscovered here and re-reported as a
    fresh decode failure on every future final_review, forever, with no
    way for a human or the model to ever resolve it (unlike category-3
    conflicts, decode failures have no resolution UI at all). Once a
    decode failure has been reported once (real signal, "never silent"
    holds), re-litigating the same already-seen failure indefinitely is
    noise, not diligence — same principle as this pipeline's other
    bounded-retry mechanisms, just applied by exclusion here since decode
    failures classify as system_bug, not agent_mistake, and never enter
    the existing bounded-retry path at all.
    """
    target_context = json.loads(session.target_context) if session.target_context else {}
    reported_decode_failures = set(target_context.get("reported_decode_failures", []))

    proposal_turns = (
        db.query(AgenticChatTurn)
        .filter(AgenticChatTurn.session_id == session.id, AgenticChatTurn.turn_type == "propose")
        .all()
    )
    latest_by_identity: dict[tuple, AgenticChatTurn] = {}
    for source_turn in proposal_turns:
        if not source_turn.response:
            continue
        source_response = json.loads(source_turn.response)
        if source_response.get("action") not in ("confirm", "edit"):
            continue
        source_payload = json.loads(source_turn.payload) if source_turn.payload else {}
        candidate_type = source_payload.get("candidate_type")
        if candidate_type is None:
            continue
        content = _decode_content(source_payload, source_response)
        if isinstance(content, dict):
            content_id = _candidate_identity_key(candidate_type, content)
        else:
            if source_turn.id in reported_decode_failures:
                continue
            content_id = f"_undecoded_turn_{source_turn.id}"
        identity_key = (candidate_type, content_id)
        current = latest_by_identity.get(identity_key)
        if current is None or source_turn.turn_index > current.turn_index:
            latest_by_identity[identity_key] = source_turn
    return latest_by_identity


# --- Promotion failure taxonomy (internal design notes (not in this public copy)) ---
# Checked directly against pipeline/inventory_validator.py's real check
# names, not guessed. 4 real categories, not the 5 first assumed —
# duplicate_id only means "same identity," not "same content," so it
# needs a content comparison to tell a true duplicate (category 1) from
# a real conflict (category 3) apart.

_AGENT_MISTAKE_CHECKS = {
    "required_fields", "empty_required_string", "claim_risk_enum",
    "forbidden_claims", "source_facts_exist", "chapter_id_exists",
}

# Fields the proposed payload carries for routing purposes that the
# real stored entry never does (_ROUTING_KEYS_BY_CHANGE_TYPE in
# master_update_applier.py, mirrored here under candidate_type keys
# rather than change_type ones since that's what this file works in) —
# must be stripped before comparing proposed vs. existing content, or
# every comparison would falsely read as "different."
_ROUTING_KEYS_BY_CANDIDATE_TYPE = {
    "fact": ("fact_pool",),
    "bullet": ("bullet_pool",),
    "claim_boundary": ("claim_boundary_type",),
}

_MAX_AGENT_MISTAKE_RETRIES = 2

# Separate, smaller mechanism from _MAX_AGENT_MISTAKE_RETRIES above —
# that one tracks retries cross-request (target_context["retry_counts"])
# because a promotion failure can surface long after the turn was
# generated. This one is a same-request, in-process loop around a single
# generate_next_turn() call (see _generate_verified_turn above), so it
# needs no persisted state of its own.
_MAX_SOURCE_EVIDENCE_RETRIES = 2

# _verify_source_evidence/_normalize_for_match extracted to
# pipeline/source_evidence.py (2026-08-03) so Self-Serve Profile Agent
# Phase 2's bullet-drafting can reuse the same real grounding-check
# implementation instead of a second copy. Aliased here so every
# existing call site below is unchanged.
from pipeline.source_evidence import verify_source_evidence as _verify_source_evidence


def _classify_failure(failure: dict) -> str:
    """
    Returns "duplicate_id" (needs a content comparison to resolve
    further), "agent_mistake" (the agent's own content was structurally
    wrong or policy-violating — fixable by asking it again), or
    "system_bug" (apply-stage failures, unexpected exceptions, or any
    check this taxonomy doesn't recognize — escalate rather than guess).
    """
    if failure.get("stage") != "validate":
        return "system_bug"
    errors = failure.get("error") or []
    check_names = {e.get("check") for e in errors if isinstance(e, dict)}
    if "duplicate_id" in check_names:
        return "duplicate_id"
    if check_names & _AGENT_MISTAKE_CHECKS:
        return "agent_mistake"
    return "system_bug"


def _normalize_for_comparison(candidate_type: str, content: dict) -> dict:
    routing_keys = _ROUTING_KEYS_BY_CANDIDATE_TYPE.get(candidate_type, ())
    return {k: v for k, v in content.items() if k not in routing_keys}


def _content_matches(candidate_type: str, proposed: dict, existing: dict) -> bool:
    """True duplicate vs. real conflict, compared after stripping
    routing keys the proposed payload carries but the stored entry
    never does."""
    return _normalize_for_comparison(candidate_type, proposed) == _normalize_for_comparison(candidate_type, existing)


def _readable_summary(candidate_type: str, content: dict) -> str:
    """Plain-language one-liner for a candidate — used in conflict
    narration, never raw JSON, consistent with every other user-facing
    surface this session type has."""
    if not isinstance(content, dict):
        return str(content)
    if candidate_type == "fact":
        return f"{content.get('title', 'a fact')} — {content.get('mechanism_arc', '')}"
    if candidate_type == "bullet":
        return f"{content.get('title', 'a bullet')}: {content.get('bullet', '')}"
    if candidate_type == "skill":
        return f"{content.get('display_phrase', 'a skill')} ({content.get('claim_status', '')})"
    if candidate_type == "chapter":
        role_title = content.get("role_title") or {}
        return f"{content.get('label', 'a chapter')} — {role_title.get('default', '')}"
    if candidate_type == "role_family":
        family_data = content.get("family_data") or {}
        return f"{content.get('family_key', 'a role family')} — {family_data.get('positioning', '')}"
    if candidate_type == "claim_boundary":
        return content.get("risky_claim") or content.get("claim") or content.get("tool") or "a claim boundary"
    return str(content)


def _persist_conflict_turn(db: Session, session: AgenticChatSession, item: dict) -> None:
    """
    Category 3 (real conflict): constructed and persisted directly, not
    via another model call — the comparison that found this is already
    deterministic, so trusting that over asking the model to re-derive
    it (internal design notes (not in this public copy) §4.1's general
    preference for deterministic code over an extra LLM round-trip
    where the code already knows the answer). Not a new turn type — an
    enriched propose turn (§4.2), with a conflict field the frontend
    renders as 3 resolution buttons instead of confirm/reject.
    """
    candidate_type = item["candidate_type"]
    content = item["content"]
    existing = item["existing"]
    existing_summary = _readable_summary(candidate_type, existing) if existing else "something already on file"
    proposed_summary = _readable_summary(candidate_type, content)
    existing_id = _candidate_identity_key(candidate_type, existing) if existing else None

    narration = (
        f"Something confirmed here doesn't match what's already saved. "
        f"Already on file: {existing_summary} Just confirmed: {proposed_summary} "
        f"Which one's right?"
    )
    payload = {
        "candidate_type": candidate_type,
        "proposed_content": json.dumps(content),
        "source_evidence": None,
        "question": None, "why_needed": None, "compiled_content": None, "candidate_turn_ids": None,
        "conflict": {
            "existing_entry_id": existing_id,
            "existing_entry_summary": existing_summary,
            "resolution_options": ["replace", "keep_both", "discard_proposed"],
        },
    }
    next_index = max((t.turn_index for t in session.turns), default=0) + 1
    turn = AgenticChatTurn(
        session_id=session.id, turn_index=next_index, turn_type="propose",
        narration=narration, payload=json.dumps(payload), requires_response=True,
    )
    db.add(turn)
    db.commit()


def _build_correction_note(db: Session, session: AgenticChatSession, items: list[dict]) -> tuple[Optional[str], bool]:
    """
    Category 2 (agent-fixable mistake): only the agent can produce a
    genuinely corrected proposal, so this returns a system-authored
    note for the caller to feed into generate_next_turn() — the same
    mechanism (and the same bounded-retry principle) already designed
    for a human's reject_reason, just system-written
    (internal design notes (not in this public copy) §3). Retry count is
    tracked per candidate identity in the session's own target_context
    (no schema change needed for a small persisted counter).

    Returns (correction_note, exhausted) — exhausted=True means at
    least one item used up its retries and should degrade to a real,
    visible failure instead of looping (§6, item 2: capped at 2
    attempts — "more risks burning tokens for no real gain on a
    mechanical shape-fixing retry").
    """
    target_context = json.loads(session.target_context) if session.target_context else {}
    retry_counts = target_context.setdefault("retry_counts", {})

    lines = ["SYSTEM CORRECTION NEEDED — the following confirmed item(s) failed to save:"]
    exhausted = False
    for item in items:
        candidate_type, content, failure = item["candidate_type"], item["content"], item["failure"]
        key = f"{candidate_type}:{_candidate_identity_key(candidate_type, content)}"
        count = retry_counts.get(key, 0) + 1
        retry_counts[key] = count
        if count > _MAX_AGENT_MISTAKE_RETRIES:
            exhausted = True
            continue
        errors = failure.get("error") or []
        reasons = "; ".join(e.get("message", "") for e in errors if isinstance(e, dict))
        lines.append(
            f"- {_readable_summary(candidate_type, content)} ({candidate_type}): {reasons} "
            f"(attempt {count} of {_MAX_AGENT_MISTAKE_RETRIES})"
        )

    session.target_context = json.dumps(target_context)
    db.add(session)
    db.commit()

    if exhausted:
        return None, True
    if len(lines) == 1:
        return None, False
    return "\n".join(lines), False


def _resolve_conflict(db: Session, session: AgenticChatSession, pending_turn: AgenticChatTurn, response: dict) -> Optional[str]:
    """
    Real, immediate handling for a conflict-flagged propose turn's
    resolution (internal design notes (not in this public copy) §4.3) —
    replace and discard are deterministic and happen right away, not
    deferred to another final_review pass. keep_both needs the agent to
    regenerate a non-colliding id, so it returns a correction_note for
    the caller to feed into generate_next_turn instead of writing
    anything itself.
    """
    action = response.get("action")
    payload = json.loads(pending_turn.payload) if pending_turn.payload else {}
    candidate_type = payload.get("candidate_type")
    content = _decode_content(payload, response)
    if content is None or candidate_type is None:
        return None

    user_slug = resolve_user_slug(db, session.user_id)

    if action == "replace":
        # Editing the existing entry's own id, not creating a new one —
        # other entries may already reference it (a bullet's
        # source_facts pointing at a fact), and swapping ids would
        # silently break those (§4.3, checked against real
        # apply_change/_replace_list_entry behavior). existing_entry_id
        # comes from the conflict payload, not content's own id — for a
        # semantic (not key-collision) conflict the model's new
        # proposal legitimately has a *different* id than the existing
        # entry it's meant to replace, so content's own id can't be
        # trusted to target the right one.
        existing_entry_id = payload.get("conflict", {}).get("existing_entry_id")
        target_content = dict(content)
        if existing_entry_id:
            target_content = _set_candidate_identity_key(candidate_type, target_content, existing_entry_id)

        add_change_type = _CANDIDATE_TYPE_TO_CHANGE_TYPE.get(candidate_type)
        edit_change_type = add_change_type.replace("add_", "edit_", 1) if add_change_type else None
        if edit_change_type:
            v = validate_change(target_content, edit_change_type, user_slug, run_llm=False)
            if v["can_apply"]:
                apply_change(target_content, edit_change_type, v, user_slug)
            else:
                print(f"[agentic_chat] replace resolution failed validation for turn {pending_turn.id}: {v['deterministic']['errors']}")
        return None

    if action == "keep_both":
        existing_summary = payload.get("conflict", {}).get("existing_entry_summary", "")
        return (
            f"SYSTEM CORRECTION NEEDED — the human wants to keep both this and what's already saved "
            f"({existing_summary}). Re-propose the {candidate_type} with a new, distinguishing id so it "
            f"doesn't collide with the existing one."
        )

    # discard_proposed: nothing to write. Already excluded from future
    # ground-truth confirmed sets since only confirm/edit responses
    # count (_confirmed_candidate_turns) — discard just naturally drops out.
    return None


def _promote_final_review(
    db: Session, session: AgenticChatSession, turn: AgenticChatTurn, onboarding_session,
) -> dict:
    """
    On an approved final_review turn, promote every genuinely confirmed
    candidate in this session — computed as ground truth from the DB
    (_confirmed_candidate_turns), not from the model's own
    candidate_turn_ids list (see that function's docstring for why).
    Real writes via the already-proven
    pipeline/onboarding_promotion.py::promote_confirmed_turns, then
    every failure is classified and routed per the real taxonomy
    (internal design notes (not in this public copy)) rather than left as an
    undifferentiated "failed" entry.
    """
    payload = json.loads(turn.payload) if turn.payload else {}
    model_candidate_turn_ids = set(payload.get("candidate_turn_ids", []))

    latest_by_identity = _confirmed_candidate_turns(db, session)

    # Diagnostic only -- doesn't affect what gets promoted, ground truth
    # above already is what gets promoted. Worth knowing if/how often the
    # model's own compiled list keeps missing real confirmed items.
    missing_from_model = {t.id for t in latest_by_identity.values()} - model_candidate_turn_ids
    if missing_from_model:
        print(
            f"[agentic_chat] final_review turn {turn.id}: model's candidate_turn_ids "
            f"omitted confirmed turn(s) {sorted(missing_from_model)} — promoted from "
            f"ground truth anyway, not from the model's list."
        )

    confirmed_turns = []
    turn_lookup: dict[int, tuple] = {}
    decode_failures = []
    for source_turn in latest_by_identity.values():
        source_payload = json.loads(source_turn.payload) if source_turn.payload else {}
        source_response = json.loads(source_turn.response) if source_turn.response else {}
        candidate_type = source_payload.get("candidate_type")
        content = _decode_content(source_payload, source_response)
        if content is None:
            # Found live (2026-07-31): this used to `continue` here with
            # no trace at all — a confirmed candidate whose proposed_content
            # failed to parse (even after _decode_content's repair attempt)
            # would silently vanish: not promoted, not counted as failed,
            # nothing in promotion_summary, the user never told. Real data
            # loss with zero signal, a direct violation of "never leave
            # the user guessing"
            # (internal design notes (not in this public copy) §6, item 3).
            # Routed through the same real-failure surface every other
            # promotion failure already uses instead.
            decode_failures.append({
                "item_id": source_turn.id,
                "candidate_type": candidate_type,
                "stage": "decode",
                "error": "proposed_content could not be parsed as valid JSON — this item was not saved.",
            })
            continue
        confirmed_turns.append({"turn_id": source_turn.id, "candidate_type": candidate_type, "payload": content})
        turn_lookup[source_turn.id] = (candidate_type, content)

    target_context = json.loads(session.target_context) if session.target_context else {}
    identity_ctx = target_context.get("identity", {})

    # Mark any newly-seen decode failure as reported so
    # _confirmed_candidate_turns excludes it from every future
    # final_review — see that function's docstring for why. Reuses this
    # same target_context load/write, matching _build_correction_note's
    # existing retry_counts persistence pattern.
    if decode_failures:
        already_reported = set(target_context.get("reported_decode_failures", []))
        newly_reported = {f["item_id"] for f in decode_failures} - already_reported
        if newly_reported:
            target_context["reported_decode_failures"] = sorted(already_reported | newly_reported)
            session.target_context = json.dumps(target_context)
            db.add(session)
            db.commit()

    user_slug = resolve_user_slug(db, session.user_id)
    result = promote_confirmed_turns(user_slug, confirmed_turns, identity=identity_ctx)
    result["failed"] = list(result.get("failed", [])) + decode_failures

    # --- Classify every failure per the real taxonomy, not left generic ---
    skipped_duplicates, real_failures, conflict_items, agent_mistake_items = [], [], [], []
    for failure in result["failed"]:
        turn_id = failure["item_id"]
        candidate_type, content = turn_lookup.get(turn_id, (None, None))
        category = _classify_failure(failure)

        if category == "duplicate_id" and content is not None:
            existing = get_existing_entry(candidate_type, content, user_slug)
            if existing is not None and _content_matches(candidate_type, content, existing):
                skipped_duplicates.append({"turn_id": turn_id, "candidate_type": candidate_type})
            else:
                conflict_items.append({"turn_id": turn_id, "candidate_type": candidate_type, "content": content, "existing": existing})
        elif category == "agent_mistake" and content is not None:
            agent_mistake_items.append({"turn_id": turn_id, "candidate_type": candidate_type, "content": content, "failure": failure})
        else:
            real_failures.append(failure)

    if skipped_duplicates:
        print(
            f"[agentic_chat] final_review turn {turn.id}: auto-skipped true duplicate(s), already saved: "
            f"{[d['candidate_type'] for d in skipped_duplicates]}"
        )

    conflict_turn_created = False
    for item in conflict_items:
        _persist_conflict_turn(db, session, item)
        conflict_turn_created = True

    correction_note = None
    if agent_mistake_items and not conflict_turn_created:
        correction_note, exhausted = _build_correction_note(db, session, agent_mistake_items)
        if exhausted:
            real_failures.extend(item["failure"] for item in agent_mistake_items)

    still_outstanding = bool(real_failures) or bool(conflict_items) or bool(correction_note)
    if not still_outstanding:
        # Mirrors the exact transition proven in the Stage 2 mechanism
        # proof run (internal design notes (not in this public copy) §8.2): full
        # promotion success is what triggers pending_human_approval, a
        # separate event from the final_review turn itself (§3's
        # eleventh-pass fix) -- sync_session_status() already set
        # pending_user_confirmation for the turn; this is the second,
        # promotion-outcome-driven transition on top of it.
        session.status = "completed"
        onboarding_session.status = "pending_human_approval"
        db.add(session)
        db.add(onboarding_session)
        db.commit()

    result["failed"] = real_failures
    result["skipped_duplicates"] = skipped_duplicates
    result["correction_note"] = correction_note
    result["conflict_turn_created"] = conflict_turn_created
    return result


def _find_active_session(
    db: Session, user_id: int, session_type: str, persona_group: str | None = None,
) -> Optional[AgenticChatSession]:
    # Idempotent per (user_id, session_type): re-entering an in-progress
    # session returns it rather than starting a duplicate
    # (internal design notes (not in this public copy) §3's concurrency guard, doubling as
    # resumability). session_types in _PERSONA_GROUP_SCOPED_SESSION_TYPES
    # scope further by target_context.persona_group, since one user can
    # have multiple concurrent sessions of that type
    # (internal design notes (not in this public copy) §4.1) — filtered in
    # Python rather than SQL, since target_context is a JSON text column
    # and the number of one user's active sessions is always small.
    candidates = (
        db.query(AgenticChatSession)
        .filter(
            AgenticChatSession.user_id == user_id,
            AgenticChatSession.session_type == session_type,
            AgenticChatSession.status == "active",
        )
        .all()
    )
    if session_type not in _PERSONA_GROUP_SCOPED_SESSION_TYPES:
        return candidates[0] if candidates else None
    for candidate in candidates:
        ctx = json.loads(candidate.target_context) if candidate.target_context else {}
        if ctx.get("persona_group") == persona_group:
            return candidate
    return None


@router.get("/sessions/active")
def get_active_session(
    session_type: str,
    persona_group: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Read-only check for an in-progress session — no side effects,
    unlike POST /sessions (which, on a genuine first visit, would
    trigger a real model call just to check). Lets a start page redirect
    straight into an existing session instead of showing the form and
    silently discarding whatever the user re-enters
    (internal design notes (not in this public copy) §6.3, item #2). persona_group is
    required in practice for schematic_builder (§4.1) — a user with two
    persona groups needs to check each independently, not "any
    schematic_builder session."
    """
    existing = _find_active_session(db, user.id, session_type, persona_group)
    if existing is None:
        return {"session": None}
    return {"session": _session_to_dict(existing, existing.turns)}


@router.post("/sessions")
def create_session(
    body: SessionCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    existing = _find_active_session(
        db, user.id, body.session_type, body.target_context.get("persona_group"),
    )
    if existing is not None:
        turns = existing.turns
        return _session_to_dict(existing, turns)

    session = AgenticChatSession(
        user_id=user.id,
        session_type=body.session_type,
        status="active",
        target_context=json.dumps(body.target_context),
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    if body.session_type in _ONBOARDING_LINKED_SESSION_TYPES:
        ensure_onboarding_session(db, user.id)

    try:
        turn_dict = _generate_verified_turn(session, [], user_slug=resolve_user_slug(db, user.id))
    except NotImplementedError as e:
        # Session row is real and persisted (and will be returned by the
        # idempotent-creation check above on a retry) — only the opening
        # turn couldn't be generated (session_type has no agent configured
        # at all — internal design notes (not in this public copy) §5.1).
        raise HTTPException(status_code=501, detail=str(e))

    persisted_turn = _persist_generated_turn(db, session, turn_dict)
    _maybe_start_sample_generation(db, session, persisted_turn)
    return _session_to_dict(session, session.turns)


@router.get("/sessions/{session_id}")
def get_session(
    session_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _get_owned_session(db, session_id, user)
    turns = (
        db.query(AgenticChatTurn)
        .filter(AgenticChatTurn.session_id == session.id)
        .order_by(AgenticChatTurn.turn_index)
        .all()
    )
    return _session_to_dict(session, turns)


@router.post("/sessions/{session_id}/respond")
def respond(
    session_id: int,
    body: RespondRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _get_owned_session(db, session_id, user)
    pending_turn = _find_pending_turn(db, session)
    if pending_turn is None:
        raise HTTPException(status_code=400, detail="No pending turn awaiting a response on this session")

    payload = json.loads(pending_turn.payload) if pending_turn.payload else {}
    _validate_response_shape(pending_turn.turn_type, body.response, payload)

    pending_turn.response = json.dumps(body.response)
    pending_turn.responded_at = datetime.now(timezone.utc)
    db.add(pending_turn)
    db.commit()
    db.refresh(pending_turn)

    promotion_result = None
    correction_note = None
    conflict_turn_created = False

    if session.session_type in _ONBOARDING_LINKED_SESSION_TYPES:
        onboarding_session = ensure_onboarding_session(db, session.user_id)
        candidate_type = payload.get("candidate_type")
        sync_session_status(db, onboarding_session, pending_turn.turn_type, candidate_type)

        if pending_turn.turn_type == "final_review" and body.response.get("action") == "approve":
            promotion_result = _promote_final_review(db, session, pending_turn, onboarding_session)
            correction_note = promotion_result.get("correction_note")
            conflict_turn_created = promotion_result.get("conflict_turn_created", False)

            # Never silent (internal design notes (not in this public copy) §6,
            # item 3) — persist what actually happened onto the
            # final_review turn's own response, a durable part of the
            # conversation that survives a reload, not an ephemeral API
            # field only this one response body would have carried.
            response_with_outcome = dict(body.response)
            response_with_outcome["promotion_summary"] = {
                "promoted": len(promotion_result.get("promoted", [])),
                "skipped_duplicates": len(promotion_result.get("skipped_duplicates", [])),
                "needs_decision": conflict_turn_created,
                "failed": [
                    {"candidate_type": f.get("candidate_type"), "error": f.get("error")}
                    for f in promotion_result.get("failed", [])
                ],
            }
            pending_turn.response = json.dumps(response_with_outcome)
            db.add(pending_turn)
            db.commit()
        elif pending_turn.turn_type == "propose" and payload.get("conflict"):
            # Category 3 resolution (internal design notes (not in this public copy)
            # §4.3) — replace/discard write immediately and need nothing
            # further; keep_both returns a correction_note for the agent
            # to regenerate with a non-colliding id.
            correction_note = _resolve_conflict(db, session, pending_turn, body.response)

    schematic_promoted = False
    if (
        session.session_type == "schematic_builder"
        and pending_turn.turn_type == "final_review"
        and body.response.get("action") == "approve"
    ):
        # No failure taxonomy here, unlike inventory (per internal design
        # notes, not in this public copy: schematic content has no duplicate/
        # conflict concept) — a successful promotion is unconditional.
        promotion_result = promote_schematic_session(
            db, session, pending_turn, resolve_user_slug(db, session.user_id),
        )
        session.status = "completed"
        db.add(session)
        db.commit()
        schematic_promoted = True

    if conflict_turn_created:
        # The next turn already exists — _promote_final_review persisted
        # it directly, deterministically, not via another model call.
        # Calling generate_next_turn here too would produce a second,
        # redundant turn on top of it.
        return _session_to_dict(session, session.turns)

    if schematic_promoted:
        # Session is done — no further turn to generate (unlike
        # inventory_intake, a completed schematic has no "what's next"
        # for the model to answer; nothing in the prompt asks it to).
        return _session_to_dict(session, session.turns)

    try:
        turn_dict = _generate_verified_turn(
            session, session.turns, correction_note=correction_note, user_slug=resolve_user_slug(db, session.user_id),
        )
    except NotImplementedError as e:
        # The response, status sync, and any promotion above are already
        # committed and real — only generating what the agent says next
        # is unbuilt for this session_type. Surface both: the real
        # outcome of this response, and the reason there's no next turn.
        raise HTTPException(
            status_code=501,
            detail={
                "message": str(e),
                "response_recorded": True,
                "promotion_result": promotion_result,
            },
        )

    persisted_turn = _persist_generated_turn(db, session, turn_dict)
    _maybe_start_sample_generation(db, session, persisted_turn)
    return _session_to_dict(session, session.turns)


@router.post("/sessions/{session_id}/retry")
def retry_session(
    session_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Re-attempts generate_next_turn() against the same history, no new
    human response involved — needed because nothing else lets you
    regenerate without a response to record, and _validate_response_shape
    explicitly rejects responding to an error turn at all
    (internal design notes (not in this public copy) §6.3). Only valid when the session is
    actually stuck on an error turn — retrying a normal pending
    propose/clarify turn doesn't mean anything.
    """
    session = _get_owned_session(db, session_id, user)
    turns = session.turns
    if not turns or turns[-1].turn_type != "error":
        raise HTTPException(status_code=400, detail="This session isn't stuck on an error turn — nothing to retry.")

    try:
        turn_dict = _generate_verified_turn(session, turns, user_slug=resolve_user_slug(db, user.id))
    except NotImplementedError as e:
        raise HTTPException(status_code=501, detail=str(e))

    persisted_turn = _persist_generated_turn(db, session, turn_dict)
    _maybe_start_sample_generation(db, session, persisted_turn)
    return _session_to_dict(session, session.turns)


@router.post("/sessions/{session_id}/abandon")
def abandon_session(
    session_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Sets status = "abandoned" — a real value AgenticChatSession's own
    docstring already names but that nothing else sets
    (internal design notes (not in this public copy) §6.3). Never hard-deletes the row,
    matching every other soft-state in this codebase
    (OnboardingCandidate keeps rejected/superseded rows rather than
    deleting them). General-purpose: works on any active session, not
    gated to the stuck-error case — this pass only wires the UI action
    for that case, but the endpoint itself doesn't assume it.
    """
    session = _get_owned_session(db, session_id, user)
    session.status = "abandoned"
    db.add(session)
    db.commit()
    return {"status": session.status}
