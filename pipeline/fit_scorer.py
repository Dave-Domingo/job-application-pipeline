# pipeline/fit_scorer.py
# Fit and priority scoring node for the job application pipeline.
#
# V1: Deterministic scoring using keyword matching against master inventory
#     and rules from config/scoring_rules.yaml.
#
# V2: Will replace requirement-level matching with a model call while
#     keeping the same output schema and pipeline plumbing.
#
# Input:  ParsedJD dict from jd_parser.py, ApplicationPacket fields
# Output: FitScore dataclass with all score components and labels

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import (
    load_all_configs,
    get_scoring_weights,
    get_fit_categories,
    get_salary_bands,
    get_screen_risk_terms,
    get_coverage_keywords,
)
from pipeline.inventory import (
    get_all_resume_bullets,
    get_all_facts,
    get_unsafe_claims,
    get_forbidden_tools_from_inventory,
    get_safe_metrics,
    get_education,
)


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class RequirementCoverage:
    requirement: str
    status: str  # directly_covered, partially_covered, adjacent_transferable,
                 # not_covered, blocked_or_high_risk
    evidence: str = ""
    source_fact_ids: list = field(default_factory=list)


@dataclass
class FitScore:
    # Core scores
    fit_score: float = 0.0
    fit_category: str = "pending"
    fit_label: str = ""

    # Salary
    salary_score: float = 50.0
    salary_band: str = "unknown"
    salary_range: str = "unknown"
    salary_midpoint_used: Optional[float] = None

    # Screen success
    screen_success_score: float = 0.0
    screen_success_label: str = ""

    # Tailoring efficiency
    tailoring_efficiency_score: float = 0.0
    tailoring_efficiency_label: str = ""

    # Priority
    priority_score: float = 0.0
    priority_label: str = ""

    # Detail
    requirement_coverage: list = field(default_factory=list)
    main_strengths: list = field(default_factory=list)
    main_gaps: list = field(default_factory=list)
    screen_risk_factors: list = field(default_factory=list)
    uncertainty_drivers: list = field(default_factory=list)
    role_family_boost_applied: float = 0.0
    location_status: str = "unclear"
    location_modifier_applied: float = 0.0
    cold_interview_odds: str = ""
    recommended_action: str = "generate_package"
    scoring_method: str = "deterministic"

    # M24b model enrichment fields
    score_rationale: str = ""
    top_fit_drivers: list = field(default_factory=list)
    top_risk_drivers: list = field(default_factory=list)
    model_disagreement_note: Optional[str] = None
    model_enrichment_status: str = "not_run"
    model_enrichment_error_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "fit_score": round(self.fit_score, 1),
            "fit_category": self.fit_category,
            "fit_label": self.fit_label,
            "salary_score": round(self.salary_score, 1),
            "salary_band": self.salary_band,
            "salary_range": self.salary_range,
            "salary_midpoint_used": self.salary_midpoint_used,
            "screen_success_score": round(self.screen_success_score, 1),
            "screen_success_label": self.screen_success_label,
            "tailoring_efficiency_score": round(self.tailoring_efficiency_score, 1),
            "tailoring_efficiency_label": self.tailoring_efficiency_label,
            "priority_score": round(self.priority_score, 1),
            "priority_label": self.priority_label,
            "requirement_coverage": [
                {
                    "requirement": r.requirement,
                    "status": r.status,
                    "evidence": r.evidence,
                    "source_fact_ids": r.source_fact_ids,
                }
                for r in self.requirement_coverage
            ],
            "main_strengths": self.main_strengths,
            "main_gaps": self.main_gaps,
            "screen_risk_factors": self.screen_risk_factors,
            "uncertainty_drivers": self.uncertainty_drivers,
            "role_family_boost_applied": self.role_family_boost_applied,
            "location_status": self.location_status,
            "location_modifier_applied": self.location_modifier_applied,
            "cold_interview_odds": self.cold_interview_odds,
            "recommended_action": self.recommended_action,
            "scoring_method": self.scoring_method,
            "score_rationale": self.score_rationale,
            "top_fit_drivers": self.top_fit_drivers,
            "top_risk_drivers": self.top_risk_drivers,
            "model_disagreement_note": self.model_disagreement_note,
            "model_enrichment_status": self.model_enrichment_status,
            "model_enrichment_error_type": self.model_enrichment_error_type,
        }


