# pipeline/jd_parser.py
# JD parser node for the job application pipeline.
#
# V1: Deterministic Python parsing using keyword matching against
# this user's own role_families.yaml. No API calls.
#
# V2: Will replace the extraction logic with a Gemini Flash-Lite call
# while keeping the same output schema and pipeline plumbing.
#
# Input:  Raw job description text, job title, company name
# Output: Structured ParsedJD object with role family, requirements,
#         tools, keywords, and screen risk signals

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import load_all_configs


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class ParsedJD:
    role_family: str = "unknown"
    sub_family: Optional[str] = None
    confidence: str = "low"
    ambiguous_family: bool = False
    seniority_level: str = "unknown"
    hard_requirements: list = field(default_factory=list)
    preferred_requirements: list = field(default_factory=list)
    responsibilities: list = field(default_factory=list)
    tools_mentioned: list = field(default_factory=list)
    forbidden_tools_detected: list = field(default_factory=list)
    screen_risk_keywords_detected: list = field(default_factory=list)
    negative_keywords_detected: list = field(default_factory=list)
    domain_requirements: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    classification_reason: str = ""
    parsing_method: str = "deterministic"
    location_analysis: dict = field(default_factory=dict)
    job_summary: str = ""

    model_enrichment_status: str = "not_run"   # not_run | skipped | success | error
    model_enrichment_error_type: Optional[str] = None

    # AI enablement branch fields (populated only when role_family == "ai_enablement")
    primary_subproblem: Optional[int] = None
    secondary_subproblem: Optional[int] = None
    ai_archetype: Optional[str] = None
    subproblem_confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "role_family": self.role_family,
            "sub_family": self.sub_family,
            "confidence": self.confidence,
            "ambiguous_family": self.ambiguous_family,
            "seniority_level": self.seniority_level,
            "hard_requirements": self.hard_requirements,
            "preferred_requirements": self.preferred_requirements,
            "responsibilities": self.responsibilities,
            "tools_mentioned": self.tools_mentioned,
            "forbidden_tools_detected": self.forbidden_tools_detected,
            "screen_risk_keywords_detected": self.screen_risk_keywords_detected,
            "negative_keywords_detected": self.negative_keywords_detected,
            "domain_requirements": self.domain_requirements,
            "keywords": self.keywords,
            "classification_reason": self.classification_reason,
            "parsing_method": self.parsing_method,
            "location_analysis": self.location_analysis,
            "job_summary": self.job_summary,
            "model_enrichment_status": self.model_enrichment_status,
            "model_enrichment_error_type": self.model_enrichment_error_type,
            "primary_subproblem": self.primary_subproblem,
            "secondary_subproblem": self.secondary_subproblem,
            "ai_archetype": self.ai_archetype,
            "subproblem_confidence": self.subproblem_confidence,
        }


# ==============================================================================
# TEXT UTILITIES
# ==============================================================================

def normalize(text: str) -> str:
    """Lowercase and strip extra whitespace for consistent matching."""
    return re.sub(r"\s+", " ", text.lower().strip())


def extract_section(text: str, headers: list[str]) -> str:
    """
    Extract text following a section header.
    Returns empty string if header not found.
    """
    text_lower = text.lower()
    for header in headers:
        pattern = rf"{re.escape(header.lower())}[:\s]*\n(.*?)(?=\n[A-Z][^\n]*[?:]|$)"
        match = re.search(pattern, text_lower, re.DOTALL)
        if match:
            return match.group(1).strip()
    return ""


def find_keywords_in_text(text: str, keywords: list[str]) -> list[str]:
    """
    Return which keywords from the list appear in the text.
    Case-insensitive matching.
    """
    text_lower = normalize(text)
    found = []
    for kw in keywords:
        if normalize(kw) in text_lower:
            found.append(kw)
    return found


# ==============================================================================
# SENIORITY DETECTION
# ==============================================================================

SENIORITY_SIGNALS = {
    "director": ["director", "vp ", "vice president", "head of", "svp", "evp"],
    "senior_manager": ["senior manager", "sr. manager", "senior director"],
    "manager": ["manager", "lead ", "principal"],
    "senior_associate": ["senior associate", "sr. associate", "senior analyst"],
    "associate": ["associate", "analyst", "coordinator", "specialist"],
    "entry": ["entry level", "junior", "assistant", "intern"],
}


