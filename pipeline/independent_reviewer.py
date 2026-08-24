# pipeline/independent_reviewer.py
# Independent review node for the job application pipeline.
#
# V1: Deterministic structural reviewer and risk scanner.
#     Checks format, traceability, coverage, forbidden phrases,
#     soft style flags, and internal consistency.
#     Does NOT assess voice, persuasion, or hiring-manager impact.
#
# V2: Gemini Flash reads the actual draft text and JD together
#     to provide genuine fresh-eyes hiring-manager critique.
#     Uses prompt in prompts/independent_reviewer.md.
#
# Output has two sections:
#   independent_review   - deterministic approximations of hiring-manager signals
#   technical_validation - structural pipeline checks
#
# Review method: deterministic_structural_with_flag_scan

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import load_all_configs, get_forbidden_tools, get_soft_style_flags, get_claimable_fundamentals
from pipeline.model_caller import call_model, ModelCallError

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "independent_reviewer.md"


# ==============================================================================
# SEVERITY LEVELS
# ==============================================================================

HARD_FAIL = "hard_fail"
WARNING = "warning"
NOTE = "note"


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class ReviewFinding:
    severity: str          # hard_fail, warning, note
    category: str          # coverage, style, format, traceability, leakage, etc.
    finding: str           # what was found
    location: str          # where in the draft
    suggestion: str        # what to do about it

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "category": self.category,
            "finding": self.finding,
            "location": self.location,
            "suggestion": self.suggestion,
        }


@dataclass
class IndependentReviewPackage:
    # Summary
    overall_assessment: str = ""
    review_method: str = "deterministic_structural_with_flag_scan"

    # Deterministic review sections (always populated)
    independent_review: dict = field(default_factory=dict)
    technical_validation: dict = field(default_factory=dict)

    # Prioritized outputs for reconciler
    highest_value_edits: list = field(default_factory=list)
    risk_flags: list = field(default_factory=list)
    do_not_change: list = field(default_factory=list)

    # Scores
    structural_quality_score: int = 0
    coverage_score: int = 0

    # V2 readiness
    v2_ready: bool = False
    hard_fail_count: int = 0
    warning_count: int = 0

    # Model critique (populated only in live mode — separate from deterministic checks)
    model_critique: Optional[dict] = None
    model_review_status: str = "not_run"   # not_run | success | skipped | error
    model_review_error_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "overall_assessment": self.overall_assessment,
            "review_method": self.review_method,
            "independent_review": self.independent_review,
            "technical_validation": self.technical_validation,
            "highest_value_edits": self.highest_value_edits,
            "risk_flags": self.risk_flags,
            "do_not_change": self.do_not_change,
            "structural_quality_score": self.structural_quality_score,
            "coverage_score": self.coverage_score,
            "v2_ready": self.v2_ready,
            "hard_fail_count": self.hard_fail_count,
            "warning_count": self.warning_count,
            "model_critique": self.model_critique,
            "model_review_status": self.model_review_status,
            "model_review_error_type": self.model_review_error_type,
        }


# ==============================================================================
# TEXT UTILITIES
# ==============================================================================

def get_all_final_facing_text(draft2: dict) -> list[tuple[str, str]]:
    """
    Extract all final-facing text fields as (location, text) tuples.
    These are fields that could appear in the rendered resume.
    """
    fields = []
    draft1 = draft2.get("draft1_content", {})

    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown section")
        for bullet in section.get("bullets", []):
            fields.append((f"{role} bullet", bullet.get("full_bullet", "")))
            fields.append((f"{role} label", bullet.get("label", "")))
            fields.append((f"{role} text", bullet.get("text", "")))

    for skill in draft1.get("skills", []):
        fields.append(("skills section", skill))

    edu = draft1.get("education", "")
    if edu:
        fields.append(("education", edu))

    return fields


INTERNAL_LEAK_PHRASES = [
    "revision_note",
    "compression_note",
    "pending_fact",
    "adjacent_framing",
    "instruction_for_v2",
    "allowed_framing",
    "question_group_id",
    "source_block_id",
    "[type your answer",
    "gap_type",
    "needs_user_input",
]


