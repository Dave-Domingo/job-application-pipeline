# pipeline/custom_question_writer.py
# Milestone 19: Custom answer brief generator.
# Produces structured answer briefs (not prose) for each employer custom question.
# V2 (Claude Sonnet) uses each brief to write the actual answer.
#
# Design principle: prompt-first. The question governs the answer logic.
# The career bridge/spine system is supporting material used only when the
# question asks about motivation, background, transition, or role fit.
# For competency/scenario/project questions, the best proof story answers first.

from dataclasses import dataclass, asdict
from typing import Optional
from pipeline.inventory import (
    get_cover_letter_stories,
    get_role_family_positioning,
    get_positioning_thesis,
    get_chapters,
)

# ==============================================================================
# QUESTION TYPES
# ==============================================================================

QUESTION_TYPES = {
    "company_motivation",
    "role_motivation",
    "career_transition",
    "relevant_experience",
    "project_example",
    "competency",
    "scenario",
    "values",
    "tools_or_domain_gap",
    "anything_else",
    "other",
}

# Types where the career bridge is appropriate
BRIDGE_TYPES = {"company_motivation", "role_motivation", "career_transition", "anything_else"}

# Types that always require manual review
ALWAYS_MANUAL_REVIEW = {"other"}

# Types with overclaiming risk that need explicit gap-handling
GAP_RISK_TYPES = {"tools_or_domain_gap", "relevant_experience"}

# ==============================================================================
# KEYWORD CLASSIFIER
# Maps question text keywords → question type + confidence
# ==============================================================================

KEYWORD_MAP = [
    # company_motivation — must come before role_motivation to avoid collision
    (
        "company_motivation",
        ["why this company", "why us", "why acme", "why our company", "why join",
         "what draws you to", "what attracted you", "interest in our company",
         "interest in us", "know about our company", "know about us",
         "why do you want to work here", "why do you want to work at"],
    ),
    # role_motivation
    (
        "role_motivation",
        ["why this role", "why this position", "why this opportunity",
         "why are you interested in this role", "why are you applying",
         "what about this role", "what excites you about this role",
         "what interests you about", "why do you want this job"],
    ),
    # career_transition
    (
        "career_transition",
        ["tell us about yourself", "walk us through your background",
         "walk us through your career", "describe your career", "career path",
         "career journey", "background and experience", "your story",
         "how did you get here", "your background", "led you here",
         "transition", "pivot", "switching from", "moving from"],
    ),
    # competency
    (
        "competency",
        ["describe a time", "tell us about a time", "give an example",
         "share an example", "how have you", "have you ever",
         "led through", "managed through", "navigated", "dealt with",
         "handled", "prioritized", "ambiguity", "under pressure",
         "conflict", "without authority", "cross-functional",
         "stakeholder", "feedback", "failure", "mistake", "learned"],
    ),
    # project_example
    (
        "project_example",
        ["tell us about a project", "describe a project", "walk us through a project",
         "most proud of", "significant project", "built", "launched",
         "implemented", "shipped", "delivered"],
    ),
    # scenario
    (
        "scenario",
        ["how would you", "how would you approach", "what would you do",
         "imagine you", "suppose you", "if you were", "hypothetically",
         "walk me through how you would", "what is your approach to"],
    ),
    # values
    (
        "values",
        ["work style", "work environment", "what matters to you",
         "what do you value", "management style", "how do you work",
         "how do you like to be managed", "collaboration style",
         "what motivates you", "what energizes you", "culture fit",
         "values", "principles"],
    ),
    # tools_or_domain_gap
    (
        "tools_or_domain_gap",
        ["do you have experience with", "have you used", "proficiency in",
         "familiarity with the tool", "do you know how to use",
         "salesforce", "sql", "python", "excel", "tableau", "jira",
         "hubspot", "notion", "asana", "looker", "powerbi", "power bi",
         "healthcare", "clinical", "hipaa", "regulated industry",
         "saas", "fintech", "edtech", "specific tool", "crm tool"],
    ),
    # relevant_experience
    (
        "relevant_experience",
        ["relevant experience", "experience in", "background in",
         "have you worked in", "prior experience", "years of experience",
         "expertise in", "knowledge of", "familiarity with the industry"],
    ),
    # anything_else
    (
        "anything_else",
        ["anything else", "anything you would like to share",
         "anything you want us to know", "additional information",
         "is there anything", "what else", "other information",
         "final thoughts", "closing thoughts"],
    ),
]


