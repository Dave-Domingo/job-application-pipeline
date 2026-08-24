# pipeline/draft2_generator.py
# Draft 2 generator for the job application pipeline.
#
# V1: Deterministic reconciliation layer.
#     Applies clarification answers, records revision intent,
#     flags gaps, confirms forbidden claims are absent.
#     Does NOT rewrite bullets or generate prose.
#
# V2: Claude Sonnet uses this package as input to produce
#     polished final language within the format contract.
#
# Input:  Draft 1 dict, gap report dict, clarification answers from DB
# Output: Draft2Package with revision instructions for V2

import json
import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import load_all_configs, get_safe_framing_map
from pipeline.inventory import get_safe_metrics, get_fact_sections_for_bullet

# SAFE_FRAMING_MAP moved to per-user forbidden_claims.yaml's safe_framing_map
# section — personal (this user's own tool stack and claim boundaries),
# keyed by the same question_group_id taxonomy as gap_analyzer.py's
# question_group_map/question_defaults. See get_safe_framing_map().


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class RevisionInstruction:
    requirement: str
    gap_type: str
    resolution: str  # answered, omitted, adjacent_only, blocked, flagged
    answer: Optional[str]
    allowed_framing: Optional[str]
    supporting_facts: list
    instruction_for_v2: str
    answer_scope: Optional[str]
    question_id: Optional[str]
    question_group_id: Optional[str]

    def to_dict(self) -> dict:
        return {
            "requirement": self.requirement,
            "gap_type": self.gap_type,
            "resolution": self.resolution,
            "answer": self.answer,
            "allowed_framing": self.allowed_framing,
            "supporting_facts": self.supporting_facts,
            "instruction_for_v2": self.instruction_for_v2,
            "answer_scope": self.answer_scope,
            "question_id": self.question_id,
            "question_group_id": self.question_group_id,
        }


@dataclass
class CompressionNote:
    block_id: str
    section: str
    current_word_count: int
    current_char_count: int
    target_word_count: int
    target_char_count: int
    instruction_for_v2: str

    def to_dict(self) -> dict:
        return {
            "block_id": self.block_id,
            "section": self.section,
            "current_word_count": self.current_word_count,
            "current_char_count": self.current_char_count,
            "target_word_count": self.target_word_count,
            "target_char_count": self.target_char_count,
            "instruction_for_v2": self.instruction_for_v2,
        }


@dataclass
class Draft2Package:
    # Core content — same schema as Draft 1
    draft1_content: dict
    draft_version: int = 2

    # Profile — still placeholder
    profile_status: str = "requires_model_generation"
    profile_inputs: dict = field(default_factory=dict)

    # Reconciliation outputs
    changes_made: list = field(default_factory=list)
    revision_notes: list = field(default_factory=list)
    clarification_answers_used: list = field(default_factory=list)
    application_pending_facts: list = field(default_factory=list)
    unaddressed_gaps: list = field(default_factory=list)
    blocked_requirements: list = field(default_factory=list)
    adjacent_framing_notes: list = field(default_factory=list)
    compression_notes: list = field(default_factory=list)
    rule_violations: list = field(default_factory=list)

    # V2 preparation
    revision_instructions: list = field(default_factory=list)
    ready_for_model_rewrite: bool = False
    model_rewrite_context: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "draft_version": self.draft_version,
            "profile_status": self.profile_status,
            "profile_inputs": self.profile_inputs,
            "draft1_content": self.draft1_content,
            "changes_made": self.changes_made,
            "revision_notes": self.revision_notes,
            "clarification_answers_used": self.clarification_answers_used,
            "application_pending_facts": self.application_pending_facts,
            "unaddressed_gaps": self.unaddressed_gaps,
            "blocked_requirements": self.blocked_requirements,
            "adjacent_framing_notes": self.adjacent_framing_notes,
            "compression_notes": [c.to_dict() for c in self.compression_notes],
            "rule_violations": self.rule_violations,
            "revision_instructions": [r.to_dict() for r in self.revision_instructions],
            "ready_for_model_rewrite": self.ready_for_model_rewrite,
            "model_rewrite_context": self.model_rewrite_context,
        }


# ==============================================================================
# CLARIFICATION ANSWER LOADER
# ==============================================================================

