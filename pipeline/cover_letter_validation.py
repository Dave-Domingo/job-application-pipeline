# pipeline/cover_letter_validation.py
#
# Deterministic validation + feedback-driven regeneration gate for cover
# letter drafts (Draft 1 via generate_cover_letter, Draft 2 via
# revise_cover_letter_draft). Shared so both nodes enforce identical rules —
# do not duplicate this logic per node.
#
# Why this exists: model self-audit proved unreliable for anything
# objectively checkable. Word count was self-reported as 392 when the actual
# count was 479; em dashes were present despite a self-reported
# "no_em_dash_anywhere_in_draft: true". These checks compute the answer in
# Python instead of trusting the model's report of its own output.
#
# Two tiers of checking, not one:
#   - Deterministic (this file's run_deterministic_checks): objectively
#     verifiable facts about the text — counts, verbatim matches, phrase
#     presence. Always correct, cheap, no model call.
#   - Independent LLM audit (run_llm_semantic_audit): judgment calls a
#     string match can't make — e.g. "does this paragraph show judgment
#     producing an outcome, not just state the outcome." A *separate* model
#     call from the one that generated the draft, not the generating
#     model's own self-report — same reasoning as
#     pipeline/master_update_applier.py's run_llm_advisory: a second,
#     narrowly-scoped review call is more reliable than the same call
#     grading its own work.

import re
import json

from pipeline.model_caller import call_model, ModelCallError
from pipeline.json_repair import parse_json_with_repairs

# Reverted 2026-07-27 (Joe): was 550, raised from an earlier 425 as an
# explicit experiment ("observe real draft quality at this length; do not
# treat 550 as a target"). Running a real pipes test at that length showed
# what that experiment actually produced: letters running well past the
# target, reading generic and padded, overflowing to a second page. Also
# fixes a real gap this only measures the JSON cover_letter_draft field —
# the rendered document adds ~15 more words on top (title line,
# salutation, "Sincerely," signature name) that this count never saw, so
# a letter that measured "under ceiling" here could still visibly run
# onto page 2. 435 reserves that ~15-word chrome margin so the ceiling
# reflects what the reader actually sees, not just the body text.
WORD_COUNT_CEILING = 435


def check_forbidden_phrases(draft_text: str, forbidden_phrases: list[str]) -> dict:
    """
    Case-insensitive check for forbidden/cliche phrases in the draft.
    forbidden_phrases is supplied by the caller as the combined list in
    effect for this generation (shared universal phrases + whichever
    user's schematic-override phrases apply) — this function doesn't know
    or care which user is running, it just checks whatever list it's given.
    """
    lower_text = draft_text.lower()
    hits = [phrase for phrase in (forbidden_phrases or []) if phrase.lower() in lower_text]
    return {
        "forbidden_phrase_hits": hits,
        "forbidden_phrases_pass": not hits,
    }


_SEMANTIC_AUDIT_PROMPT = """\
You are independently reviewing a cover letter draft against judgment-based
writing rules that cannot be verified by simple text matching — you did not
write this draft, and your only job is to check it, not to improve it or
explain what's good about it.

Rules to check:
{semantic_rules}

Draft to review:
{draft_text}

For each rule, determine whether the draft satisfies it in substance — not
whether related words are merely present. Respond with JSON only, no
markdown fences, no explanation outside the JSON:
{{
  "verdict": "clean | violations_found",
  "violations": [
    {{
      "rule": "which rule this violates, quoted or closely paraphrased",
      "location": "the sentence or phrase that violates it",
      "explanation": "why this fails the rule in substance, not just in wording"
    }}
  ]
}}

If no violations: verdict = "clean", violations = [].
"""