def _classify_question(question_text: str) -> tuple[str, str, list[str]]:
    """
    Returns (question_type, confidence, matched_keywords).
    confidence: "high" | "medium" | "low"
    """
    text_lower = question_text.lower()
    matches = []

    for qtype, keywords in KEYWORD_MAP:
        hits = [kw for kw in keywords if kw in text_lower]
        if hits:
            matches.append((qtype, hits))

    if not matches:
        return "other", "low", []

    if len(matches) == 1:
        qtype, hits = matches[0]
        confidence = "high" if len(hits) >= 2 else "medium"
        return qtype, confidence, hits

    # Multiple type matches — take highest hit count, flag medium confidence
    matches.sort(key=lambda x: len(x[1]), reverse=True)
    qtype, hits = matches[0]
    return qtype, "medium", hits


# ==============================================================================
# QUESTION NORMALIZER
# ==============================================================================

def _normalize_question(raw: str | dict) -> dict:
    if isinstance(raw, dict):
        return {
            "question_text":    raw.get("question_text", ""),
            "character_limit":  raw.get("character_limit"),
            "word_limit":       raw.get("word_limit"),
            "required":         raw.get("required", True),
            "field_label":      raw.get("field_label"),
            "notes":            raw.get("notes"),
        }
    return {
        "question_text":   str(raw),
        "character_limit": None,
        "word_limit":      None,
        "required":        True,
        "field_label":     None,
        "notes":           None,
    }


# ==============================================================================
# LENGTH CONSTRAINTS
# ==============================================================================

def _build_length_constraints(normalized: dict, question_type: str) -> dict:
    char_limit = normalized.get("character_limit")
    word_limit = normalized.get("word_limit")

    if char_limit:
        limit_type = "character"
        max_value = char_limit
        limit_known = True
    elif word_limit:
        limit_type = "word"
        max_value = word_limit
        limit_known = True
    else:
        limit_type = "unknown"
        max_value = None
        limit_known = False

    tiers = {
        "company_motivation":  ["short", "standard"],
        "role_motivation":     ["short", "standard"],
        "career_transition":   ["standard", "long"],
        "relevant_experience": ["short", "standard"],
        "project_example":     ["standard", "long"],
        "competency":          ["standard", "long"],
        "scenario":            ["short", "standard"],
        "values":              ["micro", "short"],
        "tools_or_domain_gap": ["micro", "short"],
        "anything_else":       ["short", "standard"],
        "other":               ["short", "standard"],
    }

    return {
        "limit_known":        limit_known,
        "limit_type":         limit_type,
        "max_value":          max_value,
        "recommended_tiers":  tiers.get(question_type, ["short", "standard"]),
    }


# ==============================================================================
# ANSWER STRATEGY
# Prompt-first: each type has a distinct governing logic.
# ==============================================================================

ANSWER_STRATEGIES = {
    "company_motivation": (
        "Open with a specific, concrete reason this company is interesting — "
        "not generic enthusiasm. Then connect the company's work to the thesis "
        "(what value you bring). Use the career bridge only if it strengthens the "
        "company-fit argument. Do not make this about your career pivot."
    ),
    "role_motivation": (
        "State exactly what about this role aligns with your operating identity. "
        "Lead with the work, not enthusiasm. Connect to role-family thesis. "
        "Use the bridge only if the role explicitly requires explaining the transition."
    ),
    "career_transition": (
        "Identify which of the candidate's own real chapters form a relevant "
        "through-line for this specific question, and build one connected "
        "narrative bridging them — do not marginalize any of them as a lesser "
        "identity or a side project. If the candidate's real background is "
        "entirely within one continuous domain, state that direct continuity "
        "instead of manufacturing a transition that doesn't exist."
    ),
    "relevant_experience": (
        "Answer the specific experience question directly. Lead with the most relevant "
        "fact or story. Do not explain your whole career. If domain experience is limited, "
        "acknowledge it briefly, pivot to transferable proof, and do not overclaim."
    ),
    "project_example": (
        "Choose the strongest proof story for this prompt. Structure: context → "
        "what you built or did → specific outcome. Do not open with 'I was tasked with.' "
        "Lead with action."
    ),
    "competency": (
        "Answer the exact competency prompt with the best matching story. "
        "Structure: situation → your specific action → result. Do not open with "
        "background context or career explanation. The career bridge is not appropriate here."
    ),
    "scenario": (
        "Demonstrate your operating framework, not your career history. "
        "Structure: how you would frame the problem → key decision points → "
        "how you would execute. Ground in real experience where possible."
    ),
    "values": (
        "State your operating identity directly, grounded in your own real "
        "experience below. Pick specific behavioral patterns your background "
        "actually shows — not generic value words. Avoid abstract values "
        "language ('I value integrity'). Show the behavior, not the label."
    ),
    "tools_or_domain_gap": (
        "If you have direct experience, state it specifically. "
        "If you have partial or transferable experience, say so honestly and show "
        "how you ramp fast. Do not claim tools or domains not verified in inventory. "
        "Treat this as a gap question even if framed positively."
    ),
    "anything_else": (
        "Use the career bridge if the brief is not already included. Otherwise, "
        "use this as a closing thesis statement: what you uniquely bring, stated "
        "once clearly. Do not repeat what was said elsewhere."
    ),
    "other": (
        "Question could not be classified with high confidence. Manual review required. "
        "Provide key points and let V2 draft with caution."
    ),
}


