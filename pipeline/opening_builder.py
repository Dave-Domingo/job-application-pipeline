# pipeline/opening_builder.py
# Phase 1 of the cover letter "builder" pattern (vs. single-shot
# generator) — produces opening paragraph candidates for Joe to choose
# from, rather than one Draft 1 he has to fully rewrite if the opening
# doesn't land. Two styles only (B: bridge-led, D: direct-explanation),
# both validated through live comparison testing on 2026-06-27. The
# original three "hook types" are retired — two tested 0/5 and were
# dropped rather than patched (see docs/cover_letter_construction_
# schematic.md §5b history).
#
# Ingredient extraction is mostly pass-through of already-existing,
# already-verified fields (proof_plan, brief.jd_problem_statement) — not
# new extraction logic. Real finding during build: parsed_jd.responsibilities
# is unreliable (empty for the target company test case, deterministic parser
# found nothing, model enrichment failed on a provider outage), so Style
# D does NOT pre-extract JD anchors deterministically. Instead the raw JD
# text excerpt is passed directly to the model, which identifies anchors
# itself, and the result is validated afterward (anchors must actually
# appear in the source text) — output validation instead of fragile
# input pre-extraction.
#
# STYLE D IS THE DEFAULT (decided 2026-06-27, after live comparison
# testing showed it consistently outperforming Style B across repeated
# fresh calls — not a one-off, a repeatable pattern). Style B is NOT
# wired as an automatic fallback when Style D self-reports infeasible.
# Tested this directly: even a deliberately generic, buzzword-only JD
# ("drive cross-functional alignment," "thrives in ambiguity," nothing
# else) still returned feasible=true — Style D essentially never hard-
# fails for lack of material, so feasible=false isn't a reliable signal
# to automate around. The real, harder-to-detect risk is that Style D
# cited the buzzwords themselves as "anchors" (technically present in the
# JD text, so anchors_verified=true correctly says nothing was
# fabricated, but the underlying content is generic, not specific) — the
# model doesn't reliably distinguish a genuine concrete responsibility
# from a buzzword phrased like one, even with explicit good/bad examples
# in the prompt. That's a quality-judgment failure, not a presence/
# absence failure, and it isn't something a deterministic check can catch
# since the citation is truthful.
#
# Because of that, Style B is kept available for Joe to invoke manually
# when a Style D output reads too generic/thin — not as an automatic,
# code-triggered fallback. Style B's real value is that its quality is
# insulated from JD quality entirely (it draws from Joe's own verified
# facts, not the JD's text); Style D's quality is downstream of how good
# the actual JD content is. Do not build automatic feasibility-triggered
# B fallback logic later without re-confirming this finding first.

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pipeline.model_caller import call_model, ModelCallError

_STYLE_B_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "opening_builder_style_b.md"
_STYLE_D_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "opening_builder_style_d.md"


@dataclass
class OpeningCandidate:
    style: str  # "B" | "D"
    feasible: bool
    opening_paragraph: Optional[str]
    anchors_used: list  # context facts (B) or JD anchors (D), for validation
    anchors_verified: bool
    status: str  # success | infeasible | error
    error_type: Optional[str] = None
    regeneration_attempts: int = 0

    def to_dict(self) -> dict:
        return {
            "style": self.style,
            "feasible": self.feasible,
            "opening_paragraph": self.opening_paragraph,
            "anchors_used": self.anchors_used,
            "anchors_verified": self.anchors_verified,
            "status": self.status,
            "error_type": self.error_type,
            "regeneration_attempts": self.regeneration_attempts,
        }


# ==============================================================================
# FEASIBILITY (deterministic, where it can be — Style D's feasibility is a
# judgment call left to the model itself, verified after the fact)
# ==============================================================================

def style_b_feasible(proof_plan: dict) -> bool:
    """Style B needs two source contexts that are actually distinct —
    if both proofs somehow share a context, the contrast has nothing to
    work with."""
    p1_context = (proof_plan.get("proof_1") or {}).get("context")
    p2_context = (proof_plan.get("proof_2") or {}).get("context")
    return bool(p1_context) and bool(p2_context) and p1_context != p2_context


# ==============================================================================
# INGREDIENT PAYLOADS — mostly pass-through of existing fields
# ==============================================================================

