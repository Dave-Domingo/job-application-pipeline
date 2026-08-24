# pipeline/reconciler.py
# Draft 3 reconciler for the job application pipeline.
#
# V1: Deterministic reconciliation of Draft 2 and independent review findings.
#     Assigns dispositions to all issues, builds V2 rewrite brief,
#     writes blocking report if open_blocking issues exist.
#     Does NOT generate new prose.
#
# V2: Claude Sonnet reads the Draft 3 package and produces polished
#     final language within the format contract.
#
# Input:  Draft 2 dict, independent review dict, parsed JD, gap report
# Output: Draft3Package with dispositions, V2 brief, readiness flags

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import load_all_configs


# ==============================================================================
# DISPOSITION TYPES
# ==============================================================================

DISPOSITIONS = {
    "open_blocking":                  "Unresolved. Blocks pipeline.",
    "resolved_via_clarification":     "Answer confirmed experience exists.",
    "resolved_via_adjacent_framing":  "Adjacent framing applied. JD said 'or similar'.",
    "resolved_as_known_gap":          "No coverage. Safe omission confirmed. Do not claim.",
    "carried_forward_to_v2":          "Requires model judgment. Flagged for Claude Sonnet.",
    "accepted_reviewer_suggestion":   "Reviewer finding accepted.",
    "declined_reviewer_suggestion":   "Reviewer finding declined with reason.",
    "non_blocking_known_gap":         "Gap acknowledged. Does not block pipeline.",
}

# Hard-banned severity levels that always block
BLOCKING_SEVERITIES = {"hard_fail"}

# Warning categories that can be resolved by clarification cross-reference
CLARIFICATION_RESOLVABLE_CATEGORIES = {
    "coverage", "forbidden_tool", "forbidden_phrase"
}

# Warning categories that are always carried forward to V2
CARRY_FORWARD_CATEGORIES = {
    "compression", "soft_style_flag", "jd_mirroring",
    "profile", "allocation"
}


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class IssueDisposition:
    issue_id: str
    severity: str
    category: str
    finding: str
    location: str
    disposition: str
    disposition_reason: str
    v2_instruction: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "issue_id": self.issue_id,
            "severity": self.severity,
            "category": self.category,
            "finding": self.finding,
            "location": self.location,
            "disposition": self.disposition,
            "disposition_reason": self.disposition_reason,
            "v2_instruction": self.v2_instruction,
        }


@dataclass
class Draft3Package:
    draft_version: int = 3
    draft3_method: str = "deterministic_v1"

    # Content passthrough from Draft 2
    profile_status: str = "requires_model_generation"
    profile_inputs: dict = field(default_factory=dict)
    draft2_content: dict = field(default_factory=dict)

    # Review summary
    independent_review_summary: dict = field(default_factory=dict)

    # Dispositions
    issue_dispositions: list = field(default_factory=list)
    resolved_hard_fails: list = field(default_factory=list)
    unresolved_hard_fails: list = field(default_factory=list)
    known_non_blocking_gaps: list = field(default_factory=list)
    accepted_reviewer_suggestions: list = field(default_factory=list)
    declined_reviewer_suggestions: list = field(default_factory=list)

    # V2 rewrite brief
    v2_rewrite_brief: dict = field(default_factory=dict)

    # Readiness flags
    ready_for_v2_rewrite: bool = False
    ready_for_structural_audit: bool = False
    ready_for_final_audit: bool = False
    blocking_issues: list = field(default_factory=list)

    # Blocking report path if generated
    blocking_report_path: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "draft_version": self.draft_version,
            "draft3_method": self.draft3_method,
            "profile_status": self.profile_status,
            "profile_inputs": self.profile_inputs,
            "draft2_content": self.draft2_content,
            "independent_review_summary": self.independent_review_summary,
            "issue_dispositions": [d.to_dict() for d in self.issue_dispositions],
            "resolved_hard_fails": self.resolved_hard_fails,
            "unresolved_hard_fails": self.unresolved_hard_fails,
            "known_non_blocking_gaps": self.known_non_blocking_gaps,
            "accepted_reviewer_suggestions": self.accepted_reviewer_suggestions,
            "declined_reviewer_suggestions": self.declined_reviewer_suggestions,
            "v2_rewrite_brief": self.v2_rewrite_brief,
            "ready_for_v2_rewrite": self.ready_for_v2_rewrite,
            "ready_for_structural_audit": self.ready_for_structural_audit,
            "ready_for_final_audit": self.ready_for_final_audit,
            "blocking_issues": self.blocking_issues,
            "blocking_report_path": self.blocking_report_path,
        }