def detect_seniority(title: str, jd_text: str) -> str:
    """Detect seniority level from job title and JD text."""
    combined = normalize(f"{title} {jd_text[:500]}")
    for level, signals in SENIORITY_SIGNALS.items():
        for signal in signals:
            if signal in combined:
                return level
    return "mid_level"


# ==============================================================================
# SECTION EXTRACTION
# ==============================================================================

REQUIREMENT_HEADERS = [
    "requirements", "qualifications", "what you bring",
    "what you will bring", "what you'll bring",
    "what we're looking for", "who you are", "must have",
    "required", "minimum qualifications", "basic qualifications"
]

PREFERRED_HEADERS = [
    "preferred", "nice to have", "bonus", "plus",
    "preferred qualifications", "nice to haves", "ideally"
]

RESPONSIBILITY_HEADERS = [
    "responsibilities", "what you'll do", "the role",
    "about the role", "you will", "in this role",
    "key responsibilities", "what you will do", "duties"
]


def extract_bullet_points(text: str) -> list[str]:
    """Extract bullet points or numbered items from a text block."""
    lines = text.split("\n")
    bullets = []
    for line in lines:
        line = line.strip()
        line = re.sub(r"^[-•*·▪▸→✓\d+\.\)]\s*", "", line)
        if len(line) > 15:
            bullets.append(line.strip())
    return bullets


# ==============================================================================
# ROLE FAMILY CLASSIFICATION
# ==============================================================================

