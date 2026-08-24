# pipeline/audit_resume.py
# Final audit gate for the job application pipeline.
#
# V1: Deterministic Python checks on the Draft 3 package.
#     Gate before V2 model rewrite. Read-only — does not modify draft content.
#     Scans only candidate-facing resume fields (bullets, skills, education).
#     Does NOT scan metadata, instructions, v2_rewrite_brief, or any
#     structured pipeline fields (blocked_requirements, known_gaps_do_not_claim, etc.)
#
# V2: GPT-4o-mini claim traceability and overstatement audit.
#     Uses prompt in prompts/audit_resume.md (not yet built).
#
# Input:  Draft 3 dict (packet.resume_draft_3)
# Output: AuditReport with pass/warning/fail per check

from dataclasses import dataclass, field
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import load_all_configs, get_forbidden_tools, get_claimable_fundamentals


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class AuditResult:
    check_id: str
    status: str       # "pass", "warning", "fail"
    location: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "check_id": self.check_id,
            "status": self.status,
            "location": self.location,
            "detail": self.detail,
        }


@dataclass
class AuditReport:
    audit_method: str = "deterministic_v1"
    audit_version: int = 1
    checks_run: int = 0
    pass_count: int = 0
    warning_count: int = 0
    fail_count: int = 0
    results: list = field(default_factory=list)
    audit_passed: bool = False
    blocking_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "audit_method": self.audit_method,
            "audit_version": self.audit_version,
            "checks_run": self.checks_run,
            "pass_count": self.pass_count,
            "warning_count": self.warning_count,
            "fail_count": self.fail_count,
            "results": [r.to_dict() for r in self.results],
            "audit_passed": self.audit_passed,
            "blocking_reason": self.blocking_reason,
        }


# ==============================================================================
# CANDIDATE-FACING FIELD EXTRACTOR
# ==============================================================================

def get_candidate_facing_fields(draft3: dict) -> list[tuple[str, str]]:
    """
    Extract only candidate-facing text from the Draft 3 package.
    Returns (location, text) tuples.

    Reads from draft3["draft2_content"]["draft1_content"] — the assembled
    bullet content that would appear on the rendered resume.

    Explicitly excluded: v2_rewrite_brief, blocking_issues, issue_dispositions,
    known_gaps_do_not_claim, blocked_requirements, safe_adjacent_framing,
    clarification_context, and all other instruction/metadata fields.
    """
    fields = []
    draft1 = draft3.get("draft2_content", {}).get("draft1_content", {})

    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown section")
        for bullet in section.get("bullets", []):
            label = bullet.get("label", "")
            text = bullet.get("text", "")
            full = bullet.get("full_bullet", "")
            if label:
                fields.append((f"{role} — label", label))
            if text:
                fields.append((f"{role} — text", text))
            if full:
                fields.append((f"{role} — full_bullet", full))

    for skill in draft1.get("skills", []):
        if skill:
            fields.append(("skills section", skill))

    edu = draft1.get("education", "")
    if edu:
        fields.append(("education", edu))

    return fields


def get_draft1_from_draft3(draft3: dict) -> dict:
    """Navigate to draft1_content through the Draft 3 package."""
    return draft3.get("draft2_content", {}).get("draft1_content", {})


# ==============================================================================
# CHECKS — candidate-facing text scans
# ==============================================================================

EM_DASH_CHARS = ["—", "–"]  # em dash (—), en dash (–)


def check_em_dash(candidate_fields: list[tuple[str, str]]) -> list[AuditResult]:
    results = []
    for location, text in candidate_fields:
        for char in EM_DASH_CHARS:
            if char in text:
                name = "em dash (—)" if char == "—" else "en dash (–)"
                results.append(AuditResult(
                    check_id="em_dash",
                    status="fail",
                    location=location,
                    detail=f"{name} found in candidate-facing field. Remove before render.",
                ))
    return results