# ==============================================================================
# SALARY SCORING
# ==============================================================================

def score_salary(
    salary_min: Optional[float],
    salary_max: Optional[float],
    salary_bands: list
) -> tuple[float, str, str, Optional[float]]:
    """
    Calculate salary score from min/max salary range.
    Returns (score, band_label, range_string, midpoint_used).
    """
    # Found live (2026-07-31, the second user's real account pre-flight): salary_min/
    # salary_max default to 0.0, not None, when a JD states no salary. The
    # old `is None` check let a real 0.0/0.0 fall through to midpoint=0.0,
    # which silently lands in the lowest band ("near_disqualifying") instead
    # of being recognized as unknown — confidently wrong is worse than
    # blank. `not salary_min and not salary_max` treats 0/0.0/None as "no
    # data" uniformly, while still scoring a real single-sided value (e.g.
    # min=0, max=45000) correctly via the branches below.
    if not salary_min and not salary_max:
        return 50.0, "unknown", "not listed", None

    if salary_min and salary_max:
        midpoint = (salary_min + salary_max) / 2
    elif salary_min:
        midpoint = salary_min
    else:
        midpoint = salary_max

    for band in salary_bands:
        if band["min_salary"] <= midpoint <= band["max_salary"]:
            range_str = f"${int(band['min_salary']):,}-${int(band['max_salary']):,}"
            return float(band["score"]), band["label"], range_str, midpoint

    return 100.0, "excellent", "$140k+", midpoint


# ==============================================================================
# ROLE FAMILY BOOST
# ==============================================================================

# PARENT_FAMILIES/OVERLAY_FAMILIES removed - dead code, never referenced
# anywhere else in this file.
# FAMILY_BOOST removed - fit_boost now lives per-family in each user's own
# role_families.yaml (Phase 4), read via config_loader instead of a
# hardcoded dict keyed by Joe's own family names.


def get_family_boost(
    role_family: str, sub_family: Optional[str], *, user_id: str | None = None,
) -> float:
    """
    Return a modest base fit boost based on role family match.
    Parent family match: 8-12 points.
    Sub-family match: 4-8 points.
    Ambiguous: 0-3 points.
    Boost cannot override missing evidence for specific requirements.
    """
    from pipeline.config_loader import get_role_family

    def _boost(family_name: Optional[str]) -> float:
        if not family_name:
            return 0
        try:
            return get_role_family(family_name, user_id=user_id).get("fit_boost", 0)
        except KeyError:
            return 0

    parent_boost = _boost(role_family)
    sub_boost = _boost(sub_family) * 0.5 if sub_family else 0
    return min(parent_boost + sub_boost, 12)


# ==============================================================================
# REQUIREMENT COVERAGE MATCHING
# ==============================================================================

# COVERAGE_KEYWORDS moved to config/coverage_keywords.yaml (shared/global -
# generic JD vocabulary, see that file's header). Load via
# config_loader.get_coverage_keywords() and pass into match_requirement()/
# calculate_fit_score() instead of reading a module global.
#
# SCREEN_RISK_TERMS/BLOCKED_TERMS moved to each user's own
# forbidden_claims.yaml (screen_risk_terms field) - these are personal:
# what's a screen risk for Joe ("clinical operations") is a core
# qualification for another user. Load via
# config_loader.get_screen_risk_terms(user_id=...) and pass in.


def normalize(text: str) -> str:
    """Lowercase and strip for consistent matching."""
    return text.lower().strip()


