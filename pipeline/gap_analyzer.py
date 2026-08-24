# pipeline/gap_analyzer.py
# Gap analysis node for the job application pipeline.
#
# Compares Resume Draft 1 bullets against parsed JD requirements and
# produces a structured gap report identifying what is covered, what is
# weak, and what needs Joe's input before Draft 2 can be generated.
#
# V1: Deterministic keyword matching against Draft 1 bullet text.
# V2: Will call Gemini Flash to read Draft 1 and JD together and produce
#     a more nuanced gap assessment.
#
# Input:  ParsedJD dict, ResumeDraft dict, fit scores dict
# Output: GapReport dataclass

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import (
    load_all_configs,
    get_screen_risk_terms,
    get_confirmable_adjacent_terms,
    get_question_group_map,
    get_question_defaults,
    get_question_templates,
    get_question_default_template,
    get_requirement_theme_map,
)


# ==============================================================================
# GAP TYPES
# ==============================================================================

GAP_TYPES = {
    "wording_gap": (
        "Experience exists but language under-indexes it. "
        "Revise wording in Draft 2."
    ),
    "evidence_gap": (
        "Related fact exists but needs a stronger proof point. "
        "Use weaker framing or ask Joe."
    ),
    "true_gap": (
        "No inventory coverage found. "
        "Do not claim — label as adjacent or omit."
    ),
    "blocked_or_high_risk": (
        "Forbidden tool or unsafe claim. "
        "Never fill — surface for Joe's awareness."
    ),
    "user_confirmation_needed": (
        "Joe may have experience not yet in inventory. "
        "Pause and ask."
    ),
}

# Requirements that should never trigger user_confirmation_needed because
# they are credential gaps, not experience gaps — genuinely generic
# professional-credential vocabulary, not personal to any one user (same
# reasoning as fit_scorer.py's CREDENTIAL_GAPS), so this stays shared.
CREDENTIAL_GAPS = [
    "mba", "phd", "cpa", "pmp", "cfa", "mba or equivalent",
    "master", "doctorate", "certification required",
]

# Generic, shared JD vocabulary for education/degree-type requirements —
# not per-user, same reasoning as CREDENTIAL_GAPS. Deliberately doesn't
# include "master"/"doctorate" (already in CREDENTIAL_GAPS above, a
# separate, not-fixed-here bug: those hard-block as true_gap regardless
# of whether the user actually holds one).
EDUCATION_KEYWORDS = [
    "bachelor", "bachelor's", "associate degree", "associate's degree",
    "high school diploma",
]


def get_education_evidence(requirement: str, *, user_id: str | None = None) -> Optional[str]:
    """
    Found live (2026-07-31/08-01, the second user's real pre-flight): education is
    its own resume section, not a bullet — get_bullet_evidence()/
    get_all_bullet_text() only ever look at experience_sections, so a
    degree requirement can never be found there even when the resume
    genuinely shows it in the Education section. That structural miss
    made every degree requirement fall through to the fit_coverage
    fallback below, which (separately, not touched here) downgrades even
    a directly_covered result to "weak" — real evidence read as a
    wording problem it isn't. This check closes the actual gap: if the
    requirement is education-type and the user has a real degree on
    file, that's covered, full stop — never reaching the flawed fallback
    for this case at all.

    Deliberately coarse, not a field-of-study match (e.g. "Bachelor's in
    Life Sciences" vs. any bachelor's) — this is a deterministic,
    no-model-call function; judging whether a specific field of study
    satisfies a specific JD's ask is exactly what fit_scorer.py's LLM
    path already does correctly. This only answers "does she have some
    real degree on file," the coarse signal this function needs.
    """
    req_lower = requirement.lower()
    if not any(kw in req_lower for kw in EDUCATION_KEYWORDS):
        return None

    from pipeline.inventory import get_education
    edu = get_education(user_id=user_id)
    degree = (edu.get("degree") or "").strip()
    if not degree:
        return None

    institution = (edu.get("institution") or "").strip()
    return f"Education: {degree}" + (f", {institution}" if institution else "")