def run_llm_semantic_audit(draft_text: str, semantic_rules: str) -> dict:
    """
    Independent review of judgment-based rules that run_deterministic_checks
    can't verify — e.g. "does this paragraph show judgment producing an
    outcome, not just state the outcome." A SEPARATE model call from the one
    that generated the draft, not that model grading its own output — same
    reasoning as pipeline/master_update_applier.py's run_llm_advisory.

    semantic_rules: freeform text describing the judgment-based rules in
    effect for this generation (assembled from the combined shared +
    user-override schematic — whatever isn't already covered by
    run_deterministic_checks). Advisory only if semantic_rules is empty —
    there's nothing to check yet, not a failure.

    Falls back to a clean stub result on model error, same as
    run_llm_advisory — advisory, not blocking; a failed audit call
    shouldn't hard-fail generation.
    """
    if not semantic_rules or not semantic_rules.strip():
        return {
            "verdict": "clean", "violations": [], "llm_audit_ran": False,
            "llm_audit_skipped_reason": "no semantic rules supplied",
        }

    prompt = _SEMANTIC_AUDIT_PROMPT.format(semantic_rules=semantic_rules, draft_text=draft_text)

    try:
        response = call_model(
            node_name="cover_letter_semantic_audit",
            messages=[{"role": "user", "content": prompt}],
            application_id="cover_letter_semantic_audit",
            temperature_override=0.0,
        )
        raw = response.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
        result = json.loads(raw)
        result["llm_audit_ran"] = True
        return result
    except Exception as e:
        return {
            "verdict": "clean", "violations": [], "llm_audit_ran": False,
            "llm_audit_error": str(e),
        }


def run_deterministic_checks(
    draft_text: str,
    gap_bridging_canonical_block: dict,
    change_log: str = None,
    require_change_log: bool = False,
    forbidden_phrases: list[str] = None,
    word_count_ceiling: int = None,
) -> dict:
    """
    Run all deterministic checks against a draft. Same rules apply
    regardless of revision round — the em-dash ban and the gap-bridging
    canonical block have no contextual exceptions.

    require_change_log is only set True by revise_cover_letter_draft — Draft
    1 generation has no change_log field, so this check is opt-in rather than
    a property of the shared checks themselves.

    forbidden_phrases: the combined phrase list in effect for this
    generation (see check_forbidden_phrases above). Optional so existing
    callers that haven't been updated yet don't break — an empty/omitted
    list just means no phrase check runs, not a failure.

    word_count_ceiling: a user's personal schematic-stated ceiling, if any
    (internal design notes (not in this public copy) §4.1). Only ever tightens
    the effective ceiling, never loosens it past WORD_COUNT_CEILING —
    that number exists because real evidence showed longer letters read
    generic and overflowed to page 2; a personal schematic shouldn't be
    able to override that safety rail, only ask for something tighter.
    """
    gap_block = gap_bridging_canonical_block or {}
    gap_lead = (gap_block.get("lead_sentence") or "").strip()
    gap_selected_bullets = gap_block.get("selected_bullets", [])
    gap_omitted_bullets = gap_block.get("omitted_bullets", [])

    word_count = len(draft_text.split())
    effective_word_count_ceiling = (
        min(word_count_ceiling, WORD_COUNT_CEILING) if word_count_ceiling else WORD_COUNT_CEILING
    )

    # Style/punctuation checks run against the draft with pre-approved
    # verbatim gap-bridging text removed first, not the raw draft.
    # Found live (2026-07-31): the gap-bridging lead sentence and bullets
    # are fixed text the writer has zero discretion over (see the real
    # check below), and a real user's actual canonical bullets already
    # contain colons (e.g. a skills-summary bullet listing named tools) —
    # checking them against style rules meant for the model's own freely
    # written prose would create an unsolvable conflict: the gap-block
    # check requires this exact text verbatim, a punctuation check would
    # reject any draft containing it, and no draft could ever satisfy
    # both. Em-dash/semicolon were never actually protected from this
    # either — they only ever looked safe because no real gap-bridging
    # text happened to use those characters yet, not because anything
    # excluded them. Word count still measures the full draft — verbatim
    # gap-bridging content is real letter length, not exempt from that.
    style_check_text = draft_text
    for verbatim in ([gap_lead] if gap_lead else []) + list(gap_selected_bullets):
        if verbatim:
            style_check_text = style_check_text.replace(verbatim, "")

    em_dash_count = style_check_text.count("—") + style_check_text.count("--")
    semicolon_count = style_check_text.count(";")
    colon_count = style_check_text.count(":")
    rhetorical_pivot_hits = re.findall(
        r"\bnot\s+[\w\s]{1,30}\bbut\b|the hardest part isn'?t",
        style_check_text, re.IGNORECASE,
    )
    em_dash_contexts = []
    for i, c in enumerate(style_check_text):
        if c == "—":
            em_dash_contexts.append(style_check_text[max(0, i - 30):i + 30])

    phrase_check = check_forbidden_phrases(style_check_text, forbidden_phrases)

    # Gap-bridging canonical block check — fixed text, not generated prose
    # (approved 2026-06-24, redesigned 2026-06-29). Which bullets apply was
    # already decided deterministically before this draft was generated
    # (_select_gap_bridging_bullets in cover_letter_writer.py, matched
    # against JD trigger_terms) — the writer has zero discretion here, so
    # the check is now a hard pass/fail, not the old tolerant "flag only if
    # garbled" behavior. That tolerance was a real gap: nothing previously
    # stopped the model from silently dropping a bullet it was supposed to
    # include, only from rewriting one badly.
    gap_lead_present = (not gap_lead) or (gap_lead in draft_text)
    gap_bullet_mismatches = []      # selected bullet missing or rewritten
    gap_bullet_unselected_added = []  # an omitted bullet appeared anyway
    for bullet_text in gap_selected_bullets:
        if bullet_text not in draft_text:
            gap_bullet_mismatches.append(bullet_text)
    for omitted in gap_omitted_bullets:
        bullet_text = omitted.get("text", "")
        if bullet_text and bullet_text in draft_text:
            gap_bullet_unselected_added.append(bullet_text)

    change_log_passes = (not require_change_log) or bool((change_log or "").strip())

    return {
        "word_count": word_count,
        "word_count_ceiling": effective_word_count_ceiling,
        "em_dash_count": em_dash_count,
        "em_dash_contexts": em_dash_contexts,
        "semicolon_count": semicolon_count,
        "colon_count": colon_count,
        "rhetorical_pivot_hits": rhetorical_pivot_hits,
        "punctuation_passes": (
            em_dash_count == 0 and semicolon_count == 0 and colon_count == 0
            and not rhetorical_pivot_hits
        ),
        "word_count_passes": word_count <= effective_word_count_ceiling,
        "forbidden_phrase_hits": phrase_check["forbidden_phrase_hits"],
        "forbidden_phrases_pass": phrase_check["forbidden_phrases_pass"],
        "gap_lead": gap_lead,
        "gap_lead_present": gap_lead_present,
        "gap_bullet_mismatches": gap_bullet_mismatches,
        "gap_bullet_unselected_added": gap_bullet_unselected_added,
        "gap_block_passes": (
            gap_lead_present
            and not gap_bullet_mismatches
            and not gap_bullet_unselected_added
        ),
        "change_log_passes": change_log_passes,
    }


