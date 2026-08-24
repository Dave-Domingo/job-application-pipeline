# pipeline/custom_answer_validation.py
#
# Deterministic validation + feedback-driven regeneration gate for custom
# question answers. Same "compute the answer in Python instead of trusting
# the model's self-report" philosophy as cover_letter_validation.py, but
# generic: length constraints vary per question (word or character limit,
# or no hard limit at all) rather than cover letters' fixed word ceiling,
# and there is no gap-bridging canonical block to check here.

import re
import json

from pipeline.model_caller import call_model, ModelCallError
from pipeline.json_repair import parse_json_with_repairs


def run_deterministic_checks(answer_text: str, length_constraints: dict) -> dict:
    word_count = len(answer_text.split())
    char_count = len(answer_text)
    em_dash_count = answer_text.count("—") + answer_text.count("--")
    semicolon_count = answer_text.count(";")
    rhetorical_pivot_hits = re.findall(
        r"\bnot\s+[\w\s]{1,30}\bbut\b|the hardest part isn'?t",
        answer_text, re.IGNORECASE,
    )

    length_passes = True
    if length_constraints.get("limit_known"):
        max_value = length_constraints.get("max_value")
        if length_constraints.get("limit_type") == "character":
            length_passes = char_count <= max_value
        elif length_constraints.get("limit_type") == "word":
            length_passes = word_count <= max_value

    return {
        "word_count": word_count,
        "char_count": char_count,
        "em_dash_count": em_dash_count,
        "semicolon_count": semicolon_count,
        "rhetorical_pivot_hits": rhetorical_pivot_hits,
        "punctuation_passes": (
            em_dash_count == 0 and semicolon_count == 0 and not rhetorical_pivot_hits
        ),
        "length_passes": length_passes,
    }


def all_checks_pass(checks: dict) -> bool:
    return checks["punctuation_passes"] and checks["length_passes"]


def build_regeneration_feedback_message(checks: dict, length_constraints: dict) -> str:
    issues = []
    if checks["em_dash_count"] > 0:
        issues.append(f"Found {checks['em_dash_count']} em dash(es). Remove all of them — use periods or commas.")
    if checks["semicolon_count"] > 0:
        issues.append(f"Found {checks['semicolon_count']} semicolon(s). Remove all of them.")
    if checks["rhetorical_pivot_hits"]:
        issues.append("Found a 'not X, but Y' rhetorical pivot construction. State it directly instead.")
    if not checks["length_passes"]:
        limit_type = length_constraints.get("limit_type")
        max_value = length_constraints.get("max_value")
        actual = checks["char_count"] if limit_type == "character" else checks["word_count"]
        issues.append(f"Answer is {actual} {limit_type}s, over the {max_value} {limit_type} limit. Cut to fit.")

    return (
        "Your previous answer failed deterministic validation:\n"
        + "\n".join(f"- {i}" for i in issues)
        + "\n\nRegenerate the full answer_text fixing these issues. Keep the same "
        "content and strategy — only fix the violations listed above. "
        "Return the same JSON format."
    )


def run_with_regeneration_gate(
    application_id: str,
    prompt_path: str,
    initial_prompt_body: str,
    length_constraints: dict,
    max_attempts: int = 3,
    log_prefix: str = "Custom answer",
):
    """
    Mirrors cover_letter_validation.run_with_regeneration_gate's shape, but
    generic for per-question length constraints instead of a fixed ceiling
    and with no gap-bridging block to check.

    Returns (result_dict, checks, attempt_count) on success or exhausted
    retries, or (None, None, 0) on a hard error.
    """
    messages = [{"role": "user", "content": initial_prompt_body}]
    result = None
    checks = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = call_model(
                node_name="custom_answer_writer",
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

        if "answer_text" not in result:
            print(f"\n    {log_prefix} ERROR: response missing answer_text field (attempt {attempt}).")
            return None, None, 0

        checks = run_deterministic_checks(result["answer_text"], length_constraints)

        if all_checks_pass(checks):
            print(f"\n    {log_prefix}: deterministic checks passed on attempt {attempt}.")
            return result, checks, attempt

        if attempt < max_attempts:
            print(f"\n    {log_prefix} attempt {attempt}: deterministic checks failed "
                  f"(em_dash={checks['em_dash_count']}, semicolon={checks['semicolon_count']}, "
                  f"length_ok={checks['length_passes']}). Regenerating with targeted feedback.")
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": build_regeneration_feedback_message(checks, length_constraints)})
        else:
            print(f"\n    {log_prefix}: deterministic checks still failing after {max_attempts} "
                  f"attempts. Accepting last draft — flagged for manual review.")

    return result, checks, max_attempts


def attach_validation_metadata(result: dict, checks: dict, attempt: int) -> dict:
    result["regeneration_attempts"] = attempt
    result["programmatic_punctuation_check"] = {
        "em_dash_count": checks["em_dash_count"],
        "semicolon_count": checks["semicolon_count"],
        "rhetorical_pivot_hits": checks["rhetorical_pivot_hits"],
        "passes": checks["punctuation_passes"],
    }
    result["programmatic_length_check"] = {
        "word_count": checks["word_count"],
        "char_count": checks["char_count"],
        "passes": checks["length_passes"],
    }
    return result