def check_internal_leakage(
    final_facing_fields: list[tuple[str, str]]
) -> list[ReviewFinding]:
    """Check that internal pipeline metadata has not leaked into final-facing text."""
    findings = []
    for location, text in final_facing_fields:
        text_lower = text.lower()
        for phrase in INTERNAL_LEAK_PHRASES:
            if phrase.lower() in text_lower:
                findings.append(ReviewFinding(
                    severity=HARD_FAIL,
                    category="leakage",
                    finding=f"Internal metadata phrase '{phrase}' found in final-facing field.",
                    location=location,
                    suggestion="Remove internal metadata before render. Check draft generation logic.",
                ))
    return findings


# ==============================================================================
# INDEPENDENT REVIEW CHECKS
# ==============================================================================

def check_requirement_coverage(
    parsed_jd: dict,
    gap_report: dict,
    draft2: dict,
) -> list[ReviewFinding]:
    """Check that hard requirements have coverage status."""
    findings = []
    hard_reqs = parsed_jd.get("hard_requirements", [])
    covered = {r.get("jd_requirement", "").lower()
               for r in gap_report.get("covered_requirements", [])}
    weak = {r.get("jd_requirement", "").lower()
            for r in gap_report.get("weak_requirements", [])}
    missing = gap_report.get("missing_requirements", [])

    for req in hard_reqs:
        req_lower = req.lower()
        if req_lower not in covered and req_lower not in weak:
            is_missing = any(
                m.get("jd_requirement", "").lower() == req_lower
                for m in missing
            )
            if is_missing:
                gap_type = next(
                    (m.get("gap_type") for m in missing
                     if m.get("jd_requirement", "").lower() == req_lower),
                    "unknown"
                )
                if gap_type in ("blocked_or_high_risk", "true_gap"):
                    findings.append(ReviewFinding(
                        severity=NOTE,
                        category="coverage",
                        finding=f"Requirement not addressed: '{req[:60]}' ({gap_type})",
                        location="gap_report",
                        suggestion="Confirmed omission. Do not fill. Note in review package.",
                    ))
                else:
                    findings.append(ReviewFinding(
                        severity=WARNING,
                        category="coverage",
                        finding=f"Requirement has no clear coverage: '{req[:60]}'",
                        location="gap_report",
                        suggestion="Check if Draft 2 addresses this or flag for V2 model.",
                    ))

    # Check coverage score
    total = len(hard_reqs)
    if total > 0:
        addressed = len(covered) + len(weak)
        coverage_pct = int((addressed / total) * 100)
    else:
        coverage_pct = 100

    return findings, coverage_pct


def check_soft_style_flags(
    final_facing_fields: list[tuple[str, str]],
    soft_flags: list,
    hard_banned: list,
) -> list[ReviewFinding]:
    """Scan final-facing text for soft style flags and hard-banned phrases."""
    findings = []

    for location, text in final_facing_fields:
        text_lower = text.lower()

        # Hard-banned phrases
        for phrase in hard_banned:
            if phrase.lower() in text_lower:
                findings.append(ReviewFinding(
                    severity=HARD_FAIL,
                    category="forbidden_phrase",
                    finding=f"Hard-banned phrase detected: '{phrase}'",
                    location=location,
                    suggestion=f"Remove '{phrase}' before render. Check forbidden_claims.yaml.",
                ))

        # Soft style flags
        for flag_entry in soft_flags:
            phrase = flag_entry.get("phrase", "")
            if phrase.lower() in text_lower:
                findings.append(ReviewFinding(
                    severity=WARNING,
                    category="soft_style_flag",
                    finding=f"Soft style flag: '{phrase}' — needs specific evidence.",
                    location=location,
                    suggestion=flag_entry.get(
                        "rewrite_guidance",
                        "Replace with specific facts, mechanisms, or outputs."
                    ),
                ))

    return findings


def _fundamentals_phrase_str(p) -> str:
    """
    Some entries in forbidden_claims.yaml's approved_skill_phrases lists
    are written like "- Business Intelligence Fundamentals: Tableau" —
    valid as a phrase, but YAML parses the colon as key:value, so this
    item comes through as a dict instead of a string. Reconstructs the
    intended phrase rather than crashing.
    """
    if isinstance(p, dict):
        k, v = next(iter(p.items()))
        return f"{k}: {v}"
    return str(p)