def all_checks_pass(checks: dict) -> bool:
    return (
        checks["punctuation_passes"]
        and checks["word_count_passes"]
        and checks["forbidden_phrases_pass"]
        and checks["gap_block_passes"]
        and checks["change_log_passes"]
    )


def build_regeneration_feedback_message(checks: dict) -> str:
    """Build a targeted correction message from failed checks. Shown to the
    model as a follow-up turn so it can make surgical edits rather than
    regenerating blind."""
    lines = [
        "Your draft failed deterministic validation. Fix the issues below "
        "and return the full corrected JSON — same schema, same content "
        "otherwise. Do not regenerate from scratch; make targeted edits "
        "only to the sentences that violate the rules."
    ]
    if not checks["punctuation_passes"]:
        if checks["em_dash_count"]:
            lines.append(
                f"\nEm dash found {checks['em_dash_count']} time(s) — this is a hard "
                f"violation with no exceptions, including appositives or clarifying "
                f"asides. Contexts:"
            )
            for ctx in checks["em_dash_contexts"]:
                lines.append(f"  ...{ctx}...")
            lines.append("Rewrite each as two sentences or restructure as one movement of thought.")
        if checks["semicolon_count"]:
            lines.append(f"\nSemicolon found {checks['semicolon_count']} time(s). Remove.")
        if checks["colon_count"]:
            lines.append(
                f"\nColon-reveal sentence pattern (\"X: Y\" setup-delivery) found "
                f"{checks['colon_count']} time(s) — this is a hard violation with no "
                f"exceptions. Rewrite each as a plain declarative sentence instead of "
                f"setting up a colon-delivered reveal."
            )
        if checks["rhetorical_pivot_hits"]:
            lines.append(
                f"\nRhetorical contrast pivot pattern found: {checks['rhetorical_pivot_hits']}. Rewrite."
            )
    if not checks["forbidden_phrases_pass"]:
        lines.append(
            f"\nForbidden/cliche phrase(s) found: {checks['forbidden_phrase_hits']}. "
            f"Remove or replace each with a specific, concrete alternative."
        )
    if not checks["word_count_passes"]:
        ceiling = checks.get("word_count_ceiling", WORD_COUNT_CEILING)
        overage = checks["word_count"] - ceiling
        lines.append(
            f"\nWord count is {checks['word_count']}, which exceeds the "
            f"{ceiling}-word ceiling by {overage} words. Cut "
            f"{overage + 10}-{overage + 20} words. Check the opening paragraph "
            f"first — it is the most common source of redundant length "
            f"(re-proving alignment the proof paragraphs already demonstrate, "
            f"or a value claim that restates the pivot)."
        )
    if not checks["gap_block_passes"]:
        if not checks["gap_lead_present"]:
            lines.append(
                f"\nGap-bridging lead sentence does not match the required canonical "
                f"text. It must appear EXACTLY as: \"{checks['gap_lead']}\""
            )
        for mismatch in checks["gap_bullet_mismatches"]:
            lines.append(
                f"\nGap-bridging bullet is missing or was paraphrased instead of "
                f"copied verbatim. It must appear EXACTLY as: \"{mismatch}\" — this "
                f"bullet was already selected as relevant before you received this "
                f"brief, so it must render verbatim, not be dropped or reworded."
            )
        for added in checks["gap_bullet_unselected_added"]:
            lines.append(
                f"\nGap-bridging bullet appeared that was already excluded as not "
                f"relevant to this JD: \"{added}\" — remove it. Bullet selection is "
                f"decided before you receive this brief; do not add one back in."
            )
    if not checks["change_log_passes"]:
        lines.append(
            "\nchange_log is empty or missing. You processed review_responses — "
            "log what changed and why, keyed to item_ids, even if a response was "
            "'accept_as_is' or 'confirm' (log that it was reviewed and kept as-is)."
        )
    return "\n".join(lines)


