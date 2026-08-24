# pipeline/profile_generator.py
# Fills the resume profile placeholder that pipeline/resume_writer.py's
# build_profile_placeholder() leaves for "V2 model generation" — that V2
# step never existed until now. Isolated from the rest of the resume's
# deterministic assembly (bullets, skills, education all stay untouched)
# the same way the opening builder isolated the cover letter's opening:
# generate one small, well-scoped piece with its own model call and its
# own deterministic validation, rather than rewriting generate_draft_1's
# whole flow. See M69.

import json
import re
from pathlib import Path
from typing import Optional

from pipeline.model_caller import call_model, ModelCallError

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "resume_profile_writer.md"


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _sentence_count(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])


def _parse_model_json(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw.strip())


def generate_profile(profile_inputs: dict, application_id: str = "intake",
                      max_attempts: int = 2) -> dict:
    """
    Calls the model to generate the profile line, validating word count
    and sentence count deterministically (never trusting the model's own
    word_count_self_estimate — same philosophy as cover letter/opening
    validation elsewhere in this codebase). Regenerates with feedback on
    failure, up to max_attempts.

    profile_inputs comes straight from build_profile_placeholder()'s
    output (pipeline/resume_writer.py): role_family, target_title,
    core_themes, key_jd_signals, max_words, max_chars.

    Returns a dict matching the fields ResumeDraft expects:
    {profile, profile_status, profile_word_count, profile_over_budget}.
    On error, profile_status is "generation_failed" and profile is None —
    callers must treat that the same as the original placeholder state,
    not assume profile is populated just because this function ran.
    """
    min_words = profile_inputs.get("min_words", 30)
    max_words = profile_inputs.get("max_words", 45)
    # Word count alone isn't sufficient — a profile can sit well within
    # the word budget and still overflow its line allotment on long
    # words ("cross-functional," "infrastructure"). Caught live on a
    # real resume: within the word budget but still over the character
    # budget, rendering one line longer than intended. 330 is calibrated
    # against that real overflow and a known-good reference profile that
    # never flagged — see resume_writer.py's FORMAT_CONTRACT
    # comment for the full reasoning (M72).
    max_chars = profile_inputs.get("max_chars", 330)

    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = (
        prompt_template
        .replace("{role_family}", str(profile_inputs.get("role_family", "")))
        .replace("{target_title}", str(profile_inputs.get("target_title", "")))
        .replace("{core_themes}", json.dumps(profile_inputs.get("core_themes", [])))
        .replace("{key_jd_signals}", json.dumps(profile_inputs.get("key_jd_signals", [])))
        .replace("{min_words}", str(min_words))
        .replace("{max_words}", str(max_words))
        .replace("{max_chars}", str(max_chars))
    )

    messages = [{"role": "user", "content": prompt_body}]
    last_text: Optional[str] = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = call_model(
                node_name="resume_profile_writer",
                messages=messages,
                application_id=application_id,
                prompt_path=str(_PROMPT_PATH),
            )
        except ModelCallError as e:
            return {
                "profile": None,
                "profile_status": "generation_failed",
                "profile_word_count": 0,
                "profile_over_budget": False,
                "error_type": e.error_type,
            }

        try:
            result = _parse_model_json(response.content)
        except Exception:
            return {
                "profile": None,
                "profile_status": "generation_failed",
                "profile_word_count": 0,
                "profile_over_budget": False,
                "error_type": "invalid_response",
            }

        text = (result.get("profile") or "").strip()
        last_text = text
        wc = _word_count(text)
        sc = _sentence_count(text)
        cc = len(text)
        em_dash_ok = "—" not in text and "--" not in text
        in_word_budget = min_words <= wc <= max_words
        in_char_budget = cc <= max_chars

        if in_word_budget and in_char_budget and sc == 2 and em_dash_ok:
            return {
                "profile": text,
                "profile_status": "generated",
                "profile_word_count": wc,
                "profile_over_budget": False,
            }

        if attempt < max_attempts:
            feedback = []
            if not in_word_budget:
                feedback.append(f"Word count was {wc}, must be {min_words}-{max_words}.")
            if not in_char_budget:
                feedback.append(f"Character count was {cc}, must be {max_chars} or under — "
                                f"use shorter words even if the word count is already in budget "
                                f"(e.g. prefer 'systems' over 'infrastructure', 'team-based' over "
                                f"'cross-functional').")
            if sc != 2:
                feedback.append(f"Sentence count was {sc}, must be exactly 2.")
            if not em_dash_ok:
                feedback.append("Contains an em dash or double hyphen — not allowed.")
            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": "Fix and regenerate: " + " ".join(feedback)})

    # Exhausted attempts — return the last attempt, flagged over budget.
    # If last_text is empty (model returned nothing usable), treat as failed
    # rather than stamping generated with a None profile.
    wc = _word_count(last_text or "")
    cc = len(last_text or "")
    if not last_text:
        return {
            "profile": None,
            "profile_status": "generation_failed",
            "profile_word_count": 0,
            "profile_over_budget": False,
            "error_type": "empty_response",
        }
    return {
        "profile": last_text,
        "profile_status": "generated",
        "profile_word_count": wc,
        "profile_over_budget": not (min_words <= wc <= max_words) or cc > max_chars,
    }