def check_forbidden_tools_in_output(
    final_facing_fields: list[tuple[str, str]],
    forbidden_tools: list,
    claimable_fundamentals: list = None,
) -> list[ReviewFinding]:
    """
    Check that no forbidden tools appear in final-facing text — except
    a tool's own approved fundamentals-level phrasing from
    forbidden_claims.yaml's claimable_fundamentals section ("Tableau
    Fundamentals," "SQL Fundamentals"). Same bug and same fix as
    pipeline/audit_resume.py's check_forbidden_tools() (2026-06-26) -
    this function ran the identical naive substring check, earlier in
    the pipeline, so the fix needs to live in both places rather than
    just the one audit_resume.py caught first.
    """
    findings = []
    fundamentals_by_tool = {
        entry["tool"].lower(): entry for entry in (claimable_fundamentals or [])
    }

    for location, text in final_facing_fields:
        text_lower = text.lower()
        for tool in forbidden_tools:
            tool_lower = tool.lower()
            if tool_lower not in text_lower:
                continue

            fundamentals = fundamentals_by_tool.get(tool_lower)
            if fundamentals:
                approved = [_fundamentals_phrase_str(p).lower() for p in fundamentals.get("approved_skill_phrases", [])]
                blocked = [_fundamentals_phrase_str(p).lower() for p in fundamentals.get("blocked_phrases", [])]
                has_approved = any(p in text_lower for p in approved)
                has_blocked = any(p in text_lower for p in blocked)

                if has_blocked:
                    findings.append(ReviewFinding(
                        severity=HARD_FAIL,
                        category="forbidden_tool",
                        finding=f"Blocked-scale claim for '{tool}' detected in final-facing field: "
                                f"overstates beyond the approved fundamentals-level phrasing.",
                        location=location,
                        suggestion=f"Use only the approved fundamentals-level phrasing for '{tool}'.",
                    ))
                    continue
                if has_approved:
                    continue  # approved fundamentals phrasing — not a violation

            findings.append(ReviewFinding(
                severity=HARD_FAIL,
                category="forbidden_tool",
                finding=f"Forbidden tool '{tool}' detected in final-facing field.",
                location=location,
                suggestion=f"Remove '{tool}'. Use only approved tools from master inventory.",
            ))
    return findings


def check_profile_status(draft2: dict) -> list[ReviewFinding]:
    """Check profile generation status."""
    findings = []
    status = draft2.get("profile_status", "unknown")
    if status == "requires_model_generation":
        findings.append(ReviewFinding(
            severity=NOTE,
            category="profile",
            finding="Profile is a placeholder. Requires V2 model generation.",
            location="profile",
            suggestion="V2 Claude Sonnet will generate profile from profile_inputs.",
        ))
    return findings


def check_jd_phrase_overuse(
    final_facing_fields: list[tuple[str, str]],
    parsed_jd: dict,
) -> list[ReviewFinding]:
    """
    Check for exact JD phrase overuse in bullets.
    Flags if a phrase from the JD title appears verbatim 3+ times.
    """
    findings = []
    jd_title_words = [
        w.lower() for w in parsed_jd.get("role_family", "").split()
        if len(w) > 5
    ]
    all_text = " ".join(text for _, text in final_facing_fields).lower()

    for word in jd_title_words:
        count = all_text.count(word)
        if count >= 4:
            findings.append(ReviewFinding(
                severity=WARNING,
                category="jd_mirroring",
                finding=f"JD keyword '{word}' appears {count} times. May sound like JD mirroring.",
                location="experience_sections",
                suggestion="Vary language. Use synonyms or specific proof points instead.",
            ))

    return findings


# ==============================================================================
# TECHNICAL VALIDATION CHECKS
# ==============================================================================

def check_bullet_count(draft1: dict) -> ReviewFinding | None:
    """Check total bullet count against target."""
    total = draft1.get("total_bullets", 0)
    target = draft1.get("target_bullets", 9)
    if total == target:
        return None
    severity = WARNING if abs(total - target) <= 2 else HARD_FAIL
    return ReviewFinding(
        severity=severity,
        category="format",
        finding=f"Bullet count is {total}, target is {target}.",
        location="experience_sections",
        suggestion="Adjust section allocation to reach target bullet count.",
    )