# ==============================================================================
# CLARIFICATION CROSS-REFERENCE
# ==============================================================================

def build_clarification_index(draft2: dict) -> dict:
    """
    Build an index of clarification answers keyed by question_group_id
    and requirement text for fast lookup.
    """
    index = {}
    for ans in draft2.get("clarification_answers_used", []):
        qgid = ans.get("question_group_id")
        req = ans.get("requirement", "").lower()
        if qgid:
            index[qgid] = ans
        if req:
            index[req] = ans
    return index


def build_blocked_requirements_set(draft2: dict) -> set:
    """Return set of blocked requirement texts."""
    return {
        r.get("requirement", "").lower()
        for r in draft2.get("blocked_requirements", [])
    }


def build_known_gaps_set(draft2: dict) -> set:
    """Return set of unaddressed gap requirement texts."""
    return {
        r.get("requirement", "").lower()
        for r in draft2.get("unaddressed_gaps", [])
    }


def resolve_salesforce_style_gap(
    finding_text: str,
    clarification_index: dict,
) -> tuple[str, str]:
    """
    Determine disposition for a Salesforce-style gap.
    Returns (disposition, reason).

    Rules:
    - "or similar CRM" in JD + clarification answered → resolved_via_adjacent_framing
    - "required" in JD + no direct experience confirmed → resolved_as_known_gap
    - No clarification answer → open_blocking if hard_fail, carried_forward if warning
    """
    finding_lower = finding_text.lower()

    # Check if Salesforce group was answered
    sf_answer = clarification_index.get("group_salesforce_direct_experience")
    crm_answer = clarification_index.get("group_crm_stack_experience")
    answer = sf_answer or crm_answer

    if answer:
        if "or similar" in finding_lower or "similar crm" in finding_lower:
            return (
                "resolved_via_adjacent_framing",
                "JD said 'or similar CRM'. Clarification confirmed adjacent CRM/workflow "
                "stack framing. Resume must not claim Salesforce directly.",
            )
        else:
            return (
                "resolved_as_known_gap",
                "No direct Salesforce confirmed. Requirement acknowledged as known gap. "
                "Resume must not claim Salesforce.",
            )

    return (
        "carried_forward_to_v2",
        "No clarification answer found for Salesforce gap. "
        "Flag for model review.",
    )


# ==============================================================================
# DISPOSITION ASSIGNER
# ==============================================================================