# BLOCKED_TERMS / CONFIRMABLE_TERMS moved to per-user forbidden_claims.yaml
# as screen_risk_terms / confirmable_adjacent_terms — personal judgment
# calls about this specific user's own risk/gap profile, not a shared
# taxonomy (a screen risk for one user, e.g. "clinical operations" for
# Joe, is a core qualification for another, e.g. the second user).


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class CoveredRequirement:
    jd_requirement: str
    resume_evidence: str
    strength: str  # strong, moderate, weak

    def to_dict(self) -> dict:
        return {
            "jd_requirement": self.jd_requirement,
            "resume_evidence": self.resume_evidence,
            "strength": self.strength,
        }


@dataclass
class WeakRequirement:
    jd_requirement: str
    current_coverage: str
    gap_type: str
    needs_user_input: bool
    suggested_fix: str
    related_bullets: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "jd_requirement": self.jd_requirement,
            "current_coverage": self.current_coverage,
            "gap_type": self.gap_type,
            "needs_user_input": self.needs_user_input,
            "suggested_fix": self.suggested_fix,
            "related_bullets": self.related_bullets,
        }


@dataclass
class MissingRequirement:
    jd_requirement: str
    gap_type: str
    needs_user_input: bool
    question_for_user: Optional[str]
    suggested_default: Optional[str]
    question_group_id: Optional[str]
    related_bullets: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "jd_requirement": self.jd_requirement,
            "gap_type": self.gap_type,
            "needs_user_input": self.needs_user_input,
            "question_for_user": self.question_for_user,
            "suggested_default": self.suggested_default,
            "question_group_id": self.question_group_id,
            "related_bullets": self.related_bullets,
        }


@dataclass
class GapReport:
    covered_requirements: list = field(default_factory=list)
    weak_requirements: list = field(default_factory=list)
    missing_requirements: list = field(default_factory=list)
    needs_user_input: bool = False
    questions_for_user: list = field(default_factory=list)
    recommended_revision_strategy: list = field(default_factory=list)
    analysis_method: str = "deterministic"

    def to_dict(self) -> dict:
        return {
            "covered_requirements": [r.to_dict() for r in self.covered_requirements],
            "weak_requirements": [r.to_dict() for r in self.weak_requirements],
            "missing_requirements": [r.to_dict() for r in self.missing_requirements],
            "needs_user_input": self.needs_user_input,
            "questions_for_user": self.questions_for_user,
            "recommended_revision_strategy": self.recommended_revision_strategy,
            "analysis_method": self.analysis_method,
        }


# ==============================================================================
# QUESTION GROUP ID GENERATOR
# ==============================================================================

def get_question_group_id(requirement_text: str, *, user_id: str | None = None) -> Optional[str]:
    """Return a normalized question_group_id for a requirement, using this
    user's own term -> group_id map (personal — see forbidden_claims.yaml's
    question_group_map section header)."""
    req_lower = requirement_text.lower()
    for term, group_id in get_question_group_map(user_id=user_id).items():
        if term in req_lower:
            return group_id
    return None


def get_suggested_default(question_group_id: str, *, user_id: str | None = None) -> str:
    """Return this user's suggested default answer for a question group."""
    return get_question_defaults(user_id=user_id).get(
        question_group_id,
        "No suggested default. Please provide context based on your experience."
    )


def build_question_text(requirement: str, gap_type: str, *, user_id: str | None = None) -> str:
    """
    Build a clear gap-resolution question for this user, from their own
    ordered question_templates (personal — same reasoning as
    question_group_map: which terms need a custom question, and what it
    says about this user's actual tool stack, isn't generic).

    First match_terms hit wins, checked in the order this user defined
    them. No match falls to question_default_template.
    """
    req_lower = requirement.lower()

    for entry in get_question_templates(user_id=user_id):
        if any(term in req_lower for term in entry.get("match_terms", [])):
            return entry["template"].strip()

    return get_question_default_template(user_id=user_id).format(requirement=requirement).strip()