def _build_answer_strategy(question_type: str, *, user_id: str | None = None) -> str:
    """
    ANSWER_STRATEGIES' base text is fully generic and self-sufficient on its
    own — required, since most real accounts (including the second user's, real and
    self-serve-built) have no `positioning` field at all; it's Joe-specific
    legacy content Stage 2's self-serve chat was never built to produce.
    Real per-user data (chapters, positioning thesis) is appended as an
    optional grounding hint only when it actually exists, never substituted
    in as a requirement.
    """
    base = ANSWER_STRATEGIES.get(question_type, ANSWER_STRATEGIES["other"])

    if question_type == "career_transition":
        labels = [c.get("label", "") for c in get_chapters(user_id=user_id) if c.get("label")]
        if labels:
            base += f" This candidate's real chapters: {', '.join(labels)}."
    elif question_type == "values":
        thesis = get_positioning_thesis(user_id=user_id).get("primary_thesis", "").strip()
        if thesis:
            base += f" This candidate's own stated positioning, if it helps: {thesis}"

    return base


# ==============================================================================
# STORY SELECTION
# ==============================================================================

QUESTION_TYPE_STORY_TAGS = {
    "company_motivation":  [],
    "role_motivation":     [],
    "career_transition":   ["Cross-functional alignment", "Ambiguity", "Mission execution",
                            "Business operations", "Strategy and operations"],
    "relevant_experience": ["Business operations", "Workflow automation", "KPI visibility",
                            "Financial analysis", "Growth operations"],
    "project_example":     ["Startup operator roles", "Workflow automation", "Financial analysis",
                            "Operating model design"],
    "competency":          ["Cross-functional alignment", "Stakeholder management",
                            "Ambiguity", "Mission execution", "International operations"],
    "scenario":            ["Ambiguity", "Operating model design", "Mission execution"],
    "values":              [],
    "tools_or_domain_gap": [],
    "anything_else":       ["Cross-functional alignment", "Business operations"],
    "other":               [],
}


def _select_stories_for_question(
    question_type: str, question_text: str, *, user_id: str | None = None
) -> list[dict]:
    stories = get_cover_letter_stories(user_id=user_id)
    target_tags = [t.lower() for t in QUESTION_TYPE_STORY_TAGS.get(question_type, [])]

    if not target_tags:
        return []

    # Also scan question text for domain hints
    text_lower = question_text.lower()
    extra_tags = []
    if "international" in text_lower or "cross-border" in text_lower:
        extra_tags.append("international operations")
    if "franchise" in text_lower or "business" in text_lower or "revenue" in text_lower:
        extra_tags.append("growth operations")
    all_tags = target_tags + extra_tags

    scored = []
    for story in stories:
        best_use = [b.lower() for b in story.get("best_use", [])]
        overlap = len(set(all_tags) & set(best_use))
        if overlap > 0:
            scored.append((overlap, story))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [s for _, s in scored[:2]]


# ==============================================================================
# RISK CONTROLS + CLAIMS
# ==============================================================================

BASE_RISK_CONTROLS = [
    "Do not use em dashes",
    "Do not open with 'I am writing to express my interest' or similar filler",
    "Do not overclaim tools or domains not verified in inventory",
    "Do not repeat the same story used in the cover letter if avoidable",
]

TYPE_RISK_CONTROLS = {
    "tools_or_domain_gap": [
        "Never claim direct expertise with a tool or domain unless it appears in master_inventory.yaml",
        "Acknowledge gaps honestly; pivot to learning speed or transferable evidence",
        "Do not hedge excessively — one clear honest statement is better than three qualifiers",
    ],
    "relevant_experience": [
        "Do not imply domain depth that isn't in the inventory",
        "Lead with what is true, then bridge to the role",
    ],
    "career_transition": [
        "Do not marginalize any of the candidate's own real chapters as a lesser identity or a side project",
        "Do not manufacture a transition for a candidate whose real background is one continuous domain",
    ],
    "competency": [
        "Answer the specific prompt — do not redirect to career story",
        "Lead with action, not context",
    ],
    "values": [
        "Do not use abstract values labels without behavioral evidence",
        "Avoid culture-fit clichés ('team player', 'results-oriented')",
    ],
}