def _phrase_str(p) -> str:
    """
    Some entries in forbidden_claims.yaml's approved_skill_phrases lists
    are written like "- Business Intelligence Fundamentals: Tableau" —
    valid as a phrase, but YAML parses the colon as key:value, so this
    item comes through as {"Business Intelligence Fundamentals":
    "Tableau"} instead of a string. Reconstructs the intended phrase
    rather than crashing or silently skipping it.
    """
    if isinstance(p, dict):
        k, v = next(iter(p.items()))
        return f"{k}: {v}"
    return str(p)


def check_forbidden_tools(
    candidate_fields: list[tuple[str, str]],
    forbidden_tools: list,
    claimable_fundamentals: list = None,
) -> list[AuditResult]:
    """
    Real bug fixed here (2026-06-26): this used to flag any bare mention
    of a forbidden tool name with a naive substring match, with no
    awareness that forbidden_claims.yaml's own claimable_fundamentals
    section explicitly pre-approves fundamentals-level phrasing for some
    of these tools ("Tableau Fundamentals," "SQL Fundamentals") — the
    forbidden_tools entry's own `reason` field for Tableau/Power BI
    literally says "Use claimable_fundamentals phrasing only," but the
    code never actually checked for that phrasing. Confirmed live: a
    skill phrase of exactly "Tableau Fundamentals" was getting hard-
    blocked identically to a bare, unqualified "Tableau" claim.

    Now: if the field contains one of that tool's approved_skill_phrases
    and none of its blocked_phrases, it's allowed through. If it
    contains one of the blocked_phrases (even alongside an approved
    phrase elsewhere in the same field), it still fails — a blocked
    phrase is an overstated claim regardless of what else is nearby.
    Tools with no claimable_fundamentals entry at all keep the original
    hard-block behavior unchanged.
    """
    results = []
    fundamentals_by_tool = {
        entry["tool"].lower(): entry for entry in (claimable_fundamentals or [])
    }

    for location, text in candidate_fields:
        text_lower = text.lower()
        for tool in forbidden_tools:
            tool_lower = tool.lower()
            if tool_lower not in text_lower:
                continue

            fundamentals = fundamentals_by_tool.get(tool_lower)
            if fundamentals:
                approved = [_phrase_str(p).lower() for p in fundamentals.get("approved_skill_phrases", [])]
                blocked = [_phrase_str(p).lower() for p in fundamentals.get("blocked_phrases", [])]
                has_approved = any(p in text_lower for p in approved)
                has_blocked = any(p in text_lower for p in blocked)

                if has_blocked:
                    results.append(AuditResult(
                        check_id="forbidden_tool",
                        status="fail",
                        location=location,
                        detail=f"Blocked-scale claim for '{tool}' in candidate-facing field: "
                               f"overstates beyond the approved fundamentals-level phrasing.",
                    ))
                    continue
                if has_approved:
                    continue  # approved fundamentals phrasing — not a violation

            results.append(AuditResult(
                check_id="forbidden_tool",
                status="fail",
                location=location,
                detail=f"Forbidden tool '{tool}' in candidate-facing field. Must be removed.",
            ))
    return results


def check_forbidden_phrases(
    candidate_fields: list[tuple[str, str]],
    hard_banned: list,
) -> list[AuditResult]:
    results = []
    for location, text in candidate_fields:
        text_lower = text.lower()
        for phrase in hard_banned:
            if phrase.lower() in text_lower:
                results.append(AuditResult(
                    check_id="forbidden_phrase",
                    status="fail",
                    location=location,
                    detail=f"Hard-banned phrase '{phrase}' in candidate-facing field.",
                ))
    return results


# Strings that must never appear inside candidate-facing bullet/skill/education text.
# Their presence in the structured package dict keys is expected and not a leak.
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


def check_internal_leakage(candidate_fields: list[tuple[str, str]]) -> list[AuditResult]:
    results = []
    for location, text in candidate_fields:
        text_lower = text.lower()
        for phrase in INTERNAL_LEAK_PHRASES:
            if phrase.lower() in text_lower:
                results.append(AuditResult(
                    check_id="internal_leakage",
                    status="fail",
                    location=location,
                    detail=f"Pipeline metadata '{phrase}' leaked into candidate-facing field.",
                ))
    return results


