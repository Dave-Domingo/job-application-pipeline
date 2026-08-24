# pipeline/cover_letter_planning.py
#
# Universal Template A-D selection for cover letter generation
# (internal design notes (not in this public copy) §10, §10.1, §10.2). Runs inside
# plan_cover_letter (pipeline/nodes.py), after retrieval and before
# generation. Supersedes the old bizops spine/proof-plan planner and the
# ai_enablement AIPlanSchema path — see the subspec's §1.1 for why.
#
# Two-tier design, same pattern as cover_letter_validation.py:
#   - Deterministic signals (compute_deterministic_signals): objectively
#     computable from the retrieval package already produced upstream.
#     No model call, no ambiguity.
#   - Narrow LLM classifier (classify_transition_shape): the genuinely
#     judgment-based part — which of 5 fixed labels best describes the
#     transition shape. Constrained output only: a label, a confidence,
#     2-4 reasons, and any blocking gaps. Never prose, never new facts,
#     never overrides branch/role-family routing.

import json

from pipeline.model_caller import call_model, ModelCallError

PLAN_SCHEMA_VERSION = 1

_VALID_LABELS = {
    "direct_match",
    "general_adjacent_transition",
    "domain_practitioner_adjacent_transition",
    "project_led_transition",
    "insufficient_or_unclear",
}

# Required sentence functions per template (subspec §6-9). Checked
# advisory-only against the function map (subspec §17, §19.2) — never a
# generation gate.
_TEMPLATE_FUNCTION_MAP = {
    "direct_match": {
        "template_family": "direct_match",
        "template_variant": None,
        "required_sentence_functions": [
            "application_identity", "fit_thesis", "company_signal",
            "contribution_preview", "proof_context", "action_cluster",
            "impact_sentence", "role_relevance_bridge",
            "contribution_close", "thanks_next_step",
        ],
    },
    "general_adjacent_transition": {
        "template_family": "adjacent_transition",
        "template_variant": "general",
        "required_sentence_functions": [
            "application_identity", "transition_bridge", "company_signal",
            "contribution_preview", "proof_context", "action_cluster",
            "impact_sentence", "role_relevance_bridge",
            "adjacency_acknowledgment", "risk_reducer", "why_now",
            "contribution_close", "thanks_next_step",
        ],
    },
    "domain_practitioner_adjacent_transition": {
        "template_family": "adjacent_transition",
        "template_variant": "domain_practitioner",
        "required_sentence_functions": [
            "application_identity", "transition_bridge", "company_signal",
            "contribution_preview", "proof_context", "action_cluster",
            "impact_sentence", "role_relevance_bridge",
            "secondary_capability_intro", "supporting_example", "risk_reducer",
            "contribution_close", "thanks_next_step",
        ],
    },
    "project_led_transition": {
        "template_family": "project_led_transition",
        "template_variant": None,
        "required_sentence_functions": [
            "problem_hook", "anti_misread_sentence", "build_proof",
            "pivot_thesis", "company_signal", "role_need", "candidate_match",
            "architecture_or_action_proof", "judgment_constraint_proof",
            "user_or_business_value", "role_relevance_bridge",
            "contribution_close", "thanks_next_step",
        ],
    },
}