# ==============================================================================
# DRAFT BULLET TEXT EXTRACTOR
# ==============================================================================

def get_all_bullet_text(draft_dict: dict) -> str:
    """Extract all bullet text from a Draft 1 JSON as one searchable string."""
    parts = []
    for section in draft_dict.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            parts.append(bullet.get("label", ""))
            parts.append(bullet.get("text", ""))
    return " ".join(parts).lower()


def find_related_bullets(requirement: str, retrieval: dict, theme_map: dict, limit: int = 3) -> list:
    """
    Bullet-priority context for a flagged (weak/missing) gap — the
    thematically closest existing bullets, ranked by their already-
    persisted adjusted_score (ascending, ties to which bullet the trim
    loop would cut first). Informational only, no promise of a specific
    resume-swap outcome.

    Uses the same requirement_theme_map.yaml concept->theme lookup as
    retriever.py::score_bullet_relevance() and cover_letter_writer.py's
    fact scorer — one shared mechanism, not a third parallel heuristic.
    Returns [] when the requirement's text doesn't match any known
    concept, rather than guessing a chapter — for an informational
    display, silently finding nothing is the safe failure mode; a
    confident-but-wrong chapter attribution is not.
    """
    req_lower = requirement.lower()
    matched_themes = set()
    for concept, concept_themes in theme_map.items():
        if concept in req_lower:
            matched_themes.update(concept_themes)
    if not matched_themes:
        return []

    blocks = retrieval.get("selected_resume_blocks", []) or []
    related = [
        b for b in blocks
        if any(t in matched_themes for t in b.get("themes", []))
    ]
    related.sort(key=lambda b: b.get("adjusted_score", 0))
    return [
        {
            "title": b.get("title", ""),
            "chapter_label": b.get("chapter_label", ""),
            "adjusted_score": b.get("adjusted_score", 0),
        }
        for b in related[:limit]
    ]


def get_bullet_evidence(requirement: str, draft_dict: dict) -> Optional[str]:
    """
    Find the best bullet that covers a requirement.
    Returns the bullet label if found, None otherwise.

    Known, not fixed here: req_words keeps trailing punctuation (plain
    .split(), no strip), so a requirement's last word — almost always
    ending in "." — can fail to substring-match real coverage. Found and
    fixed for get_skill_evidence() below (internal design notes (not in this public copy),
    Section 3C); not touched here since it's every bullet-coverage check
    in the app, a larger blast radius than this spec's scope.
    """
    req_words = [w for w in requirement.lower().split() if len(w) > 4]
    for section in draft_dict.get("experience_sections", []):
        for bullet in section.get("bullets", []):
            bullet_text = (
                bullet.get("label", "") + " " + bullet.get("text", "")
            ).lower()
            matches = sum(1 for w in req_words if w in bullet_text)
            if matches >= 2:
                return bullet.get("label", "bullet")
    return None


def get_skill_evidence(requirement: str, *, user_id: str | None = None) -> tuple[Optional[str], Optional[str]]:
    """
    Find the best skill that relates to a requirement — mirrors
    get_bullet_evidence()'s exact mechanism (word-overlap >= 2 on
    requirement words longer than 4 characters) applied to each skill's
    display_phrase + tags, not a separate theme-based approach (see
    internal design notes (not in this public copy), Section 3C).

    Only active, resume_safe skills are considered — a skill sitting in
    the Developing bucket isn't actually shown on the resume, so it
    shouldn't be able to affect gap status any more than a bullet that
    didn't make the cut into the draft.

    Returns (display_phrase, evidence_level) for the best match, or
    (None, None) if nothing relates. The caller decides what each
    evidence_level is allowed to do — this function only finds the match.

    Deliberate, narrow deviation from a pure mirror of get_bullet_evidence():
    strips trailing punctuation before the length filter. Found while
    verifying against real data — get_bullet_evidence()'s plain .split()
    leaves "excel." (with the JD's own trailing period) unable to
    substring-match "excel" in a skill's tags, which would have silently
    defeated this fix for the exact real case it exists to solve. The same
    latent issue exists in get_bullet_evidence() too, but fixing that has a
    much larger blast radius (every bullet-coverage check in the app) and
    is out of scope here — flagged, not fixed, in that function.
    """
    from pipeline.config_loader import load_all_configs
    skills = load_all_configs(user_id=user_id)["skills_pool"].get("skills", [])

    req_words = [w.strip(".,;:!?()") for w in requirement.lower().split()]
    req_words = [w for w in req_words if len(w) > 4]
    for skill in skills:
        if not skill.get("active", True) or not skill.get("resume_safe", True):
            continue
        skill_text = (
            (skill.get("display_phrase") or "") + " " + " ".join(skill.get("tags") or [])
        ).lower()
        matches = sum(1 for w in req_words if w in skill_text)
        if matches >= 2:
            return skill.get("display_phrase", "skill"), skill.get("evidence_level")
    return None, None