def check_bullet_labels(draft1: dict) -> list[ReviewFinding]:
    """Check that all bullets have labels before colons."""
    findings = []
    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown")
        for bullet in section.get("bullets", []):
            label = bullet.get("label", "")
            if not label or label.strip() == "":
                findings.append(ReviewFinding(
                    severity=HARD_FAIL,
                    category="format",
                    finding="Bullet missing label before colon.",
                    location=f"{role}",
                    suggestion="Add a 2-6 word label before the colon.",
                ))
            elif len(label.split()) > 6:
                findings.append(ReviewFinding(
                    severity=WARNING,
                    category="format",
                    finding=f"Bullet label '{label[:40]}' is too long ({len(label.split())} words).",
                    location=f"{role}",
                    suggestion="Shorten label to 6 words or fewer.",
                ))
    return findings


def check_source_traceability(draft1: dict) -> list[ReviewFinding]:
    """Check that all bullets have source block IDs."""
    findings = []
    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown")
        for bullet in section.get("bullets", []):
            if not bullet.get("source_block_id"):
                findings.append(ReviewFinding(
                    severity=HARD_FAIL,
                    category="traceability",
                    finding="Bullet has no source_block_id.",
                    location=f"{role} — {bullet.get('label', 'unknown')}",
                    suggestion="Every bullet must trace to an approved source block.",
                ))
            if bullet.get("source_block_id", "").startswith("[MISSING"):
                findings.append(ReviewFinding(
                    severity=HARD_FAIL,
                    category="traceability",
                    finding=f"Source block not found in inventory: {bullet.get('source_block_id')}",
                    location=f"{role}",
                    suggestion="Check master_inventory.yaml bullet bank.",
                ))
    return findings


def check_over_budget_bullets(draft1: dict) -> list[ReviewFinding]:
    """List all over-budget bullets as warnings."""
    findings = []
    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown")
        for bullet in section.get("bullets", []):
            if bullet.get("over_budget"):
                findings.append(ReviewFinding(
                    severity=WARNING,
                    category="compression",
                    finding=(
                        f"Bullet '{bullet.get('label', '')[:40]}' is over budget: "
                        f"{bullet.get('word_count', 0)} words / "
                        f"{bullet.get('char_count', 0)} chars. "
                        f"Target: {bullet.get('max_words', 28)} words."
                    ),
                    location=f"{role}",
                    suggestion="V2 model will compress. Flag for review.",
                ))
    return findings


def check_unresolved_clarifications(draft2: dict, application_id: str, db_session=None) -> list[ReviewFinding]:
    """Check for unanswered clarification questions."""
    findings = []
    if db_session is None:
        return findings
    from api.models import ClarificationQuestion
    pending_count = (
        db_session.query(ClarificationQuestion)
        .filter_by(application_id=int(application_id), status="pending")
        .count()
    )
    if pending_count > 0:
        findings.append(ReviewFinding(
            severity=HARD_FAIL,
            category="clarification",
            finding=f"{pending_count} unanswered clarification question(s) remain.",
            location="clarification_questions",
            suggestion="Answer all clarifications before proceeding to Draft 3.",
        ))
    return findings


def check_section_allocation(draft1: dict) -> list[ReviewFinding]:
    """
    Check that no single chapter dominates the resume's bullet allocation.
    Generic across however many chapters this user has defined — not
    hardcoded to exactly two (the old version only ever recognized
    "Franchise Ops"/"Owner" and "Logistics"/"Manager" title text, silently
    ignoring any other chapter, including Joe's own ai_projects one).
    """
    findings = []
    sections = draft1.get("experience_sections", [])
    counts = {
        (s.get("section_id") or s.get("role_title", "unknown")): len(s.get("bullets", []))
        for s in sections
    }
    total = sum(counts.values())
    if total == 0 or len(counts) < 2:
        return findings

    for section_id, count in counts.items():
        pct = count / total
        if pct > 0.7:
            findings.append(ReviewFinding(
                severity=WARNING,
                category="allocation",
                finding=f"'{section_id}' section is {count}/{total} bullets ({int(pct*100)}%). May over-index on this chapter.",
                location="experience_sections",
                suggestion="Consider whether other chapters' bullets better serve this role family.",
            ))
    return findings