def _build_risk_controls(question_type: str, selected_stories: list) -> list:
    controls = list(BASE_RISK_CONTROLS)
    controls.extend(TYPE_RISK_CONTROLS.get(question_type, []))
    return controls


def _build_approved_claims(selected_stories: list) -> list:
    claims = []
    for s in selected_stories:
        story_id = s.get("id", "")
        if story_id == "cl_story_international_ops":
            claims.extend([
                "Designed and ran cross-functional operating framework across international sites",
                "Aligned corporate, regional, and local stakeholders across multiple time zones",
                "Turned senior intent into field-level execution",
            ])
        elif story_id == "cl_story_franchise_ops_infrastructure":
            claims.extend([
                "Built financial models, performance tracking, and lead workflows for a franchise business",
                "Used AI-assisted tools to centralize four lead sources",
                "Meaningful year-over-year revenue growth",
                "Measurable operating margin improvement",
                "A significant reduction in monthly operating load",
            ])
    return claims


def _build_claims_to_avoid(question_type: str) -> list:
    avoids = [
        "Any tool not listed in master_inventory.yaml",
        "Direct healthcare, legal, or financial domain expertise unless verified",
        "Inflated titles or corporate pedigree not in inventory",
    ]
    if question_type == "tools_or_domain_gap":
        avoids.append("Claiming proficiency with the specific tool if not in inventory")
    return avoids


# ==============================================================================
# READINESS GATING
# ==============================================================================

def _assess_readiness(
    question_type: str,
    confidence: str,
    company_name: str,
    has_company_input: bool,
) -> tuple[bool, bool, list]:
    """Returns (ready_for_v2_write, manual_review_required, readiness_blockers)."""
    blockers = []
    manual = False

    if confidence == "low" or question_type in ALWAYS_MANUAL_REVIEW:
        manual = True

    if question_type in ("company_motivation", "role_motivation") and not has_company_input:
        blockers.append(
            f"'{question_type}' question about {company_name} requires company-specific "
            "input. Add context to the application record before V2 write."
        )

    if question_type == "tools_or_domain_gap":
        blockers.append(
            "tools_or_domain_gap question detected. V2 must not overclaim. "
            "Verify all tool/domain claims against master_inventory.yaml before writing."
        )

    ready = len(blockers) == 0
    return ready, manual, blockers


# ==============================================================================
# DATACLASS
# ==============================================================================

@dataclass
class AnswerBrief:
    question_index: int
    question_text: str
    normalized_question: dict

    question_type: str
    classification_confidence: str
    matched_keywords: list
    manual_review_required: bool

    answer_strategy: str
    use_career_bridge: bool
    recommended_spine: Optional[str]

    selected_story_ids: list
    source_fact_ids: list
    approved_claims: list
    claims_to_avoid: list

    key_points: list
    risk_controls: list
    length_constraints: dict

    ready_for_v2_write: bool
    readiness_blockers: list
    artifact_label: str = "custom_answer_brief_v1"

    def to_dict(self) -> dict:
        return asdict(self)


# ==============================================================================
# KEY POINTS BUILDER
# ==============================================================================