def load_clarification_answers(application_id: str, db_session=None) -> list:
    """Load answered clarification questions for this application from the new DB."""
    if db_session is None:
        return []
    from api.models import ClarificationQuestion
    rows = (
        db_session.query(ClarificationQuestion)
        .filter_by(application_id=int(application_id), status="answered")
        .order_by(ClarificationQuestion.answered_at)
        .all()
    )
    return [
        {
            "question_id": r.question_id,
            "question_group_id": r.question_group_id,
            "jd_requirement": r.jd_requirement,
            "gap_type": r.gap_type,
            "answer_text": r.answer_text,
            "answer_scope": r.answer_scope,
            "apply_to_similar": r.apply_to_similar,
        }
        for r in rows
    ]


# ==============================================================================
# FORBIDDEN CLAIM CHECKER
# ==============================================================================

def check_for_forbidden_claims(
    text: str,
    forbidden_tools: list,
    forbidden_claims: list,
) -> list:
    """
    Check a text block for forbidden tools or claims.
    Returns list of violations found.
    """
    text_lower = text.lower()
    violations = []
    for tool in forbidden_tools:
        if tool.lower() in text_lower:
            violations.append(f"Forbidden tool in output: {tool}")
    for claim in forbidden_claims:
        if claim.lower() in text_lower:
            violations.append(f"Forbidden claim in output: {claim}")
    return violations


# ==============================================================================
# GAP RECONCILER
# ==============================================================================

def reconcile_gap(
    missing_req: dict,
    clarification_answers: list,
    safe_framing_map: dict,
) -> RevisionInstruction:
    """
    Produce a RevisionInstruction for a missing requirement.
    Maps clarification answers to this user's safe framing boundaries.
    Never produces actual prose.
    """
    requirement = missing_req.get("jd_requirement", "")
    gap_type = missing_req.get("gap_type", "")
    question_group_id = missing_req.get("question_group_id")

    # Find matching clarification answer
    matching_answer = None
    for ans in clarification_answers:
        if (ans.get("question_group_id") == question_group_id or
                ans.get("jd_requirement", "").lower() == requirement.lower()):
            matching_answer = ans
            break

    # Blocked or high risk — never fill
    if gap_type == "blocked_or_high_risk":
        return RevisionInstruction(
            requirement=requirement,
            gap_type=gap_type,
            resolution="blocked",
            answer=None,
            allowed_framing=None,
            supporting_facts=[],
            instruction_for_v2=(
                f"Do not address '{requirement}'. "
                f"This is a blocked or high-risk claim. Omit entirely."
            ),
            answer_scope=None,
            question_id=None,
            question_group_id=question_group_id,
        )

    # True gap — omit or label adjacent
    if gap_type == "true_gap":
        return RevisionInstruction(
            requirement=requirement,
            gap_type=gap_type,
            resolution="omitted",
            answer=None,
            allowed_framing=None,
            supporting_facts=[],
            instruction_for_v2=(
                f"No inventory coverage for '{requirement}'. "
                f"Omit from resume. Do not invent experience."
            ),
            answer_scope=None,
            question_id=None,
            question_group_id=question_group_id,
        )

    # User confirmation answered
    if gap_type == "user_confirmation_needed" and matching_answer:
        framing = safe_framing_map.get(question_group_id, {})
        answer_text = matching_answer.get("answer_text", "")

        return RevisionInstruction(
            requirement=requirement,
            gap_type=gap_type,
            resolution="answered",
            answer=answer_text,
            allowed_framing=framing.get("allowed_framing"),
            supporting_facts=framing.get("supporting_facts", []),
            instruction_for_v2=framing.get(
                "instruction_for_v2",
                f"Apply answer '{answer_text[:80]}' to address '{requirement}'. "
                f"Use only defensible framing from approved facts."
            ),
            answer_scope=matching_answer.get("answer_scope"),
            question_id=matching_answer.get("question_id"),
            question_group_id=question_group_id,
        )

    # User confirmation not yet answered
    if gap_type == "user_confirmation_needed" and not matching_answer:
        return RevisionInstruction(
            requirement=requirement,
            gap_type=gap_type,
            resolution="flagged",
            answer=None,
            allowed_framing=None,
            supporting_facts=[],
            instruction_for_v2=(
                f"Clarification for '{requirement}' was not answered. "
                f"Do not address this requirement. Flag for review."
            ),
            answer_scope=None,
            question_id=None,
            question_group_id=question_group_id,
        )

    # Default
    return RevisionInstruction(
        requirement=requirement,
        gap_type=gap_type,
        resolution="flagged",
        answer=None,
        allowed_framing=None,
        supporting_facts=[],
        instruction_for_v2=f"Review '{requirement}' before final output.",
        answer_scope=None,
        question_id=None,
        question_group_id=question_group_id,
    )