# ==============================================================================
# CHECKS — structure and integrity
# ==============================================================================

def check_bullet_count(draft1: dict) -> AuditResult:
    total = draft1.get("total_bullets", 0)
    target = draft1.get("target_bullets", 9)
    if total == target:
        return AuditResult(
            check_id="bullet_count",
            status="pass",
            location="experience_sections",
            detail=f"Bullet count is {total} (target {target}).",
        )
    return AuditResult(
        check_id="bullet_count",
        status="fail",
        location="experience_sections",
        detail=f"Bullet count is {total}, target is {target}.",
    )


def check_bullet_labels(draft1: dict) -> list[AuditResult]:
    results = []
    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown")
        for bullet in section.get("bullets", []):
            label = bullet.get("label", "")
            if not label or label.strip() == "":
                results.append(AuditResult(
                    check_id="bullet_labels",
                    status="fail",
                    location=role,
                    detail="Bullet missing label before colon.",
                ))
            elif len(label.split()) > 6:
                results.append(AuditResult(
                    check_id="bullet_labels",
                    status="warning",
                    location=role,
                    detail=f"Label '{label[:40]}' exceeds 6 words ({len(label.split())} words).",
                ))
    return results


def check_source_traceability(draft1: dict) -> list[AuditResult]:
    results = []
    for section in draft1.get("experience_sections", []):
        role = section.get("role_title", "unknown")
        for bullet in section.get("bullets", []):
            sid = bullet.get("source_block_id", "")
            label = bullet.get("label", "unknown")
            if not sid:
                results.append(AuditResult(
                    check_id="source_traceability",
                    status="fail",
                    location=f"{role} — {label}",
                    detail="Bullet has no source_block_id.",
                ))
            elif sid.startswith("[MISSING"):
                results.append(AuditResult(
                    check_id="source_traceability",
                    status="fail",
                    location=f"{role} — {label}",
                    detail=f"Source block not found in inventory: {sid}",
                ))
    return results


def check_skills_claims(draft1: dict, forbidden_tools: list) -> list[AuditResult]:
    """Warning if any skill appears in the forbidden tools list."""
    results = []
    forbidden_lower = {t.lower() for t in forbidden_tools}
    for skill in draft1.get("skills", []):
        if skill.lower() in forbidden_lower:
            results.append(AuditResult(
                check_id="skills_claims",
                status="warning",
                location="skills section",
                detail=f"Skill '{skill}' appears in forbidden tools list. Verify before render.",
            ))
    return results


def check_wrong_company_carryover(
    candidate_fields: list[tuple[str, str]],
) -> list[AuditResult]:
    """
    Heuristic check for obvious test/placeholder company carryover.
    Warning only — legitimate bullets can reference prior employers by name.
    """
    results = []
    carryover_markers = ["example-company", "examplecorp", "[company]", "[job_title]"]
    all_text = " ".join(text.lower() for _, text in candidate_fields)
    for marker in carryover_markers:
        if marker in all_text:
            results.append(AuditResult(
                check_id="wrong_company_carryover",
                status="warning",
                location="experience_sections",
                detail=f"Placeholder '{marker}' found in candidate-facing text. Remove before render.",
            ))
    return results


def check_no_open_blocking(draft3: dict) -> AuditResult:
    blocking = draft3.get("blocking_issues", [])
    if not blocking:
        return AuditResult(
            check_id="no_open_blocking",
            status="pass",
            location="draft3_package",
            detail="No open blocking issues.",
        )
    first = blocking[0].get("finding", "") if blocking else ""
    return AuditResult(
        check_id="no_open_blocking",
        status="fail",
        location="draft3_package",
        detail=f"{len(blocking)} open blocking issue(s). First: {first[:80]}",
    )