def assign_disposition(
    finding: dict,
    clarification_index: dict,
    blocked_set: set,
    known_gaps_set: set,
    draft2: dict,
) -> IssueDisposition:
    """
    Assign a disposition to a single review finding.
    Uses clarification answers, blocked requirements, and known gaps
    to determine safe handling.
    """
    severity = finding.get("severity", "warning")
    category = finding.get("category", "unknown")
    finding_text = finding.get("finding", "")
    location = finding.get("location", "unknown")
    suggestion = finding.get("suggestion", "")

    issue_id = f"issue_{uuid.uuid4().hex[:6]}"

    # --- Hard fails ---
    if severity == "hard_fail":

        # Forbidden tool in output
        if category == "forbidden_tool":
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="open_blocking",
                disposition_reason=(
                    "Forbidden tool detected in final-facing output. "
                    "Must be removed before proceeding."
                ),
                v2_instruction="Remove forbidden tool reference before render.",
            )

        # Traceability failure
        if category == "traceability":
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="open_blocking",
                disposition_reason=(
                    "Bullet has no traceable source block. "
                    "Cannot verify claim is from approved inventory."
                ),
                v2_instruction="Verify source block exists in master_inventory.yaml.",
            )

        # Unanswered clarification
        if category == "clarification":
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="open_blocking",
                disposition_reason=(
                    "Required clarification questions are unanswered. "
                    "Answer all clarifications before reconciling."
                ),
                v2_instruction=(
                    "Run export_clarification_queue.py, answer questions, "
                    "import answers, then rerun from generate_draft_2."
                ),
            )

        # V2 readiness failure from Draft 2
        if category == "v2_readiness":
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="open_blocking",
                disposition_reason=(
                    "Draft 2 package is not marked ready for model rewrite. "
                    "Resolve Draft 2 issues first."
                ),
                v2_instruction="Rerun generate_draft_2 after resolving blocking issues.",
            )

        # Format hard fails — bullet count, label missing
        if category in ("format", "leakage"):
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="open_blocking",
                disposition_reason=f"Format or leakage issue: {finding_text[:60]}",
                v2_instruction=suggestion,
            )

        # Default hard fail
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="open_blocking",
            disposition_reason=f"Unresolved hard fail: {finding_text[:60]}",
            v2_instruction=suggestion,
        )

    # --- Warnings ---

    # Coverage warnings — cross-reference clarification answers
    if category == "coverage":
        finding_lower = finding_text.lower()

        # Salesforce-style gap
        if "salesforce" in finding_lower:
            disposition, reason = resolve_salesforce_style_gap(
                finding_text, clarification_index
            )
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition=disposition,
                disposition_reason=reason,
                v2_instruction=(
                    "Do not claim Salesforce. Use CRM/workflow framing only "
                    "if clarification confirmed adjacent experience."
                ),
            )

        # Known blocked requirement
        req_text = finding_text.lower()
        if any(blocked in req_text for blocked in blocked_set):
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="resolved_as_known_gap",
                disposition_reason=(
                    "Requirement is a confirmed blocked or high-risk claim. "
                    "Omitted from resume intentionally."
                ),
                v2_instruction="Do not address. Do not claim.",
            )

        # Known unaddressed gap
        if any(gap in req_text for gap in known_gaps_set):
            return IssueDisposition(
                issue_id=issue_id,
                severity=severity,
                category=category,
                finding=finding_text,
                location=location,
                disposition="non_blocking_known_gap",
                disposition_reason=(
                    "True gap confirmed. Requirement intentionally omitted. "
                    "Do not invent coverage."
                ),
                v2_instruction="Omit. Do not claim adjacent experience unless in approved facts.",
            )

        # Check clarification index
        for key, ans in clarification_index.items():
            if key in finding_lower:
                return IssueDisposition(
                    issue_id=issue_id,
                    severity=severity,
                    category=category,
                    finding=finding_text,
                    location=location,
                    disposition="resolved_via_clarification",
                    disposition_reason=(
                        f"Clarification answer found: '{ans.get('answer', '')[:60]}'"
                    ),
                    v2_instruction=(
                        f"Apply clarification answer using allowed framing: "
                        f"{ans.get('allowed_framing', 'approved facts only')}."
                    ),
                )

        # Unresolved coverage warning
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="carried_forward_to_v2",
            disposition_reason="Coverage gap not resolvable deterministically.",
            v2_instruction=suggestion,
        )

    # Soft style flags — always carried forward
    if category == "soft_style_flag":
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="carried_forward_to_v2",
            disposition_reason="Soft style flag requires model rewrite judgment.",
            v2_instruction=(
                f"Rewrite to replace flagged phrase with specific evidence, "
                f"mechanisms, or proof points. {suggestion}"
            ),
        )

    # Compression — always carried forward
    if category == "compression":
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="carried_forward_to_v2",
            disposition_reason="Bullet compression requires model judgment.",
            v2_instruction=(
                "Compress bullet to hit word/char target. "
                "Preserve all key metrics and proof points."
            ),
        )

    # Profile note
    if category == "profile":
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="carried_forward_to_v2",
            disposition_reason="Profile generation requires model call.",
            v2_instruction="Generate profile from profile_inputs in V2 call.",
        )

    # JD mirroring — carried forward
    if category == "jd_mirroring":
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="carried_forward_to_v2",
            disposition_reason="JD mirroring check requires model language judgment.",
            v2_instruction="Vary language. Use synonyms or specific proof points.",
        )

    # Allocation warnings — accepted reviewer suggestion
    if category == "allocation":
        return IssueDisposition(
            issue_id=issue_id,
            severity=severity,
            category=category,
            finding=finding_text,
            location=location,
            disposition="accepted_reviewer_suggestion",
            disposition_reason="Section allocation noted for V2 review.",
            v2_instruction=suggestion,
        )

    # Default warning
    return IssueDisposition(
        issue_id=issue_id,
        severity=severity,
        category=category,
        finding=finding_text,
        location=location,
        disposition="carried_forward_to_v2",
        disposition_reason="Warning requires model judgment.",
        v2_instruction=suggestion,
    )