# ==============================================================================
# WORDING GAP HANDLER
# ==============================================================================

def handle_wording_gap(weak_req: dict) -> dict:
    """
    For wording gaps, produce a revision note without rewriting.
    V2 Claude Sonnet does the actual rewriting.
    """
    req = weak_req.get("jd_requirement", "")
    gap_type = weak_req.get("gap_type", "")
    suggested_fix = weak_req.get("suggested_fix", "")

    return {
        "requirement": req,
        "gap_type": gap_type,
        "current_coverage": weak_req.get("current_coverage", ""),
        "revision_note": suggested_fix,
        "instruction_for_v2": (
            f"Strengthen coverage of '{req}'. "
            f"Current draft partially covers this. "
            f"Use stronger, more specific language from approved facts. "
            f"Do not invent new claims."
        ),
    }


# ==============================================================================
# COMPRESSION NOTE BUILDER
# ==============================================================================

def build_compression_notes(draft1_dict: dict) -> list:
    """
    Find over-budget bullets and build compression instructions for V2.
    Does not attempt to compress in V1.
    """
    notes = []
    for section in draft1_dict.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            if bullet.get("over_budget"):
                notes.append(CompressionNote(
                    block_id=bullet.get("source_block_id", "unknown"),
                    section=section.get("role_title", "unknown"),
                    current_word_count=bullet.get("word_count", 0),
                    current_char_count=bullet.get("char_count", 0),
                    target_word_count=bullet.get("max_words", 28),
                    target_char_count=bullet.get("max_chars", 250),
                    instruction_for_v2=(
                        f"Compress '{bullet.get('label', '')}' bullet. "
                        f"Currently {bullet.get('word_count', 0)} words / "
                        f"{bullet.get('char_count', 0)} chars. "
                        f"Target: {bullet.get('max_words', 28)} words / "
                        f"{bullet.get('max_chars', 250)} chars. "
                        f"Preserve all key metrics and proof points. "
                        f"Remove filler and redundant phrases only."
                    ),
                ))
    return notes


# ==============================================================================
# MAIN DRAFT 2 FUNCTION
# ==============================================================================

