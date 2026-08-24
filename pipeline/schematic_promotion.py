# pipeline/schematic_promotion.py
# Real write path for Stage 3's schematic-building chat
# (internal design notes (not in this public copy) §7; internal design notes (not in this public copy)
# §4). Mirrors pipeline/onboarding_promotion.py's role for inventory
# without reusing its machinery, deliberately: schematic content is
# freeform markdown prose assembled into one file per (user, persona_group),
# not five typed YAML files, so the shared dispatch system built for the
# latter doesn't fit the former.

import json
from datetime import datetime, timezone

import yaml
from sqlalchemy.orm import Session

from api.models import AgenticChatSession, AgenticChatTurn
from pipeline.paths import get_user_schematic_path, get_user_schematic_config_path


def _section_content(turn: AgenticChatTurn) -> tuple[str, str] | None:
    """
    (target_section, text) for a confirmed propose turn, or None if the
    turn carries nothing promotable. Schematic content is plain prose,
    not JSON — unlike inventory's proposed_content, it's read directly,
    never json.loads()'d.
    """
    if not turn.payload or not turn.response:
        return None
    payload = json.loads(turn.payload)
    response = json.loads(turn.response)
    if response.get("action") not in ("confirm", "edit"):
        return None
    target_section = payload.get("target_section")
    if not target_section:
        return None
    text = response.get("edited_content") if response.get("action") == "edit" else None
    if not text:
        text = payload.get("proposed_content")
    if not text:
        return None
    return target_section, text


def _confirmed_section_turns(db_session: Session, session_id: int) -> dict[str, AgenticChatTurn]:
    """
    Ground truth: the latest confirmed `propose` turn per
    `target_section`, computed directly from the DB — not trusted from
    the model's own `candidate_turn_ids` list on the approved
    `final_review` turn. Same fix already proven necessary for
    inventory's `_confirmed_candidate_turns()`
    (internal design notes (not in this public copy) §6.4), applied here proactively rather
    than rediscovered a third time (§7, corrected 2026-07-30).

    A section proposed, confirmed, then re-proposed and re-confirmed
    after an `approve_partial`/`reject` cycle produces two confirmed
    `propose` turns for the same `target_section` at different
    `turn_index` — keeping only the highest-index one per section is
    what prevents stale content sitting next to its own replacement in
    the assembled file.
    """
    proposal_turns = (
        db_session.query(AgenticChatTurn)
        .filter(AgenticChatTurn.session_id == session_id, AgenticChatTurn.turn_type == "propose")
        .all()
    )
    latest_by_section: dict[str, AgenticChatTurn] = {}
    for turn in proposal_turns:
        result = _section_content(turn)
        if result is None:
            continue
        target_section, _ = result
        current = latest_by_section.get(target_section)
        if current is None or turn.turn_index > current.turn_index:
            latest_by_section[target_section] = turn
    return latest_by_section


def _confirmed_word_count_ceiling(ordered_turns: list[AgenticChatTurn]) -> int | None:
    """
    Ground truth for the Length section's confirmed word_count_ceiling,
    read directly from that section's own confirmed propose-turn
    payload — not from final_review's compiled copy of it (same
    ground-truth-over-model-claim principle as
    _confirmed_section_turns above). Matched by which turn actually
    carries a non-null value, not by string-matching target_section
    against a literal "Length" — target_section is freeform model text,
    not a fixed enum, so content presence is the only reliable signal.
    """
    for turn in ordered_turns:
        if not turn.payload:
            continue
        payload = json.loads(turn.payload)
        ceiling = payload.get("word_count_ceiling")
        if isinstance(ceiling, int):
            return ceiling
    return None


def promote_schematic_session(
    db_session: Session,
    session: AgenticChatSession,
    final_review_turn: AgenticChatTurn,
    user_slug: str,
) -> dict:
    """
    Writes the real per-(user, persona_group) schematic file. Only
    called on `response.action == "approve"` — `approve_partial` and
    `reject` never reach here (§7: "approve_partial doesn't write
    anything," it narrows the session back to more propose/clarify
    turns instead).
    """
    target_context = json.loads(session.target_context) if session.target_context else {}
    persona_group = target_context.get("persona_group")
    if not persona_group:
        raise ValueError(f"session {session.id} has no persona_group in target_context")

    ground_truth = _confirmed_section_turns(db_session, session.id)
    ordered_turns = sorted(ground_truth.values(), key=lambda t: t.turn_index)

    # Diagnostic-only comparison against the model's own compiled list —
    # never used to decide what gets written (§7, same principle as
    # inventory's _confirmed_candidate_turns).
    review_payload = json.loads(final_review_turn.payload) if final_review_turn.payload else {}
    model_claimed_ids = set(review_payload.get("candidate_turn_ids") or [])
    ground_truth_ids = {t.id for t in ordered_turns}
    if model_claimed_ids != ground_truth_ids:
        print(
            f"[schematic_promotion] session {session.id}: model's candidate_turn_ids "
            f"{sorted(model_claimed_ids)} != ground truth {sorted(ground_truth_ids)} — "
            f"promoting ground truth, not the model's list."
        )

    sections: list[tuple[str, str]] = []
    for turn in ordered_turns:
        result = _section_content(turn)
        if result is not None:
            sections.append(result)

    body = "\n\n".join(f"## {section}\n\n{text.strip()}" for section, text in sections)
    assembled = body.strip() + "\n"

    schematic_path = get_user_schematic_path(user_slug, persona_group)
    schematic_path.parent.mkdir(parents=True, exist_ok=True)
    schematic_path.write_text(assembled, encoding="utf-8")

    word_count_ceiling = _confirmed_word_count_ceiling(ordered_turns)
    config_path = get_user_schematic_config_path(user_slug, persona_group)
    if word_count_ceiling is not None:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            yaml.safe_dump({"word_count_ceiling": word_count_ceiling}, default_flow_style=False),
            encoding="utf-8",
        )
    elif config_path.exists():
        # A re-promotion (e.g. after a correction cycle) where Length was
        # skipped this time shouldn't leave a stale ceiling from a prior
        # promotion silently in force.
        config_path.unlink()

    return {
        "file_path": str(schematic_path),
        "persona_group": persona_group,
        "sections_written": [section for section, _ in sections],
        "word_count_ceiling": word_count_ceiling,
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