def match_requirement(
    requirement: str,
    bullets: list,
    facts: list,
    forbidden_tools: list,
    screen_risk_terms: list,
    coverage_keywords: dict,
) -> RequirementCoverage:
    """
    Assess coverage of a single hard requirement against the master inventory.

    Labels:
        directly_covered        Verified fact or bullet clearly covers this
        partially_covered       Related experience exists, not direct
        adjacent_transferable   Transferable but not direct
        not_covered             No inventory coverage found
        blocked_or_high_risk    Forbidden tool or unsafe claim required

    screen_risk_terms: this user's own personal risk-term list (from
    forbidden_claims.yaml) - not a shared taxonomy.
    coverage_keywords: shared/global JD-concept -> keyword-synonym map
    (config/coverage_keywords.yaml).
    """
    req_lower = normalize(requirement)

    # Check for blocked terms first
    for term in screen_risk_terms:
        if term in req_lower:
            return RequirementCoverage(
                requirement=requirement,
                status="blocked_or_high_risk",
                evidence=f"Requirement contains blocked term: {term}",
            )

    # Check forbidden tools
    for tool in forbidden_tools:
        if normalize(tool) in req_lower:
            return RequirementCoverage(
                requirement=requirement,
                status="blocked_or_high_risk",
                evidence=f"Forbidden tool mentioned: {tool}",
            )

    # Check direct bullet matches
    for bullet in bullets:
        bullet_text = normalize(bullet.get("bullet", ""))
        bullet_title = normalize(bullet.get("title", ""))
        if any(word in bullet_text or word in bullet_title
               for word in req_lower.split()
               if len(word) > 4):
            return RequirementCoverage(
                requirement=requirement,
                status="directly_covered",
                evidence=f"Covered by: {bullet.get('title', '')}",
                source_fact_ids=bullet.get("source_facts", []),
            )

    # Check coverage keyword mappings
    for concept, keywords in coverage_keywords.items():
        concept_words = concept.lower().split()
        concept_match = any(word in req_lower for word in concept_words if len(word) > 4)
        keyword_match = any(kw in req_lower for kw in keywords)
        if concept_match or keyword_match:
            # Check if concept maps to inventory facts
            for fact in facts:
                fact_text = normalize(str(fact.get("verified_facts", "")))
                fact_title = normalize(fact.get("title", ""))
                if any(kw in fact_text or kw in fact_title for kw in keywords):
                    return RequirementCoverage(
                        requirement=requirement,
                        status="partially_covered",
                        evidence=f"Related experience: {fact.get('title', '')}",
                        source_fact_ids=[fact.get("id", "")],
                    )

            # Concept recognized but no direct fact match
            return RequirementCoverage(
                requirement=requirement,
                status="adjacent_transferable",
                evidence=f"Transferable experience exists for: {concept}",
            )

    return RequirementCoverage(
        requirement=requirement,
        status="not_covered",
        evidence="No inventory coverage found.",
    )


# ==============================================================================
# FIT SCORE CALCULATION
# ==============================================================================

def calculate_fit_score(
    parsed_jd: dict,
    bullets: list,
    facts: list,
    forbidden_tools: list,
    family_boost: float,
    screen_risk_terms: list,
    coverage_keywords: dict,
) -> tuple[float, list, list, list]:
    """
    Calculate fit score from requirement coverage.
    Returns (fit_score, coverage_list, strengths, gaps).
    """
    hard_reqs = parsed_jd.get("hard_requirements", [])

    if not hard_reqs:
        base = 50.0 + family_boost
        return min(base, 95.0), [], [], []

    coverage_list = []
    for req in hard_reqs:
        coverage = match_requirement(
            req, bullets, facts, forbidden_tools, screen_risk_terms, coverage_keywords,
        )
        coverage_list.append(coverage)

    status_scores = {
        "directly_covered": 100,
        "partially_covered": 70,
        "adjacent_transferable": 45,
        "not_covered": 0,
        "blocked_or_high_risk": -10,
    }

    total = sum(status_scores.get(c.status, 0) for c in coverage_list)
    base_fit = total / len(coverage_list) if coverage_list else 50.0

    # Apply family boost — cannot convert not_covered to covered
    fit_score = min(base_fit + family_boost, 95.0)
    fit_score = max(fit_score, 0.0)

    # Build strengths and gaps
    strengths = [
        c.requirement for c in coverage_list
        if c.status in ("directly_covered", "partially_covered")
    ]
    gaps = [
        c.requirement for c in coverage_list
        if c.status in ("not_covered", "blocked_or_high_risk")
    ]

    return fit_score, coverage_list, strengths, gaps