# ==============================================================================
# BLOCKING REPORT WRITER
# ==============================================================================

def write_blocking_report(
    application_id: str,
    company_name: str,
    job_title: str,
    blocking_dispositions: list,
    output_base_path: Path,
) -> str:
    """
    Write a clear blocking report to the output folder.
    Returns the path to the report file.
    """
    slug = application_id.replace("app_", "")
    report_dir = output_base_path / slug
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "reconciler_blocked.md"

    lines = [
        f"# Reconciler Blocked Report",
        f"**Application:** {company_name} — {job_title}",
        f"**Application ID:** {application_id}",
        f"",
        f"The reconciler detected blocking issues that prevent Draft 3 from completing.",
        f"Resolve each issue below, then resume the application from the React app.",
        f"",
        f"---",
        f"",
    ]

    for i, d in enumerate(blocking_dispositions, 1):
        lines.append(f"## Blocking Issue {i}")
        lines.append(f"**Issue ID:** {d.issue_id}")
        lines.append(f"**Category:** {d.category}")
        lines.append(f"**Severity:** {d.severity}")
        lines.append(f"**Finding:** {d.finding}")
        lines.append(f"**Location:** {d.location}")
        lines.append(f"**Why it blocks:** {d.disposition_reason}")
        lines.append(f"")
        lines.append(f"**Recommended fix:** {d.v2_instruction or 'See suggestion above.'}")
        lines.append(f"")

        # Specific fix guidance by category
        if d.category == "forbidden_tool":
            lines.append(f"**Steps:**")
            lines.append(f"1. Check master_inventory.yaml bullet bank for the offending bullet")
            lines.append(f"2. Remove or replace the forbidden tool reference")
            lines.append(f"3. Resume from: `generate_draft_1`")
        elif d.category == "traceability":
            lines.append(f"**Steps:**")
            lines.append(f"1. Check master_inventory.yaml for the missing source block")
            lines.append(f"2. Add the block or remove the bullet")
            lines.append(f"3. Resume from: `generate_draft_1`")
        elif d.category == "clarification":
            lines.append(f"**Steps:**")
            lines.append(f"1. Run: `python scripts/export_clarification_queue.py --batch <batch_id>`")
            lines.append(f"2. Answer all questions in the Markdown file")
            lines.append(f"3. Run: `python scripts/import_clarification_answers.py --batch <batch_id>`")
            lines.append(f"4. Resume from: `generate_draft_2`")
        elif d.category in ("format", "leakage"):
            lines.append(f"**Steps:**")
            lines.append(f"1. Check the pipeline node that generates this field")
            lines.append(f"2. Fix the source of the format or leakage issue")
            lines.append(f"3. Resume from: `generate_draft_1`")

        lines.append(f"")
        lines.append(f"---")
        lines.append(f"")

    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return str(report_path)


# ==============================================================================
# V2 REWRITE BRIEF BUILDER
# ==============================================================================