# ==============================================================================
# REQUIREMENT CLASSIFIER
# ==============================================================================

def classify_requirement(
    requirement: str,
    draft_dict: dict,
    fit_coverage: list,
    forbidden_tools: list,
    screen_risk_terms: list,
    confirmable_terms: list,
    *,
    user_id: str | None = None,
) -> tuple[str, str, bool, Optional[str]]:
    """
    Classify a single JD requirement against Draft 1.

    Args:
        screen_risk_terms:  This user's screen_risk_terms (forbidden_claims.yaml)
                             — terms indicating a blocked/high-risk gap.
        confirmable_terms:  This user's confirmable_adjacent_terms — terms
                             worth asking about rather than a flat gap.

    Returns:
        (classification, evidence_or_gap_type, needs_user_input, question_text)

    Classifications:
        covered, weak, missing
    """
    req_lower = requirement.lower()
    all_bullet_text = get_all_bullet_text(draft_dict)

    # Check for screen-risk terms.
    # If one appears with "or similar" or "or equivalent", treat as
    # confirmable rather than hard-blocked — this user may have adjacent experience
    for term in screen_risk_terms:
        if term in req_lower:
            is_softened = any(
                phrase in req_lower
                for phrase in ["or similar", "or equivalent", "preferred", "a plus"]
            )
            if is_softened:
                # Treat as confirmable — ask about adjacent experience
                question = build_question_text(requirement, "user_confirmation_needed", user_id=user_id)
                return (
                    "missing",
                    "user_confirmation_needed",
                    True,
                    question,
                )
            else:
                return (
                    "missing",
                    "blocked_or_high_risk",
                    False,
                    None,
                )

    # Check for credential gaps — never ask Joe about these
    for cred in CREDENTIAL_GAPS:
        if cred in req_lower:
            return (
                "missing",
                "true_gap",
                False,
                None,
            )

    # Check if Draft 1 actually covers it
    evidence = get_bullet_evidence(requirement, draft_dict)
    if evidence:
        # Assess strength
        req_words = [w for w in req_lower.split() if len(w) > 4]
        all_text = get_all_bullet_text(draft_dict)
        match_count = sum(1 for w in req_words if w in all_text)
        strength = "strong" if match_count >= 3 else "moderate"
        return ("covered", evidence, False, None)

    # Education lives in its own resume section, not a bullet — check it
    # separately before falling through to the fit_coverage fallback below,
    # which would otherwise downgrade even a real degree to "weak".
    edu_evidence = get_education_evidence(requirement, user_id=user_id)
    if edu_evidence:
        return ("covered", edu_evidence, False, None)

    # Skills, gated by evidence_level (internal design notes (not in this public copy),
    # Section 3C). A `strong` skill — a genuine credential, or a capability
    # claim with a real traceable instance behind it — is eligible for
    # `covered`, same tier as a bullet. `light`/`moderate` skills can only
    # ever reach `weak` (checked further below, alongside facts) — an
    # unproven self-reported claim should never silently satisfy a hard
    # requirement. Computed once here, reused below so the light/moderate
    # branch doesn't re-run the same lookup.
    skill_evidence, skill_level = get_skill_evidence(requirement, user_id=user_id)
    if skill_evidence and skill_level == "strong":
        return ("covered", skill_evidence, False, None)

    # Check fit coverage for context
    fit_status = None
    for cov in fit_coverage:
        if requirement.lower() in cov.get("requirement", "").lower():
            fit_status = cov.get("status")
            break

    if fit_status == "directly_covered":
        return (
            "weak",
            "wording_gap",
            False,
            None,
        )

    if fit_status == "partially_covered":
        return (
            "weak",
            "evidence_gap",
            False,
            None,
        )

    if fit_status == "adjacent_transferable":
        return (
            "weak",
            "wording_gap",
            False,
            None,
        )

    # A light/moderate skill didn't reach `covered` above, but it's still
    # real signal — same ceiling facts already get via fit_coverage.
    if skill_evidence and skill_level in ("light", "moderate"):
        return (
            "weak",
            "evidence_gap",
            False,
            None,
        )

    # Check if confirmable
    for term in confirmable_terms:
        if term in req_lower:
            question = build_question_text(requirement, "user_confirmation_needed", user_id=user_id)
            return (
                "missing",
                "user_confirmation_needed",
                True,
                question,
            )

    # True gap
    return (
        "missing",
        "true_gap",
        False,
        None,
    )