def compute_deterministic_signals(retrieval: dict, packet, arc_blocks: list = None) -> dict:
    """
    Signals computable without a model call, verified against the actual
    RetrievalPackage schema (pipeline/retriever.py) — see subspec §10.1 for
    what's free vs. what isn't. Does not attempt project_is_primary_proof
    or JD-title overlap; those are folded into the classifier (§10.1).

    arc_blocks (Narrative Arc Synthesis, 2026-08-05, Layer 1 — "selection-
    time competition"): stored narrative arcs, scored via the same
    unmodified score_bullet_relevance() bullets use
    (pipeline/retriever.py's RetrievalPackage.arc_blocks), passed as an
    explicit parameter rather than pre-merged into selected_blocks so
    arc-vs-bullet provenance stays visible in primary_proof_block_id.
    Competes for primary_proof_block on equal footing with resume
    blocks — if an arc's combined relevance genuinely wins, it wins
    outright. Defaults to None/[] so any caller that hasn't been updated
    to pass it degrades to exactly today's behavior, zero risk.
    """
    chapter_distribution = retrieval.get("chapter_distribution", {}) or {}
    selected_blocks = retrieval.get("selected_resume_blocks", []) or []
    candidates = list(selected_blocks) + list(arc_blocks or [])

    dominant_chapter = None
    dominant_count = -1
    for ch_id, info in chapter_distribution.items():
        if info.get("suppressed"):
            continue
        if info.get("count", 0) > dominant_count:
            dominant_count = info["count"]
            dominant_chapter = ch_id

    primary_block = None
    best_score = -1.0
    for b in candidates:
        if b.get("is_primary") and b.get("adjusted_score", 0) > best_score:
            best_score = b["adjusted_score"]
            primary_block = b

    evidence_tier = "tier_3_qualitative_or_weaker"
    if primary_block and primary_block.get("metrics_used"):
        evidence_tier = "tier_1_or_2_quantified"

    return {
        "dominant_chapter": dominant_chapter,
        "dominant_chapter_block_count": dominant_count,
        "primary_proof_block_id": primary_block.get("block_id") if primary_block else None,
        "primary_proof_block_score": best_score if primary_block else None,
        "primary_proof_block_is_arc": bool(primary_block) and primary_block in (arc_blocks or []),
        "evidence_tier": evidence_tier,
        "known_gaps": retrieval.get("known_gaps", []) or [],
        "role_family_used": retrieval.get("role_family_used", ""),
        "fallback_weights_used": retrieval.get("fallback_weights_used", False),
    }


_TEMPLATE_CLASSIFIER_PROMPT = """\
You are classifying the rhetorical shape of a cover letter before it gets
written — you are not writing any part of the letter, only choosing which
of five fixed labels best fits this candidate/role combination based on
the evidence actually retrieved for them.

Job title: {job_title}
Company: {company_name}
JD problem statement: {jd_problem_statement}
JD requirements: {parsed_jd_requirements}

Retrieved evidence blocks (this candidate's actual, verified material,
ranked by relevance — read the bullet text itself, not just which resume
chapter it came from):
{retrieved_blocks}

Known gaps for this JD: {known_gaps}
Dominant evidence chapter: {dominant_chapter}
Evidence tier: {evidence_tier}

Choose exactly one label:
- direct_match: candidate has held this exact role/function before; their
  strongest evidence is a direct continuation, not a transition.
- general_adjacent_transition: candidate is moving into an adjacent
  function; their strongest evidence is transferable prior-role
  experience, not a specific project or deep domain-practitioner history
  in the target role's own domain.
- domain_practitioner_adjacent_transition: candidate has deep hands-on
  experience *inside* the domain the target role serves (not just an
  adjacent skill), and the target role supports/implements/trains/
  documents/coordinates/improves systems for that same domain. Their
  credibility comes specifically from having operated inside that
  environment, not from generic transferable skill. This is a specific
  subtype of general_adjacent_transition — choose this over that label
  only when the domain-practitioner shape is the primary reason they are
  credible, not merely one of several transferable strengths.
- project_led_transition: the candidate's strongest available evidence is
  a specific project, build, or self-directed proof-of-work, not prior
  employment in the field.
- insufficient_or_unclear: the retrieved evidence does not clearly
  support any of the above with reasonable confidence.

Respond with JSON only, no markdown fences, no explanation outside the JSON:
{{
  "label": "one of the five labels above",
  "confidence": "low | medium | high",
  "reasons": ["2-4 short reasons citing the retrieved evidence above"],
  "blocking_gaps": ["only if label is insufficient_or_unclear — what's missing"]
}}

Do not invent facts not present in the retrieved evidence. Do not propose
new templates, phrasing, or draft content — this is a classification task
only.
"""