def _build_key_points(
    question_type: str,
    question_text: str,
    selected_stories: list,
    role_family: Optional[str],
    *,
    user_id: str | None = None,
) -> list:
    """
    Build concrete bullet inputs V2 will expand into prose.

    career_transition/values/anything_else were previously hardcoded to
    Joe's own logistics→franchise-ops chapters and self-description — worse
    than a bad instruction, since these are meant to be near-literal
    content the model expands, not just guidance. Now built from this
    user's own real chapters/positioning, with a generic fallback (not a
    Joe-specific one) when that data doesn't exist — most real accounts,
    including the second user's, have no `positioning` field at all.
    """
    points = []

    if question_type == "career_transition":
        chapters = get_chapters(user_id=user_id)
        labels = [c.get("label", "") for c in chapters if c.get("label")]
        if len(labels) >= 2:
            points = [f"Chapter: {label}" for label in labels]
            points.append(
                "Identify the real throughline connecting these chapters for this "
                "specific question — do not marginalize any of them."
            )
        elif len(labels) == 1:
            points = [
                f"Single continuous chapter: {labels[0]} — state direct continuity, "
                "not a manufactured transition."
            ]
        else:
            points = ["No chapter data available — draw directly from the candidate's real experience below."]
    elif question_type in ("company_motivation", "role_motivation"):
        positioning = get_role_family_positioning(role_family, user_id=user_id) if role_family else None
        if positioning:
            points.append(f"Role-family fit: {positioning.get('best_positioning', '')[:120]}")
        points.append("[Company-specific input required — add to application record]")
    elif question_type == "anything_else":
        chapters = get_chapters(user_id=user_id)
        labels = [c.get("label", "") for c in chapters if c.get("label")]
        if len(labels) >= 2:
            points = [
                "Thesis: find the real, unifying pattern across this candidate's chapters "
                f"({', '.join(labels)}), stated once clearly.",
            ]
        else:
            points = [
                "Thesis: what this candidate uniquely brings, drawn from their real "
                "experience below, stated once clearly.",
            ]
    elif question_type == "values":
        themes = get_positioning_thesis(user_id=user_id).get("recurring_themes", [])
        if themes:
            points = [f"{t.get('theme', '')} — {t.get('use_when', '')}".strip(" —") for t in themes[:4] if t.get("theme")]
        if not points:
            points = [
                "Draw specific behavioral patterns directly from the candidate's real "
                "evidenced experience below — not generic value labels.",
            ]
    elif question_type == "tools_or_domain_gap":
        points = [
            "State what you have or don't have directly",
            "Show learning speed with a concrete example if available",
            "Connect to adjacent experience from inventory",
        ]
    elif selected_stories:
        # For competency/project/scenario — surface the story evidence
        for s in selected_stories:
            points.append(f"Story: {s.get('title')} — {s.get('mechanism', '').strip()[:100]}")
            if s.get("impact"):
                points.append(f"Impact: {s.get('impact', '').strip()[:100]}")
    else:
        points.append("[No matched stories — V2 should draw on resume bullets for this question]")

    return points


# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

def generate_custom_answer_briefs(
    application_id: str,
    company_name: str,
    job_title: str,
    custom_questions: list,
    role_family: Optional[str] = None,
    has_company_input: bool = False,
    *,
    user_id: str | None = None,
) -> list[AnswerBrief]:
    """
    Generate one AnswerBrief per custom question.
    Returns an empty list if custom_questions is empty.
    """
    if not custom_questions:
        return []

    briefs = []

    for idx, raw_question in enumerate(custom_questions):
        normalized = _normalize_question(raw_question)
        question_text = normalized["question_text"]

        qtype, confidence, matched_kw = _classify_question(question_text)

        use_bridge = qtype in BRIDGE_TYPES
        spine = "hybrid_default" if use_bridge else None

        selected_stories = _select_stories_for_question(qtype, question_text, user_id=user_id)
        story_ids = [s.get("id") for s in selected_stories]
        approved_claims = _build_approved_claims(selected_stories)
        claims_to_avoid = _build_claims_to_avoid(qtype)
        risk_controls = _build_risk_controls(qtype, selected_stories)

        length_constraints = _build_length_constraints(normalized, qtype)
        answer_strategy = _build_answer_strategy(qtype, user_id=user_id)
        key_points = _build_key_points(qtype, question_text, selected_stories, role_family, user_id=user_id)

        ready, manual, blockers = _assess_readiness(
            qtype, confidence, company_name, has_company_input
        )

        briefs.append(AnswerBrief(
            question_index=idx,
            question_text=question_text,
            normalized_question=normalized,
            question_type=qtype,
            classification_confidence=confidence,
            matched_keywords=matched_kw,
            manual_review_required=manual,
            answer_strategy=answer_strategy,
            use_career_bridge=use_bridge,
            recommended_spine=spine,
            selected_story_ids=story_ids,
            source_fact_ids=[],
            approved_claims=approved_claims,
            claims_to_avoid=claims_to_avoid,
            key_points=key_points,
            risk_controls=risk_controls,
            length_constraints=length_constraints,
            ready_for_v2_write=ready,
            readiness_blockers=blockers,
        ))

    return briefs


# ==============================================================================
# SAMPLE QUESTIONS FOR TESTING
# One representative question per type.
# ==============================================================================

SAMPLE_QUESTIONS = [
    "Why do you want to work at our company specifically?",
    "Why are you interested in this role?",
    "Walk us through your career background and how it led you here.",
    "Describe your experience with business operations or process improvement.",
    "Tell us about a project you're particularly proud of.",
    "Describe a time you had to lead through significant ambiguity.",
    "How would you approach building an operating cadence for a new team?",
    "What does your ideal work environment look like?",
    "Do you have experience with Salesforce or similar CRM tools?",
    "Is there anything else you'd like us to know about your candidacy?",
]