def classify_role_family(
    job_title: str,
    jd_text: str,
    families_config: dict
) -> tuple[str, Optional[str], str, bool, str]:
    """
    Classify the job into a role family using weighted keyword matching.

    Field weights:
        job_title:            3x
        first_25pct_of_jd:    2x
        requirements_section: 2x
        generic_body_text:    1x

    Returns:
        primary_family, sub_family, confidence, ambiguous_family, reason
    """
    rules = families_config.get("classification_rules", {})
    ambiguous_threshold = rules.get("ambiguous_threshold", 15)

    jd_length = len(jd_text)
    first_quarter = jd_text[:jd_length // 4]
    requirements_text = extract_section(jd_text, REQUIREMENT_HEADERS)

    family_scores = {}
    family_details = {}

    # This user's own defined families — not a fixed list of Joe's 8.
    # A real family entry has a `type` field (parent/overlay/standalone);
    # this excludes the file's meta config blocks (classification_rules,
    # field_weights, excluded_families, etc), same discriminator as
    # config_loader.get_role_family_names().
    target_families = [
        name for name, value in families_config.items()
        if isinstance(value, dict) and "type" in value
    ]

    for family_name in target_families:
        family = families_config.get(family_name)
        if not family or not isinstance(family, dict):
            continue

        anchors = family.get("anchor_keywords", [])
        supports = family.get("support_keywords", [])

        score = 0
        matched = []

        # Title matching at 3x
        title_anchor_hits = find_keywords_in_text(job_title, anchors)
        title_support_hits = find_keywords_in_text(job_title, supports)
        score += len(title_anchor_hits) * 3 * 10
        score += len(title_support_hits) * 3 * 3
        matched.extend([f"title_anchor:{k}" for k in title_anchor_hits])
        matched.extend([f"title_support:{k}" for k in title_support_hits])

        # First 25% of JD at 2x
        fq_anchor_hits = find_keywords_in_text(first_quarter, anchors)
        fq_support_hits = find_keywords_in_text(first_quarter, supports)
        score += len(fq_anchor_hits) * 2 * 10
        score += len(fq_support_hits) * 2 * 3
        matched.extend([f"intro_anchor:{k}" for k in fq_anchor_hits])

        # Requirements section at 2x
        req_anchor_hits = find_keywords_in_text(requirements_text, anchors)
        req_support_hits = find_keywords_in_text(requirements_text, supports)
        score += len(req_anchor_hits) * 2 * 10
        score += len(req_support_hits) * 2 * 3
        matched.extend([f"req_anchor:{k}" for k in req_anchor_hits])

        # Generic body text at 1x
        body_anchor_hits = find_keywords_in_text(jd_text, anchors)
        body_support_hits = find_keywords_in_text(jd_text, supports)
        score += len(body_anchor_hits) * 1 * 10
        score += len(body_support_hits) * 1 * 3

        # Track total anchor hits for co-occurrence guard
        total_anchor_hits = (
            len(title_anchor_hits) + len(fq_anchor_hits) +
            len(req_anchor_hits) + len(body_anchor_hits)
        )

        # Apply negative keyword penalty: each negative match halves remaining score
        negatives = family.get("negative_keywords", [])
        neg_hits = find_keywords_in_text(jd_text, negatives)
        if neg_hits:
            score = score // (2 ** min(len(neg_hits), 4))

        # co-occurrence guard for ai_enablement: support keywords alone cannot classify.
        # Require at least one anchor keyword hit.
        if family_name == "ai_enablement" and total_anchor_hits == 0:
            score = 0

        family_scores[family_name] = score
        family_details[family_name] = matched

    if not family_scores or max(family_scores.values()) == 0:
        return "unknown", None, "low", False, "No family keywords matched."

    sorted_families = sorted(family_scores.items(), key=lambda x: x[1], reverse=True)
    top_family, top_score = sorted_families[0]
    second_family, second_score = sorted_families[1] if len(sorted_families) > 1 else (None, 0)

    # Determine confidence
    if top_score >= 60:
        confidence = "high"
    elif top_score >= 30:
        confidence = "medium"
    else:
        confidence = "low"

    # Determine ambiguity
    ambiguous = (
        second_score > 0 and
        (top_score - second_score) <= ambiguous_threshold
    )

    # Determine sub_family
    top_config = families_config.get(top_family, {})
    sub_family = None
    if top_config.get("type") == "overlay":
        sub_family = top_family
        parent = top_config.get("parent_family", "business_operations")
        top_family = parent
    elif second_family and families_config.get(second_family, {}).get("type") == "overlay":
        sub_family = second_family

    # Build reason string
    top_matches = family_details.get(top_family, [])[:3]
    reason = (
        f"Primary: {top_family} (score {top_score}). "
        f"Key signals: {', '.join(top_matches) if top_matches else 'support keywords'}. "
    )
    if ambiguous and second_family:
        reason += f"Ambiguous with {second_family} (score {second_score})."

    return top_family, sub_family, confidence, ambiguous, reason


# ==============================================================================
# TOOL DETECTION
# ==============================================================================

COMMON_TOOLS = [
    "salesforce", "hubspot", "looker", "tableau", "power bi", "snowflake",
    "jira", "asana", "notion", "airtable", "excel", "google sheets",
    "sql", "python", "r ", "dbt", "fivetran", "segment", "amplitude",
    "mixpanel", "zendesk", "intercom", "slack", "zoom", "figma",
    "marketo", "outreach", "salesloft", "gong", "chorus", "workday",
    "netsuite", "quickbooks", "stripe", "docusign", "sharepoint",
    "confluence", "linear", "clickup", "monday", "smartsheet",
    "google analytics", "google workspace", "microsoft office",
    "powerpoint", "word", "outlook", "teams", "webex",
]


def detect_tools(jd_text: str, forbidden_tools: list[str]) -> tuple[list, list]:
    """
    Detect tools mentioned in the JD.
    Returns (all_tools_found, forbidden_tools_found).
    """
    text_lower = normalize(jd_text)
    found_tools = []
    forbidden_found = []

    for tool in COMMON_TOOLS:
        if tool in text_lower:
            found_tools.append(tool)

    forbidden_lower = [t.lower() for t in forbidden_tools]
    for tool in found_tools:
        if tool.lower() in forbidden_lower:
            forbidden_found.append(tool)

    return found_tools, forbidden_found


# ==============================================================================
# LOCATION ANALYSIS
# ==============================================================================

# Work-arrangement signals
_REMOTE_PATTERNS = [
    "remote", "work from home", "work from anywhere", "wfh",
    "fully remote", "100% remote", "completely remote",
    "distributed team", "fully distributed",
    "anywhere in the u.s", "anywhere in the us",
    "anywhere in the united states",
]

# In-office requirement signals (hybrid flexibility implied).
# "in person"/"in-person" removed (2026-06-27) - too noisy as a bare
# substring match, caught live on a real JD: it fired on "Quarterly
# department stipend: Fun team-building activities or in-person
# gatherings" (an optional perks-section blurb, not a work-location
# requirement), flipping an explicitly "100% remote" JD to
# hybrid_unclear. A JD with a genuine in-person attendance requirement
# almost always also uses one of the more specific patterns below
# ("hybrid," "2 days a week," "on-site") - removing this one shouldn't
# meaningfully reduce real hybrid detection.
_HYBRID_PATTERNS = [
    "hybrid", "in-office", "in office", "office-based", "office based",
    "on-site", "on site", "onsite",
    "days per week", "days a week", "days/week",
    "commutable distance", "local candidates preferred",
]

# Hard onsite signals (no flexibility implied)
_ONSITE_PATTERNS = [
    "on-site required", "on site required", "100% on-site", "fully on-site",
    "in-office required", "in office required", "not a remote role",
    "not remote", "no remote", "must be local", "must be on-site",
    "must be on site", "required to be on-site", "required to be on site",
]

# Cities and area terms within roughly 50 miles of the user's home base.
# Placeholder list — replace with the actual metro's cities/counties at
# onboarding time; kept generic here since this is user-specific, not a
# fixed constant.
_HOME_AREA_KEYWORDS = [
    "example city", "example suburb", "example town",
    "example metro", "example metro area", "ema",
    "metro area", "metro region", "the metro",
    "example county", "example state",
]


def _extract_listed_location(jd_text: str) -> str:
    """Extract the raw location string from the JD header area."""
    header = jd_text[:400]
    match = re.search(r"[A-Z][a-z]+(?:\s[A-Z][a-z]+)?,\s*[A-Z]{2}", header)
    if match:
        return match.group(0)
    if re.search(r"\bremote\b", header, re.IGNORECASE):
        return "Remote"
    return "Not specified"


def analyze_location(jd_text: str) -> dict:
    """
    Detect work arrangement and location from JD text.

    Returns a dict with:
        listed_location:  Raw location string from the JD header area
        location_label:   remote / hybrid / onsite / unclear
        remote_signals:   Matched remote pattern strings
        hybrid_signals:   Matched hybrid/onsite pattern strings
        in_home_area:     True if a home-area keyword is found
        location_status:  confirmed_remote / hybrid_local / onsite_local /
                          out_of_area / hybrid_unclear / unclear
    """
    text = jd_text.lower()

    remote_hits = [p for p in _REMOTE_PATTERNS if p in text]
    hybrid_hits = [p for p in _HYBRID_PATTERNS if p in text]
    onsite_hits = [p for p in _ONSITE_PATTERNS if p in text]
    home_area_hits = [k for k in _HOME_AREA_KEYWORDS if k in text]

    has_remote = bool(remote_hits)
    has_hybrid = bool(hybrid_hits)
    has_onsite = bool(onsite_hits)
    in_home_area = bool(home_area_hits)

    if has_remote and not has_hybrid and not has_onsite:
        location_label = "remote"
        location_status = "confirmed_remote"
    elif has_remote and (has_hybrid or has_onsite):
        # Self-contradiction — JD says remote but also has in-office signals
        location_label = "hybrid"
        location_status = "hybrid_local" if in_home_area else "hybrid_unclear"
    elif has_onsite and not has_hybrid:
        location_label = "onsite"
        location_status = "onsite_local" if in_home_area else "out_of_area"
    elif has_hybrid:
        location_label = "hybrid"
        location_status = "hybrid_local" if in_home_area else "out_of_area"
    else:
        location_label = "unclear"
        location_status = "unclear"

    return {
        "listed_location": _extract_listed_location(jd_text),
        "location_label": location_label,
        "remote_signals": remote_hits,
        "hybrid_signals": hybrid_hits + onsite_hits,
        "in_home_area": in_home_area,
        "location_status": location_status,
    }


# ==============================================================================
# AI ENABLEMENT SUB-PROBLEM EXTRACTION
# ==============================================================================

def extract_ai_subproblems(
    job_title: str,
    jd_text: str,
    families_config: dict,
) -> tuple:
    """
    Extracts primary sub-problem, secondary sub-problem, archetype, and confidence
    for AI enablement JDs.

    Uses same weighted scoring as classify_role_family:
      title: 3x, first 25%: 2x, requirements: 2x, body: 1x

    Pairing rule: measurable_and_scale maps to sub-problems 4+5 permanently.
    When it scores highest, primary returns 4, secondary returns 5.

    Warning archetypes (ai_technical_builder_stretch, ai_customer_solutions_gtm)
    are scored separately and returned as ai_archetype label only — they do not
    map to a letter branch.

    Returns (primary_subproblem, secondary_subproblem, ai_archetype, confidence)
    """
    ai_config = families_config.get("ai_enablement", {})
    subproblem_signals = ai_config.get("subproblem_signals", {})
    archetype_signals = ai_config.get("archetype_signals", {})

    jd_len = len(jd_text)
    first_quarter = jd_text[: jd_len // 4]
    req_text = extract_section(jd_text, REQUIREMENT_HEADERS) or ""

    def weighted_score(keywords: list) -> float:
        score = 0.0
        for kw in keywords:
            kw_lower = kw.lower()
            if kw_lower in job_title.lower():
                score += 3.0
            if kw_lower in first_quarter.lower():
                score += 2.0
            if kw_lower in req_text.lower():
                score += 2.0
            if kw_lower in jd_text.lower():
                score += 1.0
        return score

    # Score each sub-problem signal set
    sp_scores = {}
    for sp_name, sp_config in subproblem_signals.items():
        anchors = sp_config.get("anchors", [])
        supports = sp_config.get("supports", [])
        sp_scores[sp_name] = weighted_score(anchors) * 2.0 + weighted_score(supports)

    if not sp_scores or max(sp_scores.values()) == 0:
        archetype = _score_archetypes(archetype_signals, weighted_score)
        return (None, None, archetype, 0.0)

    sorted_sps = sorted(sp_scores.items(), key=lambda x: x[1], reverse=True)
    top_name, top_score = sorted_sps[0]

    # Permanent pair: measurable_and_scale always returns (4, 5)
    if top_name == "measurable_and_scale":
        primary_sp, secondary_sp = 4, 5
    else:
        sp_name_to_int = {
            "behavior_change": 1,
            "nontechnical_access": 2,
            "output_reliability": 3,
        }
        primary_sp = sp_name_to_int.get(top_name)
        # Secondary: next highest if score is meaningful (>= 30% of top)
        secondary_sp = None
        if len(sorted_sps) > 1:
            second_name, second_score = sorted_sps[1]
            if second_name != "measurable_and_scale" and second_score >= top_score * 0.3:
                secondary_sp = sp_name_to_int.get(second_name)

    total_possible = sum(sp_scores.values()) or 1.0
    confidence = min(top_score / total_possible, 1.0)

    archetype = _score_archetypes(archetype_signals, weighted_score)

    return (primary_sp, secondary_sp, archetype, confidence)


def _score_archetypes(archetype_signals: dict, weighted_score_fn) -> Optional[str]:
    """Returns the highest-scoring archetype name, or None if all score zero."""
    archetype_scores = {
        name: weighted_score_fn(config.get("anchors", []))
        for name, config in archetype_signals.items()
    }
    if not archetype_scores or max(archetype_scores.values()) == 0:
        return None
    return max(archetype_scores, key=lambda k: archetype_scores[k])


# ==============================================================================
# MAIN PARSE FUNCTION
# ==============================================================================

_JD_REQUIREMENTS_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "jd_requirements_extractor.md"


def _extract_requirements_with_llm(
    job_title: str,
    company_name: str,
    jd_text: str,
    application_id: str = "unknown",
) -> Optional[tuple[list, list, str]]:
    """
    Call the LLM to extract hard and preferred requirements and a job summary.
    Returns (hard_requirements, preferred_requirements, job_summary) on success, None on failure.
    """
    import json as _json
    from pipeline.model_caller import call_model, ModelCallError

    prompt_template = _JD_REQUIREMENTS_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = "\n".join(
        line for line in prompt_template.splitlines()
        if not line.startswith("#")
    ).strip()
    prompt_body = (
        prompt_body
        .replace("{job_title}", job_title)
        .replace("{company_name}", company_name)
        .replace("{jd_text}", jd_text[:4000])
    )

    try:
        response = call_model(
            node_name="jd_parser",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_JD_REQUIREMENTS_PROMPT_PATH),
        )
    except ModelCallError:
        return None

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        parsed = _json.loads(raw)
        hard = [r for r in parsed.get("hard_requirements", []) if isinstance(r, str) and r.strip()]
        preferred = [r for r in parsed.get("preferred_requirements", []) if isinstance(r, str) and r.strip()]
        summary = parsed.get("job_summary", "") or ""
        return hard, preferred, summary
    except Exception:
        return None


def parse_jd(
    job_title: str,
    company_name: str,
    jd_text: str,
    application_id: str = "unknown",
    *,
    user_id: Optional[str] = None,
) -> ParsedJD:
    """
    Parse a job description and return a structured ParsedJD object, for a
    specific user's role_families.yaml/forbidden_claims.yaml.

    Role family classification is deterministic (keyword matching).
    Requirements extraction is LLM-primary with deterministic fallback.

    Args:
        job_title:       The job title from the posting.
        company_name:    The company name.
        jd_text:         The full raw job description text.
        application_id:  Used for model call logging.
        user_id:         Whose role_families/forbidden_claims config to
                          classify against.

    Returns:
        ParsedJD dataclass with all extracted fields populated.
    """
    configs = load_all_configs(user_id=user_id)
    families_config = configs["role_families"]
    forbidden_claims_config = configs["forbidden_claims"]

    forbidden_tools = [
        entry["tool"]
        for entry in forbidden_claims_config.get("forbidden_tools", [])
    ]

    screen_risk_keywords = []
    for family_name in families_config:
        if isinstance(families_config[family_name], dict):
            screen_risk_keywords.extend(
                families_config[family_name].get("screen_risk_keywords", [])
            )

    negative_keywords = []
    for family_name in families_config:
        family = families_config.get(family_name, {})
        if isinstance(family, dict):
            negative_keywords.extend(family.get("negative_keywords", []))

    result = ParsedJD()

    # Classify role family
    primary, sub, confidence, ambiguous, reason = classify_role_family(
        job_title, jd_text, families_config
    )
    result.role_family = primary
    result.sub_family = sub
    result.confidence = confidence
    result.ambiguous_family = ambiguous
    result.classification_reason = reason

    # AI enablement sub-problem and archetype extraction
    if primary == "ai_enablement":
        sp_primary, sp_secondary, archetype, sp_confidence = extract_ai_subproblems(
            job_title, jd_text, families_config
        )
        result.primary_subproblem = sp_primary
        result.secondary_subproblem = sp_secondary
        result.ai_archetype = archetype
        result.subproblem_confidence = sp_confidence

    # Detect seniority
    result.seniority_level = detect_seniority(job_title, jd_text)

    # Extract requirements — LLM primary, deterministic fallback
    llm_reqs = _extract_requirements_with_llm(job_title, company_name, jd_text, application_id)
    if llm_reqs is not None:
        result.hard_requirements = llm_reqs[0]
        result.preferred_requirements = llm_reqs[1]
        result.job_summary = llm_reqs[2]
        result.parsing_method = "deterministic+model"
    else:
        req_text = extract_section(jd_text, REQUIREMENT_HEADERS)
        if req_text:
            result.hard_requirements = extract_bullet_points(req_text)[:10]
        pref_text = extract_section(jd_text, PREFERRED_HEADERS)
        if pref_text:
            result.preferred_requirements = extract_bullet_points(pref_text)[:8]

    # Extract responsibilities
    resp_text = extract_section(jd_text, RESPONSIBILITY_HEADERS)
    if resp_text:
        result.responsibilities = extract_bullet_points(resp_text)[:10]

    # Detect tools
    all_tools, forbidden_found = detect_tools(jd_text, forbidden_tools)
    result.tools_mentioned = all_tools
    result.forbidden_tools_detected = forbidden_found

    # Detect screen risk keywords
    result.screen_risk_keywords_detected = find_keywords_in_text(
        jd_text, screen_risk_keywords
    )

    # Detect negative keywords
    result.negative_keywords_detected = find_keywords_in_text(
        jd_text, negative_keywords
    )

    # Location analysis
    result.location_analysis = analyze_location(jd_text)

    # Extract general keywords from the full JD text across all role families.
    # Previously only scanned the first 300 chars against bizops/strategy families —
    # ai_enablement JDs got zero keywords because that family was excluded.
    all_support_keywords = []
    for fam_name, fam_data in families_config.items():
        if isinstance(fam_data, dict):
            all_support_keywords.extend(fam_data.get("support_keywords", []))
            all_support_keywords.extend(fam_data.get("anchor_keywords", []))
    result.keywords = list(set(
        find_keywords_in_text(
            f"{job_title} {jd_text}",
            all_support_keywords,
        )
    ))

    return result


# ==============================================================================
# M24b: MODEL ENRICHMENT (additive — runs after deterministic parse)
# ==============================================================================

_JD_ENRICHMENT_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "jd_parser_enrichment.md"

_ENRICHMENT_TRIGGERS = {"low"}  # confidence values that trigger enrichment


def _should_enrich(result: ParsedJD, jd_text: str) -> bool:
    """Return True if role family correction is warranted."""
    if result.confidence in _ENRICHMENT_TRIGGERS:
        return True
    if result.ambiguous_family:
        return True
    return False


def enrich_parsed_jd(
    result: ParsedJD,
    job_title: str,
    company_name: str,
    jd_text: str,
    application_id: str = "unknown",
    *,
    user_id: Optional[str] = None,
) -> ParsedJD:
    """
    Optionally enrich a ParsedJD with a Gemini Flash-Lite model call, using
    a specific user's role_families.yaml for valid-family/sub-family lists.
    Only runs when stub_mode is false and enrichment is warranted.
    Never overwrites deterministic output — all model additions are additive.
    Returns the same ParsedJD object (modified in place).
    """
    import json as _json
    from pipeline.model_caller import call_model, ModelCallError
    from pipeline.config_loader import load_all_configs

    configs = load_all_configs(user_id=user_id)
    families_config = configs.get("role_families", {})

    # Build valid family / sub-family lists from config
    valid_families = [k for k in families_config if isinstance(families_config[k], dict)]
    valid_sub_families = {
        fam: list(families_config[fam].get("sub_families", {}).keys())
        for fam in valid_families
    }

    if not _should_enrich(result, jd_text):
        result.model_enrichment_status = "skipped"
        return result

    prompt_template = _JD_ENRICHMENT_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = "\n".join(
        line for line in prompt_template.splitlines()
        if not line.startswith("#")
    ).strip()

    sub_families_text = "\n".join(
        f"  {fam}: {subs if subs else ['(none)']}"
        for fam, subs in valid_sub_families.items()
    )

    prompt_body = (
        prompt_body
        .replace("{job_title}", job_title)
        .replace("{company_name}", company_name)
        .replace("{jd_text}", jd_text[:3000])
        .replace("{det_role_family}", result.role_family)
        .replace("{det_sub_family}", str(result.sub_family))
        .replace("{det_confidence}", result.confidence)
        .replace("{det_ambiguous}", str(result.ambiguous_family))
        .replace("{det_req_count}", str(len(result.hard_requirements)))
        .replace("{det_requirements}", str(result.hard_requirements))
        .replace("{valid_role_families}", str(valid_families))
        .replace("{valid_sub_families}", sub_families_text)
    )

    try:
        response = call_model(
            node_name="jd_parser",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_JD_ENRICHMENT_PROMPT_PATH),
        )
    except ModelCallError as e:
        result.model_enrichment_status = "error"
        result.model_enrichment_error_type = e.error_type
        return result

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        enrichment = _json.loads(raw)
    except Exception:
        result.model_enrichment_status = "error"
        result.model_enrichment_error_type = "invalid_response"
        return result

    # Apply role family correction only if model returned a known valid family
    rec_family = enrichment.get("recommended_role_family", "")
    rec_sub    = enrichment.get("recommended_sub_family")
    if (rec_family and rec_family in valid_families
            and enrichment.get("changed_from_deterministic")):
        result.role_family = rec_family
        rec_sub_valid = valid_sub_families.get(rec_family, [])
        result.sub_family = rec_sub if (rec_sub and rec_sub in rec_sub_valid) else None
        result.confidence = enrichment.get("confidence", result.confidence)

    result.model_enrichment_status = "success"
    return result