def check_v2_brief_present(draft3: dict) -> AuditResult:
    brief = draft3.get("v2_rewrite_brief", {})
    if brief and isinstance(brief, dict) and len(brief) > 0:
        return AuditResult(
            check_id="v2_brief_present",
            status="pass",
            location="draft3_package",
            detail="V2 rewrite brief is present.",
        )
    return AuditResult(
        check_id="v2_brief_present",
        status="fail",
        location="draft3_package",
        detail="V2 rewrite brief is missing or empty. Reconciler may not have run correctly.",
    )


# ==============================================================================
# MAIN AUDIT FUNCTION
# ==============================================================================

# Checks that always produce exactly one result (pass or fail/warn).
# Used to backfill pass results for checks that produced no findings.
SCAN_CHECKS = [
    "em_dash",
    "forbidden_tool",
    "forbidden_phrase",
    "internal_leakage",
    "bullet_labels",
    "source_traceability",
    "skills_claims",
    "wrong_company_carryover",
]


def run_audit_resume(
    draft3_dict: dict,
    application_id: str,
    company_name: str,
    job_title: str,
) -> AuditReport:
    """
    Run V1 deterministic audit checks on the Draft 3 package.

    Scans only candidate-facing resume fields (bullets, labels, skills, education).
    Does not scan metadata, instructions, or structured pipeline fields.
    Does not modify draft content.

    Args:
        draft3_dict:    Output dict from reconciler (packet.resume_draft_3)
        application_id: For logging context
        company_name:   Passed through for carryover context
        job_title:      Passed through for carryover context

    Returns:
        AuditReport dataclass.
    """
    configs = load_all_configs()
    forbidden_tools = get_forbidden_tools()
    claimable_fundamentals = get_claimable_fundamentals()
    forbidden_phrases_config = configs["forbidden_claims"].get("forbidden_phrases", {})
    hard_banned = (
        forbidden_phrases_config.get("generic_filler", []) +
        forbidden_phrases_config.get("defensive_and_apologetic", [])
    )

    draft1 = get_draft1_from_draft3(draft3_dict)
    candidate_fields = get_candidate_facing_fields(draft3_dict)

    all_results: list[AuditResult] = []

    # --- Candidate-facing text scans ---
    all_results.extend(check_em_dash(candidate_fields))
    all_results.extend(check_forbidden_tools(candidate_fields, forbidden_tools, claimable_fundamentals))
    all_results.extend(check_forbidden_phrases(candidate_fields, hard_banned))
    all_results.extend(check_internal_leakage(candidate_fields))

    # --- Structure checks ---
    all_results.append(check_bullet_count(draft1))
    all_results.extend(check_bullet_labels(draft1))
    all_results.extend(check_source_traceability(draft1))

    # --- Warnings ---
    all_results.extend(check_skills_claims(draft1, forbidden_tools))
    all_results.extend(check_wrong_company_carryover(candidate_fields))

    # --- Package integrity ---
    all_results.append(check_no_open_blocking(draft3_dict))
    all_results.append(check_v2_brief_present(draft3_dict))

    # Backfill pass results for scan checks that found nothing
    check_ids_with_results = {r.check_id for r in all_results}
    for check_id in SCAN_CHECKS:
        if check_id not in check_ids_with_results:
            all_results.append(AuditResult(
                check_id=check_id,
                status="pass",
                location="all candidate-facing fields",
                detail="No issues found.",
            ))

    # Build report
    report = AuditReport()
    report.results = all_results
    report.checks_run = len(all_results)
    report.pass_count = sum(1 for r in all_results if r.status == "pass")
    report.warning_count = sum(1 for r in all_results if r.status == "warning")
    report.fail_count = sum(1 for r in all_results if r.status == "fail")
    report.audit_passed = report.fail_count == 0

    if not report.audit_passed:
        first_fail = next((r for r in all_results if r.status == "fail"), None)
        report.blocking_reason = (
            f"{report.fail_count} audit fail(s). "
            f"First: [{first_fail.check_id}] {first_fail.detail[:80]}"
        ) if first_fail else "Audit failed."

    return report