# ==============================================================================
# SCREEN SUCCESS SCORE
# ==============================================================================

SCREEN_PENALTIES = {
    "forbidden_tool_required": 20,
    "advanced_sql_required": 15,
    "mba_required": 10,
    "mba_preferred": 5,
    "consulting_required": 15,
    "healthcare_required": 15,
    "pmp_required": 8,
    "screen_risk_keyword": 5,
}


def calculate_screen_success_score(
    parsed_jd: dict, screen_risk_terms: list,
) -> tuple[float, list]:
    """
    Calculate screen success score.
    Starts at 80 and applies penalties for screen risk signals.
    Returns (score, risk_factors).

    screen_risk_terms: this user's own personal risk-term list (from
    forbidden_claims.yaml) - not a shared taxonomy.
    """
    score = 80.0
    risk_factors = []

    forbidden_detected = parsed_jd.get("forbidden_tools_detected", [])
    for tool in forbidden_detected:
        score -= SCREEN_PENALTIES["forbidden_tool_required"]
        risk_factors.append(f"Forbidden tool required: {tool}")

    screen_risks = parsed_jd.get("screen_risk_keywords_detected", [])
    for kw in screen_risks:
        kw_lower = normalize(kw)
        if "mba required" in kw_lower:
            score -= SCREEN_PENALTIES["mba_required"]
            risk_factors.append("MBA required")
        elif "mba" in kw_lower:
            score -= SCREEN_PENALTIES["mba_preferred"]
            risk_factors.append("MBA preferred")
        elif "consulting" in kw_lower:
            score -= SCREEN_PENALTIES["consulting_required"]
            risk_factors.append("Consulting background required")
        elif "sql" in kw_lower:
            score -= SCREEN_PENALTIES["advanced_sql_required"]
            risk_factors.append("Advanced SQL required")
        elif "pmp" in kw_lower:
            score -= SCREEN_PENALTIES["pmp_required"]
            risk_factors.append("PMP required")
        else:
            score -= SCREEN_PENALTIES["screen_risk_keyword"]
            risk_factors.append(f"Screen risk: {kw}")

    # Check hard requirements for screen risk terms
    for req in parsed_jd.get("hard_requirements", []):
        req_lower = normalize(req)
        for term in screen_risk_terms:
            if term in req_lower and term not in str(risk_factors).lower():
                score -= SCREEN_PENALTIES["screen_risk_keyword"]
                risk_factors.append(f"Requirement contains: {term}")
                break

    return max(score, 0.0), risk_factors


# ==============================================================================
# TAILORING EFFICIENCY SCORE
# ==============================================================================

def calculate_tailoring_efficiency(
    coverage_list: list,
    has_custom_questions: bool,
    cover_letter_required: bool,
) -> float:
    """
    Calculate tailoring efficiency score.
    High when approved blocks cover the JD well.
    Low when many gaps exist or custom questions are required.
    """
    if not coverage_list:
        return 70.0

    covered_count = sum(
        1 for c in coverage_list
        if c.status in ("directly_covered", "partially_covered")
    )
    total = len(coverage_list)
    coverage_ratio = covered_count / total if total > 0 else 0.5

    base = coverage_ratio * 100

    if has_custom_questions:
        base -= 10
    if cover_letter_required:
        base -= 5

    return max(min(base, 100.0), 0.0)


# ==============================================================================
# FIT CATEGORY AND LABELS
# ==============================================================================