def check_v2_readiness(draft2: dict) -> list[ReviewFinding]:
    """Check whether the Draft 2 package is marked ready for model rewrite."""
    findings = []
    if not draft2.get("ready_for_model_rewrite", False):
        findings.append(ReviewFinding(
            severity=HARD_FAIL,
            category="v2_readiness",
            finding="Draft 2 package is not marked ready_for_model_rewrite.",
            location="draft2_package",
            suggestion="Resolve all fatal violations and unanswered clarifications first.",
        ))
    return findings


# ==============================================================================
# SCORE BUILDERS
# ==============================================================================

def calculate_structural_quality_score(
    all_findings: list[ReviewFinding],
    total_bullets: int,
) -> int:
    """
    Calculate a structural quality score 0-100.
    Starts at 100, deducts for violations.
    """
    score = 100
    for f in all_findings:
        if f.severity == HARD_FAIL:
            score -= 15
        elif f.severity == WARNING:
            score -= 5
        elif f.severity == NOTE:
            score -= 1
    return max(0, min(100, score))


# ==============================================================================
# SUMMARY BUILDER
# ==============================================================================

def build_overall_assessment(
    ir_findings: list[ReviewFinding],
    tv_findings: list[ReviewFinding],
    coverage_score: int,
    structural_score: int,
    draft1: dict,
) -> str:
    """Build a plain-language overall assessment string."""
    hard_fails = sum(
        1 for f in ir_findings + tv_findings if f.severity == HARD_FAIL
    )
    warnings = sum(
        1 for f in ir_findings + tv_findings if f.severity == WARNING
    )
    over_budget = sum(
        1 for section in draft1.get("experience_sections", [])
        for bullet in section.get("bullets", [])
        if bullet.get("over_budget")
    )
    total_bullets = draft1.get("total_bullets", 0)

    parts = []
    parts.append(
        f"Structural quality: {structural_score}/100. "
        f"Coverage: {coverage_score}%."
    )
    if hard_fails:
        parts.append(f"{hard_fails} hard fail(s) must be resolved before Draft 3.")
    if warnings:
        parts.append(f"{warnings} warning(s) flagged for review.")
    if over_budget:
        parts.append(
            f"{over_budget} of {total_bullets} bullets over word/char budget — "
            f"flagged for V2 compression."
        )
    parts.append("Profile requires V2 model generation.")
    parts.append(
        "Note: V1 review is structural only. "
        "Voice, persuasion, and hiring-manager impact assessment requires V2 model."
    )
    return " ".join(parts)


def build_highest_value_edits(
    ir_findings: list[ReviewFinding],
    tv_findings: list[ReviewFinding],
    draft2: dict,
) -> list[str]:
    """Extract the top 5 actionable edits for the reconciler."""
    edits = []

    # Hard fails first
    for f in ir_findings + tv_findings:
        if f.severity == HARD_FAIL and len(edits) < 5:
            edits.append(f"[REQUIRED] {f.finding} — {f.suggestion}")

    # Over-budget compression
    compression = draft2.get("compression_notes", [])
    if compression and len(edits) < 5:
        edits.append(
            f"Compress {len(compression)} over-budget bullet(s) to meet "
            f"word/char targets in V2 rewrite."
        )

    # Wording gaps
    revision_notes = draft2.get("revision_notes", [])
    if revision_notes and len(edits) < 5:
        edits.append(
            f"Strengthen {len(revision_notes)} wording gap(s) in V2 rewrite: "
            f"{', '.join(r.get('requirement', '')[:30] for r in revision_notes[:3])}."
        )

    # Profile
    if len(edits) < 5:
        edits.append("Generate profile using profile_inputs in V2 model call.")

    return edits[:5]


# ==============================================================================
# MODEL CRITIQUE (V2 — live mode only)
# ==============================================================================

def _build_draft_content_summary(draft2_dict: dict) -> str:
    """Extract final-facing resume text into a compact string for the model prompt."""
    lines = []
    draft1 = draft2_dict.get("draft1_content", {})

    profile = draft1.get("profile") or draft1.get("profile_placeholder", "")
    if profile:
        lines.append(f"PROFILE:\n{profile}\n")

    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "Role")
        lines.append(f"ROLE: {role}")
        for bullet in section.get("bullets", []):
            label = bullet.get("label", "")
            text = bullet.get("text", bullet.get("full_bullet", ""))
            lines.append(f"  - {label}: {text}" if label else f"  - {text}")
        lines.append("")

    skills = draft1.get("skills", [])
    if skills:
        lines.append(f"SKILLS: {', '.join(skills)}")

    education = draft1.get("education", "")
    if education:
        lines.append(f"EDUCATION: {education}")

    return "\n".join(lines).strip()