def _broken_state_only(mechanism_arc: str) -> str:
    """
    mechanism_arc is written for proof paragraphs in achievement-narrative
    shape: broken state -> mechanism -> outcome/achievement -> thesis
    connection, separated by literal arrows. Passing the FULL arc as Style
    B's "contrast fact" source let the model pull the most salient chunk,
    which is almost always the achievement/outcome phase ("adopted
    organization-wide") — recreating the exact achievement-first
    opening already rejected twice as Style C. Returning only the first
    phase (the circumstantial/broken-state fact) removes that risk at the
    source instead of just instructing around it.
    """
    return mechanism_arc.split("→")[0].strip() if mechanism_arc else ""


def build_style_b_payload(proof_plan: dict, company_name: str, job_title: str,
                           company_inputs: dict = None) -> dict:
    p1 = proof_plan.get("proof_1") or {}
    p2 = proof_plan.get("proof_2") or {}
    jd_role_tie = ""
    if company_inputs:
        jd_role_tie = company_inputs.get("company_signal_text") or ""
    return {
        "company_name": company_name,
        "job_title": job_title,
        "context_1": p1.get("context", ""),
        "context_1_source": _broken_state_only(p1.get("mechanism_arc", "")),
        "context_2": p2.get("context", ""),
        "context_2_source": _broken_state_only(p2.get("mechanism_arc", "")),
        "thesis_mechanism_clause": proof_plan.get("thesis_mechanism_clause", ""),
        "pivot_intersection_framing": proof_plan.get("pivot_intersection_framing", ""),
        "jd_role_tie": jd_role_tie,
    }


def build_style_d_payload(proof_plan: dict, company_name: str, job_title: str,
                           raw_jd_text: str) -> dict:
    """
    Takes the RAW job description text (jobs.jd_text), not brief.jd_problem_
    statement — that field depends on jd_parser's model-enrichment step
    succeeding, which has proven unreliable (empty for the real target-company
    test case due to a provider outage). The raw pasted/uploaded JD text is
    always populated since intake requires it directly, no extraction step
    in between. Truncated to the first 3000 chars — most JDs front-load the
    actual responsibilities before boilerplate (benefits, EEO statements).
    """
    p1 = proof_plan.get("proof_1") or {}
    p2 = proof_plan.get("proof_2") or {}
    return {
        "company_name": company_name,
        "job_title": job_title,
        "jd_text_excerpt": (raw_jd_text or "")[:3000],
        "context_1": p1.get("context", ""),
        "context_2": p2.get("context", ""),
        "thesis_mechanism_clause": proof_plan.get("thesis_mechanism_clause", ""),
        "pivot_intersection_framing": proof_plan.get("pivot_intersection_framing", ""),
    }


# ==============================================================================
# VALIDATION — same "compute it in Python, don't trust self-report"
# philosophy as cover_letter_validation.py. Separate from that module
# since the schema and word-count range are different (an opening
# paragraph, not a full draft) — not because the philosophy differs.
# ==============================================================================

def _fuzzy_contains(haystack: str, needle: str, threshold: float = 0.45) -> bool:
    """Loose substring check — exact match OR most of the needle's
    significant words appear in the haystack. Catches paraphrasing
    without requiring verbatim quotes."""
    if not needle or not haystack:
        return False
    haystack_lower = haystack.lower()
    if needle.lower() in haystack_lower:
        return True
    needle_words = [w for w in re.findall(r"[a-z0-9]+", needle.lower()) if len(w) > 3]
    if not needle_words:
        return False
    hits = sum(1 for w in needle_words if w in haystack_lower)
    return (hits / len(needle_words)) >= threshold


def _check_punctuation(text: str) -> dict:
    em_dash_count = text.count("—") + text.count("--")
    semicolon_count = text.count(";")
    rhetorical_pivot_hits = re.findall(
        r"\bnot\s+[\w\s]{1,30}\bbut\b|the hardest part isn'?t", text, re.IGNORECASE,
    )
    intentionality_hits = re.findall(
        r"\bon purpose\b|\bnot an accident\b|\bwasn'?t a coincidence\b|"
        r"\ba choice,? not an?\b|\bchose .{1,30} on purpose\b",
        text, re.IGNORECASE,
    )
    return {
        "em_dash_count": em_dash_count,
        "semicolon_count": semicolon_count,
        "rhetorical_pivot_hits": rhetorical_pivot_hits,
        "intentionality_meta_commentary_hits": intentionality_hits,
        "passes": (em_dash_count == 0 and semicolon_count == 0
                   and not rhetorical_pivot_hits and not intentionality_hits),
    }


def _parse_model_json(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw.strip())


# ==============================================================================
# GENERATION
# ==============================================================================