def generate_draft_2(
    draft1_dict: dict,
    gap_report_dict: dict,
    application_id: str,
    job_title: str,
    company_name: str,
    parsed_jd: dict,
    db_session=None,
    *,
    user_id: Optional[str] = None,
) -> Draft2Package:
    """
    Generate Draft 2 as a structured reconciliation and preparation package,
    for a specific user's config.

    V1: Deterministic. Records revision intent, applies clarification answers,
        flags gaps and violations. Does not rewrite prose.
    V2: Claude Sonnet uses this package to produce polished final language.

    Args:
        draft1_dict:      Output dict from resume_writer.generate_draft_1()
        gap_report_dict:  Output dict from gap_analyzer.analyze_gaps()
        application_id:   Application ID for loading clarification answers
        job_title:        Job title for context
        company_name:     Company name for context
        parsed_jd:        Parsed JD dict for context
        user_id:          Whose forbidden_claims/safe_framing_map to apply

    Returns:
        Draft2Package dataclass.
    """
    configs = load_all_configs(user_id=user_id)
    forbidden_config = configs["forbidden_claims"]
    forbidden_tools = [
        e["tool"] for e in forbidden_config.get("forbidden_tools", [])
    ]
    forbidden_claims_list = [
        e["claim"] for e in forbidden_config.get("forbidden_claims", [])
    ]
    safe_framing_map = get_safe_framing_map(user_id=user_id)

    # Load clarification answers for this application
    clarification_answers = load_clarification_answers(application_id, db_session=db_session)

    package = Draft2Package(
        draft1_content=copy.deepcopy(draft1_dict),
        profile_status=draft1_dict.get("profile_status", "requires_model_generation"),
        profile_inputs=draft1_dict.get("profile_inputs", {}),
    )

    # --- Process missing requirements ---
    missing_reqs = gap_report_dict.get("missing_requirements", [])
    for missing in missing_reqs:
        instruction = reconcile_gap(missing, clarification_answers, safe_framing_map)

        if instruction.resolution == "answered":
            package.clarification_answers_used.append(instruction.to_dict())
            package.application_pending_facts.append({
                "requirement": instruction.requirement,
                "answer": instruction.answer,
                "allowed_framing": instruction.allowed_framing,
                "supporting_facts": instruction.supporting_facts,
                "scope": "application_specific",
                "question_id": instruction.question_id,
                "question_group_id": instruction.question_group_id,
            })
            package.changes_made.append(
                f"Applied clarification answer for: {instruction.requirement[:60]}"
            )

        elif instruction.resolution == "blocked":
            package.blocked_requirements.append({
                "requirement": instruction.requirement,
                "gap_type": instruction.gap_type,
                "action": "omit",
            })

        elif instruction.resolution == "omitted":
            package.unaddressed_gaps.append({
                "requirement": instruction.requirement,
                "gap_type": instruction.gap_type,
                "action": "omit",
                "note": "No inventory coverage. Do not claim.",
            })

        elif instruction.resolution in ("flagged", "adjacent_only"):
            package.adjacent_framing_notes.append({
                "requirement": instruction.requirement,
                "framing": "adjacent_transferable",
                "note": instruction.instruction_for_v2,
            })

        package.revision_instructions.append(instruction)

    # --- Process wording gaps ---
    weak_reqs = gap_report_dict.get("weak_requirements", [])
    for weak in weak_reqs:
        note = handle_wording_gap(weak)
        package.revision_notes.append(note)
        package.changes_made.append(
            f"Flagged wording gap for V2 rewrite: {weak.get('jd_requirement', '')[:60]}"
        )

    # --- Build compression notes ---
    package.compression_notes = build_compression_notes(draft1_dict)
    if package.compression_notes:
        package.changes_made.append(
            f"Flagged {len(package.compression_notes)} over-budget bullet(s) "
            f"for V2 compression."
        )

    # --- Check for forbidden claims in Draft 1 content ---
    for section in draft1_dict.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            full_text = bullet.get("full_bullet", "")
            violations = check_for_forbidden_claims(
                full_text, forbidden_tools, forbidden_claims_list
            )
            for v in violations:
                package.rule_violations.append({
                    "severity": "fail",
                    "location": bullet.get("source_block_id", "unknown"),
                    "detail": v,
                    "action": "remove before V2 rewrite",
                })

    # --- Build source fact sections for every selected bullet ---
    source_fact_sections_by_bullet = {}
    all_block_ids = [
        b.get("source_block_id") or b.get("id")
        for section in draft1_dict.get("experience_sections", [])
        for b in section.get("bullets", [])
        if b.get("source_block_id") or b.get("id")
    ]
    for block_id in all_block_ids:
        sections = get_fact_sections_for_bullet(block_id, user_id=user_id)
        if sections:
            source_fact_sections_by_bullet[block_id] = sections
        else:
            import logging
            logging.getLogger(__name__).warning(
                "draft2_generator: no source fact sections found for bullet %s "
                "(bullet has no source_facts or section IDs don't resolve to inventory entries)",
                block_id,
            )

    # --- Build model rewrite context for V2 ---
    package.model_rewrite_context = {
        "job_title": job_title,
        "company_name": company_name,
        "role_family": parsed_jd.get("role_family"),
        "sub_family": parsed_jd.get("sub_family"),
        "hard_requirements": parsed_jd.get("hard_requirements", []),
        "source_fact_sections_by_bullet": source_fact_sections_by_bullet,
        "clarification_answers": [
            {
                "requirement": a.get("requirement"),
                "allowed_framing": a.get("allowed_framing"),
                "supporting_facts": a.get("supporting_facts", []),
                "instruction": next(
                    (r.instruction_for_v2 for r in package.revision_instructions
                     if r.requirement == a.get("requirement")),
                    ""
                ),
            }
            for a in package.clarification_answers_used
        ],
        "wording_gaps_to_strengthen": [
            r.get("instruction_for_v2", "") for r in package.revision_notes
        ],
        "bullets_to_compress": [
            c.to_dict() for c in package.compression_notes
        ],
        "blocked_requirements": package.blocked_requirements,
        "unaddressed_gaps": package.unaddressed_gaps,
        "format_contract": draft1_dict.get("format_contract", {}),
    }

    # --- Determine if ready for model rewrite ---
    has_fatal_violations = any(
        v.get("severity") == "fail" for v in package.rule_violations
    )
    has_unanswered = any(
        r.resolution == "flagged" and r.gap_type == "user_confirmation_needed"
        for r in package.revision_instructions
    )

    package.ready_for_model_rewrite = (
        not has_fatal_violations and not has_unanswered
    )

    if not package.ready_for_model_rewrite:
        if has_fatal_violations:
            package.changes_made.append(
                "NOT ready for V2: fatal rule violations detected."
            )
        if has_unanswered:
            package.changes_made.append(
                "NOT ready for V2: unanswered clarification questions remain."
            )

    return package