def get_fit_category(fit_score: float, fit_categories: dict) -> tuple[str, str]:
    """Assign fit category and label from score."""
    if fit_score > fit_categories.get("flag_above", 95):
        return "flag", "Score may be inflated. Verify before treating as core."
    if fit_score >= fit_categories["core"]["min"]:
        return "core", "Realistic match after truthful tailoring."
    if fit_score >= fit_categories["stretch"]["min"]:
        return "stretch", "Defensible but meaningful screen risk."
    if fit_score >= fit_categories["step"]["min"]:
        return "step", "Lower or adjacent role. Useful for transition leverage."
    return "skip", "Fit too low to generate package."


def get_screen_label(score: float) -> str:
    if score >= 70:
        return "Low screen risk"
    if score >= 50:
        return "Moderate screen risk"
    return "High screen risk"


def get_tailoring_label(score: float) -> str:
    if score >= 80:
        return "Strong inventory coverage"
    if score >= 60:
        return "Moderate inventory coverage"
    return "Significant gaps — additional input likely needed"


def get_priority_label(score: float) -> str:
    if score >= 300:
        return "High priority"
    if score >= 200:
        return "Medium priority"
    return "Low priority"


def get_interview_odds(fit_category: str, screen_score: float) -> str:
    if fit_category == "core" and screen_score >= 70:
        return "2x to 3x baseline"
    if fit_category == "core":
        return "around baseline to 2x baseline"
    if fit_category == "stretch":
        return "around baseline"
    if fit_category == "step":
        return "below baseline"
    return "below baseline"


def get_recommended_action(fit_category: str, fit_score: float) -> str:
    if fit_category == "skip":
        return "skip"
    if fit_category == "flag":
        return "verify_score"
    return "generate_package"


# ==============================================================================
# LLM-PRIMARY REQUIREMENT SCORING
# ==============================================================================

_FIT_SCORER_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "fit_scorer.md"


def _build_candidate_summary(*, user_id: str | None = None) -> str:
    """
    Build a readable summary of the candidate's background from the master
    inventory facts. Passed to the LLM fit scorer in place of the full inventory.

    On failure to load facts, returns an empty-inventory placeholder, not a
    fallback biography - a fallback bio for a *specific* person (which this
    used to be, hardcoded to Joe's own background) would silently score
    every other user against a summary describing someone else. An empty
    placeholder makes the LLM path fail closed (no confident scoring
    possible) instead of confidently scoring against wrong facts; the
    caller already treats any failure here as "fall back to deterministic
    scoring" for the LLM path specifically.
    """
    try:
        facts = get_all_facts(user_id=user_id)
        if not facts:
            raise ValueError("no facts")

        lines = []
        for f in facts:
            title = f.get("title", "")
            translation = f.get("enterprise_translation", "")
            verified = f.get("verified_facts", []) or []
            fact_line = f"- {title}"
            if translation:
                fact_line += f": {translation}"
            if verified:
                fact_line += f" (verified: {'; '.join(str(v) for v in verified[:2])})"
            lines.append(fact_line)

        summary = "Candidate experience inventory:\n" + "\n".join(lines)

        # Found live (2026-07-31, the second user's real account pre-flight): this
        # summary never included education at all, so any JD with a degree
        # requirement scored "not_covered" regardless of the candidate's
        # real credentials — not a judgment failure, the LLM was simply
        # never shown it.
        edu = get_education(user_id=user_id)
        edu_line = " / ".join(
            p for p in (edu.get("degree", ""), edu.get("institution", ""), edu.get("years", "")) if p
        )
        if edu_line:
            summary += f"\n\nEducation:\n- {edu_line}"

        return summary
    except Exception:
        return "Candidate experience inventory: (unavailable)"