def build_v2_rewrite_brief(
    draft2: dict,
    dispositions: list,
    parsed_jd: dict,
) -> dict:
    """
    Build the V2 rewrite brief — the structured instructions
    Claude Sonnet will receive to produce polished final language.
    """
    draft1 = draft2.get("draft1_content", {})

    compression_targets = []
    for section in draft1.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            if bullet.get("over_budget"):
                compression_targets.append({
                    "label": bullet.get("label", ""),
                    "current_words": bullet.get("word_count", 0),
                    "current_chars": bullet.get("char_count", 0),
                    "target_words": bullet.get("max_words", 28),
                    "target_chars": bullet.get("max_chars", 250),
                    "source_block_id": bullet.get("source_block_id", ""),
                    "instruction": (
                        f"Compress to {bullet.get('max_words', 28)} words. "
                        f"Preserve all metrics and proof points."
                    ),
                })

    wording_strengthening = [
        {
            "requirement": r.get("requirement", ""),
            "instruction": r.get("instruction_for_v2", ""),
        }
        for r in draft2.get("revision_notes", [])
    ]

    clarification_context = [
        {
            "requirement": a.get("requirement", ""),
            "allowed_framing": a.get("allowed_framing", ""),
            "supporting_facts": a.get("supporting_facts", []),
            "instruction": next(
                (d.v2_instruction for d in dispositions
                 if d.category == "coverage" and
                 a.get("requirement", "").lower() in d.finding.lower()),
                a.get("instruction_for_v2", "")
            ) if dispositions else "",
        }
        for a in draft2.get("clarification_answers_used", [])
    ]

    safe_adjacent_framing = [
        {
            "requirement": d.finding,
            "framing": d.disposition_reason,
            "instruction": d.v2_instruction,
        }
        for d in dispositions
        if d.disposition == "resolved_via_adjacent_framing"
    ]

    known_gaps_do_not_claim = [
        {
            "requirement": d.finding,
            "reason": d.disposition_reason,
        }
        for d in dispositions
        if d.disposition in ("resolved_as_known_gap", "non_blocking_known_gap")
    ]

    blocked_requirements = draft2.get("blocked_requirements", [])

    return {
        "profile_instruction": (
            "Generate a 2-sentence profile under 55 words. "
            "First sentence: operator identity and years of experience. "
            "Second sentence: 3-4 specific strengths from JD signals and core themes. "
            "No em dashes. No generic filler. Direct and operator-focused."
        ),
        "profile_inputs": draft2.get("profile_inputs", {}),
        "compression_targets": compression_targets,
        "wording_strengthening": wording_strengthening,
        "clarification_context": clarification_context,
        "safe_adjacent_framing": safe_adjacent_framing,
        "known_gaps_do_not_claim": known_gaps_do_not_claim,
        "blocked_requirements": blocked_requirements,
        "format_contract": draft1.get("format_contract", {}),
        "role_family": parsed_jd.get("role_family"),
        "job_title": parsed_jd.get("seniority_level", ""),
    }


# ==============================================================================
# MAIN RECONCILER FUNCTION
# ==============================================================================