def classify_transition_shape(packet, retrieval: dict, signals: dict, brief) -> dict:
    """
    Narrow, fixed-label classification call (subspec §10.1). Separate from
    generation — this only decides structure, never writes prose. Falls
    back to insufficient_or_unclear (not a crash, not a silent default) if
    the model call fails, matching the non-invention discipline used
    everywhere else in this pipeline.
    """
    selected_blocks = retrieval.get("selected_resume_blocks", []) or []
    block_summaries = [
        {
            "block_id": b.get("block_id"),
            "title": b.get("title"),
            "bullet": b.get("bullet"),
            "section": b.get("section"),
            "adjusted_score": b.get("adjusted_score"),
        }
        for b in selected_blocks
    ]

    jd_problem_statement = getattr(brief, "jd_problem_statement", "") or ""
    parsed_jd_requirements = getattr(brief, "parsed_jd_requirements", {}) or {}

    prompt = _TEMPLATE_CLASSIFIER_PROMPT.format(
        job_title=packet.job_title or "",
        company_name=packet.company_name or "",
        jd_problem_statement=jd_problem_statement,
        parsed_jd_requirements=json.dumps(parsed_jd_requirements),
        retrieved_blocks=json.dumps(block_summaries, indent=2),
        known_gaps=json.dumps(signals.get("known_gaps", [])),
        dominant_chapter=signals.get("dominant_chapter") or "none",
        evidence_tier=signals.get("evidence_tier", ""),
    )

    try:
        response = call_model(
            node_name="cover_letter_template_classifier",
            messages=[{"role": "user", "content": prompt}],
            application_id=packet.application_id,
            temperature_override=0.0,
        )
        raw = response.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
        result = json.loads(raw)
        if result.get("label") not in _VALID_LABELS:
            result = {
                "label": "insufficient_or_unclear",
                "confidence": "low",
                "reasons": [],
                "blocking_gaps": [f"classifier returned unrecognized label: {result.get('label')!r}"],
            }
        result["classifier_ran"] = True
        return result
    except (ModelCallError, Exception) as e:
        return {
            "label": "insufficient_or_unclear",
            "confidence": "low",
            "reasons": [],
            "blocking_gaps": [f"classifier call failed: {e}"],
            "classifier_ran": False,
            "classifier_error": str(e),
        }


def assemble_cover_letter_plan(signals: dict, classification: dict) -> dict:
    """Assemble the final cover_letter_plan dict (subspec §10.2's yaml shape)."""
    label = classification.get("label", "insufficient_or_unclear")
    template_info = _TEMPLATE_FUNCTION_MAP.get(label)

    manual_input_required = template_info is None
    manual_input_reason = None
    if manual_input_required:
        gaps = classification.get("blocking_gaps") or ["classifier returned no usable label"]
        manual_input_reason = "Template selection ambiguous or insufficient: " + "; ".join(gaps)

    return {
        "plan_schema_version": PLAN_SCHEMA_VERSION,
        "template_selected": label,
        "template_family": (template_info or {}).get("template_family", ""),
        "template_variant": (template_info or {}).get("template_variant"),
        "selection_confidence": classification.get("confidence", "low"),
        "manual_input_required": manual_input_required,
        "manual_input_reason": manual_input_reason,
        "flags": {
            "evidence_tier": signals.get("evidence_tier"),
            "dominant_chapter": signals.get("dominant_chapter"),
        },
        "proof_strategy": {
            "primary_proof_block": signals.get("primary_proof_block_id"),
            "evidence_tier": signals.get("evidence_tier"),
        },
        "required_sentence_functions": (template_info or {}).get("required_sentence_functions", []),
        "selection_reason": classification.get("reasons", []),
        "planner_warning": None,
        "classifier_ran": classification.get("classifier_ran", False),
        "classifier_error": classification.get("classifier_error"),
    }