def _score_requirements_with_llm(
    result: FitScore,
    parsed_jd: dict,
    application_id: str = "unknown",
    *,
    user_id: str | None = None,
) -> bool:
    """
    Use the LLM to assess requirement coverage and populate result in place.
    Returns True on success, False on any failure (caller falls back to
    deterministic scoring).
    """
    import json as _json
    import re as _re
    from pipeline.model_caller import call_model, ModelCallError

    hard_reqs = parsed_jd.get("hard_requirements", [])
    if not hard_reqs:
        return False

    forbidden_tools = get_forbidden_tools_from_inventory(user_id=user_id)
    candidate_summary = _build_candidate_summary(user_id=user_id)
    if candidate_summary == "Candidate experience inventory: (unavailable)":
        # Facts genuinely failed to load - don't send a useless prompt to
        # the LLM, fall back to deterministic scoring immediately.
        return False

    prompt_template = _FIT_SCORER_PROMPT_PATH.read_text(encoding="utf-8")
    prompt = "\n".join(
        line for line in prompt_template.splitlines()
        if not line.startswith("#")
    ).strip()

    prompt = (
        prompt
        .replace("{job_title}", str(parsed_jd.get("job_title", "Unknown")))
        .replace("{company_name}", str(parsed_jd.get("company_name", "Unknown")))
        .replace("{role_family}", str(parsed_jd.get("role_family", "unknown")))
        .replace("{hard_requirements}", "\n".join(f"- {r}" for r in hard_reqs))
        .replace("{candidate_summary}", candidate_summary)
        .replace("{forbidden_tools}", ", ".join(forbidden_tools) if forbidden_tools else "None")
    )

    try:
        response = call_model(
            node_name="fit_scorer",
            messages=[{"role": "user", "content": prompt}],
            application_id=application_id,
            prompt_path=str(_FIT_SCORER_PROMPT_PATH),
        )
    except ModelCallError:
        return False

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = _re.sub(r"^```(?:json)?\s*", "", raw)
        raw = _re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        data = _json.loads(raw)
    except Exception:
        return False

    # Populate coverage list
    coverage_list = []
    for item in data.get("requirement_coverage", []):
        coverage_list.append(RequirementCoverage(
            requirement=item.get("requirement", ""),
            status=item.get("status", "not_covered"),
            evidence=item.get("evidence", ""),
            source_fact_ids=[],
        ))
    result.requirement_coverage = coverage_list

    # Raw fit score from LLM (family boost applied downstream)
    raw_fit = float(data.get("fit_score", 0))
    result.fit_score = raw_fit

    result.main_strengths = data.get("main_strengths", [])[:5]
    result.main_gaps = data.get("main_gaps", [])[:5]
    result.score_rationale = data.get("score_rationale", "")
    result.top_fit_drivers = data.get("top_fit_drivers", [])
    result.top_risk_drivers = data.get("top_risk_drivers", [])

    # LLM assigns category based on the nature of the fit, not a score threshold
    llm_category = data.get("fit_category", "")
    valid_categories = {"core", "stretch", "step", "skip", "flag"}
    if llm_category in valid_categories:
        result.fit_category = llm_category

    result.scoring_method = "model"
    result.model_enrichment_status = "success"
    return True


# ==============================================================================
# MAIN SCORE FUNCTION
# ==============================================================================