def build_semantic_audit_feedback_message(semantic_audit: dict) -> str:
    """Build a targeted correction message from semantic audit violations.
    Shown to the model as a follow-up turn alongside any deterministic
    feedback, so it can address both in the same regeneration pass."""
    lines = [
        "An independent review also found judgment-based rule violations "
        "that text-matching can't catch. Fix the issues below and return "
        "the full corrected JSON — same schema, same content otherwise. "
        "Make targeted edits only to the sentences that violate the rules."
    ]
    for v in semantic_audit.get("violations", []):
        lines.append(
            f"\nRule: {v.get('rule', '(unspecified)')}\n"
            f"  Location: \"{v.get('location', '')}\"\n"
            f"  Why it fails: {v.get('explanation', '')}"
        )
    return "\n".join(lines)


def run_with_regeneration_gate(
    node_name: str,
    prompt_path: str,
    application_id: str,
    initial_prompt_body: str,
    gap_bridging_canonical_block: dict,
    required_result_key: str = "cover_letter_draft",
    max_attempts: int = 3,
    log_prefix: str = "CL draft",
    require_change_log: bool = False,
    forbidden_phrases: list[str] = None,
    semantic_rules: str = None,
    word_count_ceiling: int = None,
):
    """
    Call the model, run deterministic checks, and retry with targeted
    feedback up to max_attempts. Returns (result_dict, checks, attempt_count)
    on success or partial success (last attempt's result is always returned —
    caller checks `programmatic_validation_exhausted` to know if it's clean).
    Returns (None, None, 0) on a hard error (model call failed, bad JSON,
    missing required key) — caller should bail out, this is not retryable.

    forbidden_phrases: combined shared + user-override phrase list for this
    generation (see check_forbidden_phrases). Passed through unchanged to
    run_deterministic_checks each attempt.

    semantic_rules: combined shared + user-override judgment-based rules
    for this generation (see run_llm_semantic_audit). Only run once
    deterministic checks already pass — no point spending a second model
    call on a draft we already know needs regenerating. Optional and
    defaults to None (audit skipped) so existing callers are unaffected
    until they're updated to pass the combined ruleset.

    word_count_ceiling: a user's personal schematic-stated ceiling, if
    any. Passed through unchanged to run_deterministic_checks each
    attempt, which only ever tightens the effective ceiling relative to
    the universal WORD_COUNT_CEILING, never loosens it.
    """
    messages = [{"role": "user", "content": initial_prompt_body}]
    result = None
    checks = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = call_model(
                node_name=node_name,
                messages=messages,
                application_id=application_id,
                prompt_path=prompt_path,
            )
        except ModelCallError as e:
            print(f"\n    {log_prefix} ERROR: model call failed ({e.error_type}).")
            return None, None, 0

        raw = response.content.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()

        result = parse_json_with_repairs(raw)
        if result is None:
            print(f"\n    {log_prefix} ERROR: could not parse model response as JSON (attempt {attempt}).")
            return None, None, 0

        if required_result_key not in result:
            print(f"\n    {log_prefix} ERROR: response missing {required_result_key} field (attempt {attempt}).")
            return None, None, 0

        draft_text = result.get(required_result_key, "")
        checks = run_deterministic_checks(
            draft_text,
            gap_bridging_canonical_block,
            change_log=result.get("change_log"),
            require_change_log=require_change_log,
            forbidden_phrases=forbidden_phrases,
            word_count_ceiling=word_count_ceiling,
        )

        semantic_audit = None
        if all_checks_pass(checks):
            if semantic_rules:
                semantic_audit = run_llm_semantic_audit(draft_text, semantic_rules)
            if not semantic_audit or semantic_audit.get("verdict") == "clean":
                checks["semantic_audit"] = semantic_audit
                print(f"\n    {log_prefix}: deterministic checks passed on attempt {attempt}"
                      f"{' (semantic audit clean)' if semantic_audit else ''}.")
                return result, checks, attempt
        checks["semantic_audit"] = semantic_audit

        if attempt < max_attempts:
            if not all_checks_pass(checks):
                print(f"\n    {log_prefix} attempt {attempt}: deterministic checks failed "
                      f"(em_dash={checks['em_dash_count']}, semicolon={checks['semicolon_count']}, "
                      f"colon={checks['colon_count']}, "
                      f"word_count={checks['word_count']}/{checks['word_count_ceiling']}, "
                      f"forbidden_phrases_ok={checks['forbidden_phrases_pass']}, "
                      f"gap_block_ok={checks['gap_block_passes']}, "
                      f"change_log_ok={checks['change_log_passes']}). "
                      f"Regenerating with targeted feedback.")
                feedback = build_regeneration_feedback_message(checks)
            else:
                violations = semantic_audit.get("violations", [])
                print(f"\n    {log_prefix} attempt {attempt}: semantic audit found "
                      f"{len(violations)} violation(s). Regenerating with targeted feedback.")
                feedback = build_regeneration_feedback_message(checks) + "\n" + \
                    build_semantic_audit_feedback_message(semantic_audit)
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": feedback})
        else:
            reason = "deterministic checks" if not all_checks_pass(checks) else "semantic audit"
            print(f"\n    {log_prefix}: {reason} still failing after {max_attempts} "
                  f"attempts. Accepting last draft — flagged for manual review.")

    return result, checks, max_attempts