# ==============================================================================
# REVISION STRATEGY BUILDER
# ==============================================================================

def build_revision_strategy(
    weak_reqs: list,
    missing_reqs: list,
) -> list:
    """Build a prioritized list of revision recommendations for Draft 2."""
    strategy = []

    wording_gaps = [r for r in weak_reqs if r.gap_type == "wording_gap"]
    evidence_gaps = [r for r in weak_reqs if r.gap_type == "evidence_gap"]
    true_gaps = [r for r in missing_reqs if r.gap_type == "true_gap"]
    blocked = [r for r in missing_reqs if r.gap_type == "blocked_or_high_risk"]

    if wording_gaps:
        strategy.append(
            f"Strengthen language for {len(wording_gaps)} wording gap(s): "
            f"{', '.join(r.jd_requirement[:40] for r in wording_gaps[:3])}."
        )

    if evidence_gaps:
        strategy.append(
            f"Add stronger proof points for {len(evidence_gaps)} evidence gap(s): "
            f"{', '.join(r.jd_requirement[:40] for r in evidence_gaps[:3])}."
        )

    if true_gaps:
        strategy.append(
            f"{len(true_gaps)} true gap(s) cannot be filled: "
            f"{', '.join(r.jd_requirement[:40] for r in true_gaps[:3])}. "
            f"Omit or frame as adjacent experience only."
        )

    if blocked:
        strategy.append(
            f"{len(blocked)} blocked requirement(s) detected: "
            f"{', '.join(r.jd_requirement[:40] for r in blocked[:3])}. "
            f"Do not claim. Surface in audit report."
        )

    return strategy


# ==============================================================================
# REGRESSION COMPARISON
# ==============================================================================

def compare_gap_reports(previous_gap_dict: Optional[dict], new_gap_dict: dict) -> list[dict]:
    """
    Detect regressions between two GapReport.to_dict() outputs for the same
    application — a requirement that was "covered" in the previous draft
    and is now "weak" or "missing" in this one. Warn-but-allow, not a
    block: this only reports what regressed, it never raises or prevents
    the new draft from saving (see internal design notes (not in this public copy),
    Section 3A, for why a block was rejected — the underlying coverage
    signal is a keyword-overlap heuristic, not precise enough to trust
    with a hard gate).

    Returns [] if there's no previous draft to compare against (first-ever
    generation for this application) or nothing regressed.
    """
    if not previous_gap_dict:
        return []

    prev_covered = {
        r["jd_requirement"] for r in previous_gap_dict.get("covered_requirements", [])
    }
    if not prev_covered:
        return []

    new_status_by_req = {}
    for r in new_gap_dict.get("weak_requirements", []):
        new_status_by_req[r["jd_requirement"]] = "weak"
    for r in new_gap_dict.get("missing_requirements", []):
        new_status_by_req[r["jd_requirement"]] = "missing"

    return [
        {"jd_requirement": req, "new_status": new_status_by_req[req]}
        for req in prev_covered
        if req in new_status_by_req
    ]