def score_fit(
    parsed_jd: dict,
    salary_min: Optional[float] = None,
    salary_max: Optional[float] = None,
    cover_letter_required: bool = False,
    custom_questions: list = None,
    application_id: str = "unknown",
    *,
    user_id: str | None = None,
) -> FitScore:
    """
    Score a parsed JD against this user's master inventory.

    V1: Deterministic keyword matching with role-family-aware boost.
    V2: Will replace requirement matching with a model call while keeping
        the same FitScore output schema.

    Args:
        parsed_jd:            Output dict from jd_parser.parse_jd()
        salary_min:           Job salary minimum if known
        salary_max:           Job salary maximum if known
        cover_letter_required: Whether cover letter is needed
        custom_questions:     List of custom questions if any
        user_id:              Which user's inventory/config to score against

    Returns:
        FitScore dataclass with all components populated.
    """
    configs = load_all_configs(user_id)
    salary_bands = get_salary_bands(user_id)
    fit_categories = get_fit_categories()
    weights = get_scoring_weights()
    screen_risk_terms = get_screen_risk_terms(user_id)
    coverage_keywords = get_coverage_keywords()

    bullets = get_all_resume_bullets(user_id=user_id)
    facts = get_all_facts(user_id=user_id)
    forbidden_tools = get_forbidden_tools_from_inventory(user_id=user_id)

    result = FitScore()

    # Salary score
    result.salary_score, result.salary_band, result.salary_range, \
        result.salary_midpoint_used = score_salary(
            salary_min, salary_max, salary_bands
        )

    # Role family boost
    role_family = parsed_jd.get("role_family", "unknown")
    sub_family = parsed_jd.get("sub_family")
    boost = get_family_boost(role_family, sub_family, user_id=user_id)
    result.role_family_boost_applied = boost

    # Requirement coverage — LLM primary, deterministic fallback
    llm_ok = _score_requirements_with_llm(result, parsed_jd, application_id, user_id=user_id)
    if not llm_ok:
        fit_score, coverage_list, strengths, gaps = calculate_fit_score(
            parsed_jd, bullets, facts, forbidden_tools, boost,
            screen_risk_terms, coverage_keywords,
        )
        result.fit_score = fit_score
        result.requirement_coverage = coverage_list
        result.main_strengths = strengths[:5]
        result.main_gaps = gaps[:5]
        result.scoring_method = "deterministic"

    # Apply family boost to LLM score (deterministic path already includes it)
    if llm_ok:
        result.fit_score = min(result.fit_score + boost, 95.0)

    # Fit category: LLM assigns on model path; threshold lookup for deterministic fallback
    if not llm_ok:
        result.fit_category, result.fit_label = get_fit_category(
            result.fit_score, fit_categories
        )
    else:
        _, result.fit_label = get_fit_category(result.fit_score, fit_categories)

    # Screen success score
    result.screen_success_score, result.screen_risk_factors = \
        calculate_screen_success_score(parsed_jd, screen_risk_terms)
    result.screen_success_label = get_screen_label(result.screen_success_score)

    # Tailoring efficiency
    has_questions = bool(custom_questions)
    result.tailoring_efficiency_score = calculate_tailoring_efficiency(
        result.requirement_coverage, has_questions, cover_letter_required
    )
    result.tailoring_efficiency_label = get_tailoring_label(
        result.tailoring_efficiency_score
    )

    # Priority score
    result.priority_score = (
        result.salary_score * weights["salary_score"] +
        result.fit_score * weights["fit_score"] +
        result.screen_success_score * weights["screen_success_score"] +
        result.tailoring_efficiency_score * weights["tailoring_efficiency_score"]
    )

    # Location modifier — flat adjustment based on work arrangement and geography
    location_analysis = parsed_jd.get("location_analysis", {})
    location_status = location_analysis.get("location_status", "unclear")
    location_modifiers = configs.get("scoring_rules", {}).get("location_modifiers", {})
    location_modifier = float(location_modifiers.get(location_status, 0))
    result.priority_score = max(result.priority_score + location_modifier, 0.0)
    result.location_status = location_status
    result.location_modifier_applied = location_modifier

    result.priority_label = get_priority_label(result.priority_score)

    # Cold interview odds and recommended action
    result.cold_interview_odds = get_interview_odds(
        result.fit_category, result.screen_success_score
    )
    result.recommended_action = get_recommended_action(
        result.fit_category, result.fit_score
    )

    # Uncertainty drivers
    uncertainty = []
    if parsed_jd.get("ambiguous_family"):
        uncertainty.append("Role family classification is ambiguous")
    if result.main_gaps:
        uncertainty.append(f"{len(result.main_gaps)} hard requirements have no inventory coverage")
    if result.screen_risk_factors:
        uncertainty.append(f"{len(result.screen_risk_factors)} screen risk factors detected")
    result.uncertainty_drivers = uncertainty

    return result