def reconcile_draft_3(
    draft2_dict: dict,
    independent_review_dict: dict,
    parsed_jd: dict,
    gap_report: dict,
    application_id: str,
    company_name: str,
    job_title: str,
    output_base_path: Path = None,
    *,
    user_id: Optional[str] = None,
) -> Draft3Package:
    """
    Reconcile Draft 2 and independent review findings into Draft 3.

    V1: Deterministic. Assigns dispositions, builds V2 rewrite brief,
        writes blocking report if needed. Does not generate prose.
    V2: Claude Sonnet reads Draft 3 package and produces polished
        final language within the format contract.

    This function reads no inventory/config data directly — everything it
    needs arrives already resolved in draft2_dict/independent_review_dict/
    parsed_jd. user_id is accepted for interface consistency with the rest
    of the pipeline (every other stage now takes it) and as the natural
    place for any future per-user reconciliation logic to plug in — not
    because anything here currently reads per-user data.

    Args:
        draft2_dict:           Output dict from draft2_generator
        independent_review_dict: Output dict from independent_reviewer
        parsed_jd:             Parsed JD dict
        gap_report:            Gap report dict
        application_id:        For output path and reporting
        company_name:          For blocking report
        job_title:             For blocking report
        output_base_path:      Base path for blocking report output
        user_id:               Whose pipeline run this belongs to

    Returns:
        Draft3Package dataclass.
    """
    if output_base_path is None:
        output_base_path = Path(__file__).parent.parent / "outputs"

    package = Draft3Package(
        profile_status=draft2_dict.get("profile_status", "requires_model_generation"),
        profile_inputs=draft2_dict.get("profile_inputs", {}),
        draft2_content=draft2_dict,
        independent_review_summary={
            "structural_quality_score": independent_review_dict.get("structural_quality_score"),
            "coverage_score": independent_review_dict.get("coverage_score"),
            "hard_fail_count": independent_review_dict.get("hard_fail_count"),
            "warning_count": independent_review_dict.get("warning_count"),
            "v2_ready": independent_review_dict.get("v2_ready"),
            "highest_value_edits": independent_review_dict.get("highest_value_edits", []),
        },
    )

    # Build lookup indexes
    clarification_index = build_clarification_index(draft2_dict)
    blocked_set = build_blocked_requirements_set(draft2_dict)
    known_gaps_set = build_known_gaps_set(draft2_dict)

    # Collect all findings from both review sections
    all_findings = []
    ir = independent_review_dict.get("independent_review", {})
    tv = independent_review_dict.get("technical_validation", {})
    all_findings.extend(ir.get("findings", []))
    all_findings.extend(tv.get("findings", []))

    # Assign dispositions
    dispositions = []
    for finding in all_findings:
        disposition = assign_disposition(
            finding=finding,
            clarification_index=clarification_index,
            blocked_set=blocked_set,
            known_gaps_set=known_gaps_set,
            draft2=draft2_dict,
        )
        dispositions.append(disposition)

    package.issue_dispositions = dispositions

    # Categorize dispositions
    blocking = [d for d in dispositions if d.disposition == "open_blocking"]
    resolved_hard = [
        d for d in dispositions
        if d.disposition in (
            "resolved_via_clarification",
            "resolved_via_adjacent_framing",
            "resolved_as_known_gap",
        ) and d.severity == "hard_fail"
    ]
    non_blocking_gaps = [
        d for d in dispositions
        if d.disposition in ("non_blocking_known_gap", "resolved_as_known_gap")
    ]
    accepted = [
        d for d in dispositions
        if d.disposition == "accepted_reviewer_suggestion"
    ]
    declined = [
        d for d in dispositions
        if d.disposition == "declined_reviewer_suggestion"
    ]

    package.unresolved_hard_fails = [d.to_dict() for d in blocking]
    package.resolved_hard_fails = [d.to_dict() for d in resolved_hard]
    package.known_non_blocking_gaps = [d.to_dict() for d in non_blocking_gaps]
    package.accepted_reviewer_suggestions = [d.to_dict() for d in accepted]
    package.declined_reviewer_suggestions = [d.to_dict() for d in declined]

    # Build blocking issues list
    package.blocking_issues = [
        {
            "issue_id": d.issue_id,
            "category": d.category,
            "finding": d.finding[:80],
            "fix": d.v2_instruction or d.disposition_reason,
        }
        for d in blocking
    ]

    # Write blocking report if needed
    if blocking:
        report_path = write_blocking_report(
            application_id=application_id,
            company_name=company_name,
            job_title=job_title,
            blocking_dispositions=blocking,
            output_base_path=output_base_path,
        )
        package.blocking_report_path = report_path

    # Build V2 rewrite brief
    package.v2_rewrite_brief = build_v2_rewrite_brief(
        draft2=draft2_dict,
        dispositions=dispositions,
        parsed_jd=parsed_jd,
    )

    # Set readiness flags
    has_blocking = len(blocking) > 0
    has_placeholder_profile = package.profile_status == "requires_model_generation"
    has_over_budget = any(
        bullet.get("over_budget")
        for section in draft2_dict.get("draft1_content", {}).get(
            "experience_sections", []
        )
        for bullet in section.get("bullets", [])
    )

    package.ready_for_v2_rewrite = not has_blocking
    package.ready_for_structural_audit = not has_blocking
    package.ready_for_final_audit = (
        not has_blocking and
        not has_placeholder_profile and
        not has_over_budget
    )

    return package