# ==============================================================================
# MAIN GAP ANALYSIS FUNCTION
# ==============================================================================

def analyze_gaps(
    parsed_jd: dict,
    draft_dict: dict,
    fit_scores: dict,
    *,
    user_id: str | None = None,
) -> GapReport:
    """
    Compare Resume Draft 1 against JD requirements and produce a gap report,
    for a specific user.

    V1: Deterministic keyword matching against Draft 1 bullet text and
        fit scorer coverage labels.
    V2: Will call Gemini Flash to read Draft 1 and JD together for a
        more nuanced assessment.

    Args:
        parsed_jd:   Output dict from jd_parser.parse_jd()
        draft_dict:  Output dict from resume_writer.generate_draft_1()
        fit_scores:  Output dict from fit_scorer.score_fit()
        user_id:     Which user's forbidden_claims/screen-risk/gap-question
                     config to apply.

    Returns:
        GapReport dataclass with all findings populated.
    """
    configs = load_all_configs(user_id=user_id)
    forbidden_config = configs["forbidden_claims"]
    forbidden_tools = [
        e["tool"].lower()
        for e in forbidden_config.get("forbidden_tools", [])
    ]
    screen_risk_terms = get_screen_risk_terms(user_id=user_id)
    confirmable_terms = get_confirmable_adjacent_terms(user_id=user_id)

    hard_reqs = parsed_jd.get("hard_requirements", [])
    fit_coverage = fit_scores.get("requirement_coverage", [])
    retrieval = parsed_jd.get("retrieval", {})
    theme_map = get_requirement_theme_map()

    report = GapReport()

    for req in hard_reqs:
        classification, detail, needs_input, question = classify_requirement(
            req, draft_dict, fit_coverage, forbidden_tools,
            screen_risk_terms, confirmable_terms, user_id=user_id,
        )

        if classification == "covered":
            report.covered_requirements.append(CoveredRequirement(
                jd_requirement=req,
                resume_evidence=detail,
                strength="strong",
            ))

        elif classification == "weak":
            gap_type = detail
            fix_map = {
                "wording_gap": f"Strengthen language for '{req[:50]}' in Draft 2.",
                "evidence_gap": f"Add stronger proof point for '{req[:50]}' in Draft 2.",
            }
            report.weak_requirements.append(WeakRequirement(
                jd_requirement=req,
                current_coverage=f"Partial coverage in Draft 1",
                gap_type=gap_type,
                needs_user_input=False,
                suggested_fix=fix_map.get(gap_type, "Review in Draft 2."),
                related_bullets=find_related_bullets(req, retrieval, theme_map),
            ))

        else:  # missing
            gap_type = detail
            question_group_id = get_question_group_id(req, user_id=user_id) if needs_input else None
            suggested_default = (
                get_suggested_default(question_group_id, user_id=user_id)
                if question_group_id else None
            )

            missing = MissingRequirement(
                jd_requirement=req,
                gap_type=gap_type,
                needs_user_input=needs_input,
                question_for_user=question,
                suggested_default=suggested_default,
                question_group_id=question_group_id,
                related_bullets=find_related_bullets(req, retrieval, theme_map),
            )
            report.missing_requirements.append(missing)

            if needs_input and question:
                report.questions_for_user.append({
                    "requirement": req,
                    "question": question,
                    "question_group_id": question_group_id,
                    "suggested_default": suggested_default,
                })

    report.needs_user_input = len(report.questions_for_user) > 0
    report.recommended_revision_strategy = build_revision_strategy(
        report.weak_requirements,
        report.missing_requirements,
    )

    return report