def _run_model_critique(
    draft2_dict: dict,
    parsed_jd: dict,
    application_id: str,
    *,
    user_id: Optional[str] = None,
) -> tuple[Optional[dict], str, Optional[str]]:
    """
    Call Gemini Flash for a fresh-eyes hiring-manager critique.

    Returns (critique_dict, status, error_type).
    If the call fails, returns (None, "error", error_type) — deterministic
    review is not affected.
    """
    import json as _json

    configs = load_all_configs(user_id=user_id)
    stub_mode = configs.get("models", {}).get("stub_mode", True)

    if stub_mode:
        return None, "skipped", None

    # Load prompt template
    try:
        prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
    except Exception as e:
        return None, "error", "prompt_load_error"

    # Build substitution values
    jd_summary = (
        f"Role: {parsed_jd.get('role_family', '—')} / {parsed_jd.get('sub_family', '—')}\n"
        f"Seniority: {parsed_jd.get('seniority_level', '—')}\n"
        f"Hard requirements:\n" +
        "\n".join(f"  - {r}" for r in (parsed_jd.get("hard_requirements") or [])[:10])
    )
    hard_requirements = "\n".join(
        f"- {r}" for r in (parsed_jd.get("hard_requirements") or [])[:10]
    )
    draft_content = _build_draft_content_summary(draft2_dict)

    # Substitute into prompt (strip comment header lines, keep instructions)
    prompt_body = "\n".join(
        line for line in prompt_template.splitlines()
        if not line.startswith("#")
    ).strip()
    prompt_body = (
        prompt_body
        .replace("{jd_summary}", jd_summary)
        .replace("{hard_requirements}", hard_requirements)
        .replace("{draft_content}", draft_content)
    )

    messages = [{"role": "user", "content": prompt_body}]

    try:
        response = call_model(
            node_name="independent_reviewer",
            messages=messages,
            application_id=application_id,
            prompt_path=str(_PROMPT_PATH),
        )
    except ModelCallError as e:
        return None, "error", e.error_type

    # Parse JSON response
    raw = response.content.strip()
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    try:
        critique = _json.loads(raw)
    except Exception:
        return None, "error", "invalid_response"

    # Validate minimum expected keys
    expected = {
        "overall_assessment", "top_strengths", "top_risks",
        "claim_safety_concerns", "screening_concerns",
        "missing_context_questions", "recommended_next_actions",
    }
    if not expected.issubset(critique.keys()):
        return None, "error", "invalid_response"

    return critique, "success", None


# ==============================================================================
# MAIN REVIEW FUNCTION
# ==============================================================================