def attach_validation_metadata(result: dict, checks: dict, attempt: int) -> dict:
    """Stamp the deterministic check results onto the model's output dict."""
    result["draft_metadata"] = result.get("draft_metadata", {})
    result["draft_metadata"]["word_count"] = checks["word_count"]
    result["draft_metadata"]["regeneration_attempts"] = attempt
    result["programmatic_punctuation_check"] = {
        "em_dash_count": checks["em_dash_count"],
        "semicolon_count": checks["semicolon_count"],
        "rhetorical_pivot_hits": checks["rhetorical_pivot_hits"],
        "passes": checks["punctuation_passes"],
    }
    result["programmatic_gap_block_check"] = {
        "gap_lead_present": checks["gap_lead_present"],
        "gap_bullet_mismatches": checks["gap_bullet_mismatches"],
        "gap_bullet_unselected_added": checks["gap_bullet_unselected_added"],
        "passes": checks["gap_block_passes"],
    }
    result["programmatic_forbidden_phrase_check"] = {
        "forbidden_phrase_hits": checks["forbidden_phrase_hits"],
        "passes": checks["forbidden_phrases_pass"],
    }
    semantic_audit = checks.get("semantic_audit")
    semantic_audit_passes = (not semantic_audit) or semantic_audit.get("verdict") == "clean"
    result["llm_semantic_audit"] = {
        "ran": bool(semantic_audit and semantic_audit.get("llm_audit_ran")),
        "verdict": (semantic_audit or {}).get("verdict"),
        "violations": (semantic_audit or {}).get("violations", []),
        "passes": semantic_audit_passes,
    }
    result["programmatic_validation_exhausted"] = not (
        all_checks_pass(checks) and semantic_audit_passes
    )
    return result