# ==============================================================================
# M24b: MODEL RATIONALE (additive — runs after deterministic score_fit)
# ==============================================================================

_RATIONALE_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "fit_scorer_rationale.md"


def enrich_fit_score(
    result: FitScore,
    parsed_jd: dict,
    application_id: str = "unknown",
) -> FitScore:
    """
    Optionally enrich a FitScore with a Gemini-generated rationale.
    Only runs when stub_mode is false.
    Does not modify any numeric score — explanation only.
    Returns the same FitScore object (modified in place).
    """
    import json as _json
    from pipeline.model_caller import call_model, ModelCallError
    from pipeline.config_loader import load_all_configs

    # Build a brief candidate summary from master_inventory.yaml
    try:
        configs = load_all_configs()
        inv = configs.get("master_inventory", {})
        candidate_name = inv.get("candidate", {}).get("name", "Candidate")
        roles = [
            f"{e.get('title', '')} at {e.get('company', '')}"
            for e in (inv.get("experience", {}).get("positions", []) or [])[:3]
        ]
        candidate_summary = (
            f"{candidate_name}. Recent roles: {'; '.join(roles)}."
            if roles else "Senior operator with logistics leadership and franchise entrepreneurship background."
        )
    except Exception:
        candidate_summary = "Senior operator with logistics leadership and franchise entrepreneurship background."

    prompt_template = _RATIONALE_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = "\n".join(
        line for line in prompt_template.splitlines()
        if not line.startswith("#")
    ).strip()

    hard_reqs = "\n".join(f"- {r}" for r in parsed_jd.get("hard_requirements", []))
    strengths  = "\n".join(f"- {s}" for s in result.main_strengths)
    gaps       = "\n".join(f"- {g}" for g in result.main_gaps)
    risks      = "\n".join(f"- {r}" for r in result.screen_risk_factors)

    prompt_body = (
        prompt_body
        .replace("{candidate_summary}", candidate_summary)
        .replace("{job_title}", str(parsed_jd.get("role_family", "unknown")))
        .replace("{company_name}", "")
        .replace("{role_family}", str(parsed_jd.get("role_family", "unknown")))
        .replace("{sub_family}", str(parsed_jd.get("sub_family") or "—"))
        .replace("{seniority_level}", str(parsed_jd.get("seniority_level", "unknown")))
        .replace("{hard_requirements}", hard_reqs or "None extracted")
        .replace("{fit_score}", str(round(result.fit_score, 1)))
        .replace("{fit_category}", result.fit_category)
        .replace("{priority_score}", str(round(result.priority_score, 1)))
        .replace("{screen_success_score}", str(round(result.screen_success_score, 1)))
        .replace("{main_strengths}", strengths or "None")
        .replace("{main_gaps}", gaps or "None")
        .replace("{screen_risk_factors}", risks or "None")
        .replace("{role_family_boost}", str(result.role_family_boost_applied))
    )

    try:
        response = call_model(
            node_name="fit_scorer",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_RATIONALE_PROMPT_PATH),
        )
    except ModelCallError as e:
        result.model_enrichment_status = "error"
        result.model_enrichment_error_type = e.error_type
        return result

    raw = response.content.strip()
    if raw.startswith("```"):
        import re as _re
        raw = _re.sub(r"^```(?:json)?\s*", "", raw)
        raw = _re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        rationale = _json.loads(raw)
    except Exception:
        result.model_enrichment_status = "error"
        result.model_enrichment_error_type = "invalid_response"
        return result

    result.score_rationale        = rationale.get("score_rationale", "")
    result.top_fit_drivers        = rationale.get("top_fit_drivers") or []
    result.top_risk_drivers       = rationale.get("top_risk_drivers") or []
    result.model_disagreement_note = rationale.get("possible_model_disagreement")
    result.scoring_method         = "deterministic+model"
    result.model_enrichment_status = "success"
    return result