def run_independent_review(
    draft2_dict: dict,
    parsed_jd: dict,
    gap_report: dict,
    application_id: str,
    db_session=None,
    *,
    user_id: Optional[str] = None,
) -> IndependentReviewPackage:
    """
    Run the V1 independent structural review and risk scan, for a
    specific user's config.

    V1: Deterministic structural checks plus forbidden phrase / soft style
        flag scanning. Does not assess voice, persuasion, or hiring impact.
    V2: Gemini Flash reads draft and JD for genuine fresh-eyes critique.

    Args:
        draft2_dict:     Output dict from draft2_generator.generate_draft_2()
        parsed_jd:       Parsed JD dict
        gap_report:      Gap report dict
        application_id:  For checking clarification status in DB
        user_id:         Whose forbidden_claims/tools config to check against

    Returns:
        IndependentReviewPackage dataclass.
    """
    configs = load_all_configs(user_id=user_id)
    forbidden_tools = get_forbidden_tools(user_id=user_id)
    claimable_fundamentals = get_claimable_fundamentals(user_id=user_id)
    soft_flags = get_soft_style_flags(user_id=user_id)
    forbidden_phrases_config = configs["forbidden_claims"].get(
        "forbidden_phrases", {}
    )
    hard_banned = (
        forbidden_phrases_config.get("generic_filler", []) +
        forbidden_phrases_config.get("defensive_and_apologetic", [])
    )

    draft1 = draft2_dict.get("draft1_content", {})
    final_facing = get_all_final_facing_text(draft2_dict)

    package = IndependentReviewPackage()

    # ==== INDEPENDENT REVIEW SECTION ====
    ir_findings = []

    # Coverage
    coverage_findings, coverage_score = check_requirement_coverage(
        parsed_jd, gap_report, draft2_dict
    )
    ir_findings.extend(coverage_findings)

    # Soft style flags
    ir_findings.extend(check_soft_style_flags(
        final_facing, soft_flags, hard_banned
    ))

    # Forbidden tools
    ir_findings.extend(check_forbidden_tools_in_output(
        final_facing, forbidden_tools, claimable_fundamentals
    ))

    # Profile status
    ir_findings.extend(check_profile_status(draft2_dict))

    # JD phrase overuse
    ir_findings.extend(check_jd_phrase_overuse(final_facing, parsed_jd))

    # Internal leakage
    ir_findings.extend(check_internal_leakage(final_facing))

    package.independent_review = {
        "findings": [f.to_dict() for f in ir_findings],
        "finding_count": len(ir_findings),
        "hard_fails": sum(1 for f in ir_findings if f.severity == HARD_FAIL),
        "warnings": sum(1 for f in ir_findings if f.severity == WARNING),
        "notes": sum(1 for f in ir_findings if f.severity == NOTE),
    }

    # ==== TECHNICAL VALIDATION SECTION ====
    tv_findings = []

    # Bullet count
    bc = check_bullet_count(draft1)
    if bc:
        tv_findings.append(bc)

    # Bullet labels
    tv_findings.extend(check_bullet_labels(draft1))

    # Source traceability
    tv_findings.extend(check_source_traceability(draft1))

    # Over-budget bullets
    tv_findings.extend(check_over_budget_bullets(draft1))

    # Section allocation
    tv_findings.extend(check_section_allocation(draft1))

    # Unresolved clarifications
    tv_findings.extend(check_unresolved_clarifications(draft2_dict, application_id, db_session=db_session))

    # V2 readiness
    tv_findings.extend(check_v2_readiness(draft2_dict))

    package.technical_validation = {
        "findings": [f.to_dict() for f in tv_findings],
        "finding_count": len(tv_findings),
        "hard_fails": sum(1 for f in tv_findings if f.severity == HARD_FAIL),
        "warnings": sum(1 for f in tv_findings if f.severity == WARNING),
        "notes": sum(1 for f in tv_findings if f.severity == NOTE),
    }

    # ==== SCORES ====
    all_findings = ir_findings + tv_findings
    package.structural_quality_score = calculate_structural_quality_score(
        all_findings, draft1.get("total_bullets", 9)
    )
    package.coverage_score = coverage_score
    package.hard_fail_count = sum(
        1 for f in all_findings if f.severity == HARD_FAIL
    )
    package.warning_count = sum(
        1 for f in all_findings if f.severity == WARNING
    )

    # ==== V2 READINESS ====
    package.v2_ready = (
        package.hard_fail_count == 0 and
        draft2_dict.get("ready_for_model_rewrite", False)
    )

    # ==== SUMMARY ====
    package.overall_assessment = build_overall_assessment(
        ir_findings, tv_findings,
        coverage_score, package.structural_quality_score, draft1
    )
    package.highest_value_edits = build_highest_value_edits(
        ir_findings, tv_findings, draft2_dict
    )

    # Risk flags from hard fails and warnings
    package.risk_flags = [
        f"{f.severity.upper()}: {f.finding[:80]}"
        for f in all_findings
        if f.severity in (HARD_FAIL, WARNING)
    ][:8]

    # Do not change — bullets with strong metrics and no violations
    package.do_not_change = []
    for section in draft1.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            has_metric = any(
                m for m in bullet.get("source_fact_ids", [])
            )
            is_over_budget = bullet.get("over_budget", False)
            if has_metric and not is_over_budget:
                package.do_not_change.append(
                    f"Keep: {bullet.get('label', '')[:50]} "
                    f"(source: {bullet.get('source_block_id', '')})"
                )

    # ==== MODEL CRITIQUE (V2 — additive, does not affect deterministic results) ====
    critique, m_status, m_error_type = _run_model_critique(
        draft2_dict, parsed_jd, application_id, user_id=user_id
    )
    package.model_critique = critique
    package.model_review_status = m_status
    package.model_review_error_type = m_error_type

    return package