def generate_opening_style_b(payload: dict, application_id: str = "intake", max_attempts: int = 2) -> OpeningCandidate:
    prompt_template = _STYLE_B_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = prompt_template
    for key, value in payload.items():
        prompt_body = prompt_body.replace(f"{{{key}}}", str(value))

    messages = [{"role": "user", "content": prompt_body}]
    last_result = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = call_model(
                node_name="opening_builder_style_b",
                messages=messages,
                application_id=application_id,
                prompt_path=str(_STYLE_B_PROMPT_PATH),
            )
        except ModelCallError as e:
            return OpeningCandidate("B", True, None, [], False, "error", e.error_type)

        try:
            result = _parse_model_json(response.content)
        except Exception:
            return OpeningCandidate("B", True, None, [], False, "error", "invalid_response")

        last_result = result
        text = result.get("opening_paragraph", "") or ""
        punct = _check_punctuation(text)
        c1_fact = result.get("context_1_fact_used", "")
        c2_fact = result.get("context_2_fact_used", "")
        # Validation ground truth includes the context label itself, not
        # just the truncated mechanism_arc slice — "a solo-run franchise
        # business" is true (it's literally proof_plan.context) but those
        # words never appear in the broken-state slice the model was shown.
        # Checking only the narrow slice flagged a correct, low-risk
        # categorical fact as unverified. The slice still catches the
        # actual risk (an invented number or named structure); the context
        # label catches the category-naming case the slice can't.
        c1_haystack = f"{payload.get('context_1', '').replace('_', ' ')} {payload.get('context_1_source', '')}"
        c2_haystack = f"{payload.get('context_2', '').replace('_', ' ')} {payload.get('context_2_source', '')}"
        anchors_verified = (
            _fuzzy_contains(c1_haystack, c1_fact)
            and _fuzzy_contains(c2_haystack, c2_fact)
        )

        if punct["passes"] and anchors_verified:
            return OpeningCandidate(
                "B", True, text, [c1_fact, c2_fact], True, "success", None, attempt,
            )

        if attempt < max_attempts:
            feedback = []
            if not punct["passes"]:
                feedback.append(f"Punctuation/meta-commentary violations: {punct}")
            if not anchors_verified:
                feedback.append(
                    "One or both context facts you cited don't actually appear in the "
                    "source material provided — you may have invented or significantly "
                    "altered a detail. Use only what's in context_1_source/context_2_source."
                )
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": "Fix and regenerate: " + " ".join(feedback)})

    text = (last_result or {}).get("opening_paragraph", "")
    return OpeningCandidate(
        "B", True, text,
        [(last_result or {}).get("context_1_fact_used", ""), (last_result or {}).get("context_2_fact_used", "")],
        False, "success", None, max_attempts,
    )


def generate_opening_style_d(payload: dict, application_id: str = "intake", max_attempts: int = 2) -> OpeningCandidate:
    prompt_template = _STYLE_D_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = prompt_template
    for key, value in payload.items():
        prompt_body = prompt_body.replace(f"{{{key}}}", str(value))

    messages = [{"role": "user", "content": prompt_body}]
    last_result = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = call_model(
                node_name="opening_builder_style_d",
                messages=messages,
                application_id=application_id,
                prompt_path=str(_STYLE_D_PROMPT_PATH),
            )
        except ModelCallError as e:
            return OpeningCandidate("D", True, None, [], False, "error", e.error_type)

        try:
            result = _parse_model_json(response.content)
        except Exception:
            return OpeningCandidate("D", True, None, [], False, "error", "invalid_response")

        last_result = result

        if not result.get("feasible", True):
            return OpeningCandidate("D", False, None, [], False, "infeasible")

        text = result.get("opening_paragraph", "") or ""
        punct = _check_punctuation(text)
        anchors = result.get("jd_anchors_used", []) or []
        jd_excerpt = payload.get("jd_text_excerpt", "")
        anchors_verified = bool(anchors) and all(_fuzzy_contains(jd_excerpt, a) for a in anchors)

        if punct["passes"] and anchors_verified:
            return OpeningCandidate("D", True, text, anchors, True, "success", None, attempt)

        if attempt < max_attempts:
            feedback = []
            if not punct["passes"]:
                feedback.append(f"Punctuation/meta-commentary violations: {punct}")
            if not anchors_verified:
                feedback.append(
                    "One or more JD anchors you cited don't actually appear in the JD "
                    "text excerpt provided — you may have invented a responsibility "
                    "that isn't really there. Only cite what's in jd_text_excerpt."
                )
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": "Fix and regenerate: " + " ".join(feedback)})

    text = (last_result or {}).get("opening_paragraph", "")
    anchors = (last_result or {}).get("jd_anchors_used", [])
    return OpeningCandidate("D", True, text, anchors, False, "success", None, max_attempts)
