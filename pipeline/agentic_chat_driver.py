# pipeline/agentic_chat_driver.py
# Real agent-call implementation for api/routers/agentic_chat.py's turn
# generation seam (internal design notes (not in this public copy) §5/§5.1).
#
# Structured output (response_format) is verified live against
# anthropic/claude-sonnet-4-6 (§5.1) — the returned JSON is trusted to be
# shaped correctly (turn_type/narration/payload), not trusted to be
# *good*; payload content still passes through
# pipeline/master_update_applier.py's real validation at promotion time,
# same as every other candidate this pipeline has ever written.

import json
import os
from pathlib import Path

from api.models import AgenticChatSession, AgenticChatTurn
from pipeline.model_caller import call_model, ModelCallError
from pipeline.inventory import get_all_facts

_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"

# session_type -> (node_name in config/models.yaml, prompt file path).
# Only session types with both configured can actually generate a turn.
_SESSION_TYPE_CONFIG = {
    "inventory_intake": {
        "node_name": "agentic_chat_inventory_intake",
        "prompt_path": _PROMPTS_DIR / "agentic_chat_inventory_intake.md",
    },
    "schematic_builder": {
        "node_name": "agentic_chat_schematic_builder",
        "prompt_path": _PROMPTS_DIR / "agentic_chat_schematic_builder.md",
    },
}

_UNIVERSAL_SCHEMATIC_PATH = Path(__file__).parent.parent / "prompts" / "cover_letter_writer.md"

_ALLOWED_MODEL_TURN_TYPES = {"propose", "clarify", "final_review"}

# Enforced via response_format — guarantees turn_type/narration/payload
# are present and turn_type is one of the 3 the model may emit (§5.1).
#
# payload's fields are declared flat, covering every turn_type's
# vocabulary, and ALL marked `required` (nullable, not omittable) —
# found necessary from a real live test, not assumed upfront. A bare
# {"type": "object"} sub-schema with no required inner fields let the
# model return payload: {} on every turn, since Anthropic's structured
# output enforces *presence*, not content — nothing forced it to
# actually fill payload in. Anthropic's structured output doesn't
# reliably support conditional (if/then, keyed on turn_type) schemas, so
# this flattens the union of every turn_type's fields instead — a known
# pattern for polymorphic payloads under a provider that only enforces a
# single fixed shape. The prompt still governs *which* of these fields
# are meaningful for a given turn_type (the rest stay null); only
# proposed_content's own internal shape (which varies per candidate_type)
# is left unenforced here — real validation of that happens downstream
# in master_update_applier.py, same layering every other candidate in
# this pipeline already goes through.
_TURN_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "agentic_chat_turn",
        "schema": {
            "type": "object",
            "properties": {
                "turn_type": {"type": "string", "enum": sorted(_ALLOWED_MODEL_TURN_TYPES)},
                "narration": {"type": "string"},
                "payload": {
                    "type": "object",
                    "properties": {
                        "candidate_type": {"type": ["string", "null"]},
                        # schematic_builder's analog of candidate_type —
                        # a separate field rather than overloading
                        # candidate_type, since the two session types'
                        # values mean genuinely different things (a
                        # structured inventory shape vs. a schematic
                        # section name) and a flattened polymorphic
                        # schema (this file's own established pattern)
                        # doesn't collapse them cleanly.
                        "target_section": {"type": ["string", "null"]},
                        # JSON-*encoded string*, not a nested object: proposed_content's
                        # real shape varies per candidate_type (chapter/fact/bullet/
                        # role_family/skill/claim_boundary each have different fields —
                        # pipeline/master_update_applier.py's real validation is what
                        # actually checks it, same layering as everywhere else in this
                        # pipeline). Anthropic's structured output requires
                        # additionalProperties: false on every object node, which would
                        # force enumerating one flattened schema across all 6 shapes here
                        # too — a string field sidesteps that without losing structure,
                        # since the router parses it back into a dict at promotion time.
                        "proposed_content": {"type": ["string", "null"]},
                        "source_evidence": {
                            "type": ["array", "null"],
                            "items": {
                                "type": "object",
                                "properties": {
                                    "source": {"type": "string"},
                                    "excerpt": {"type": "string"},
                                },
                                "required": ["source", "excerpt"],
                                "additionalProperties": False,
                            },
                        },
                        "question": {"type": ["string", "null"]},
                        "why_needed": {"type": ["string", "null"]},
                        "compiled_content": {"type": ["string", "null"]},
                        "candidate_turn_ids": {"type": ["array", "null"], "items": {"type": "integer"}},
                        # schematic_builder-only: the Length section's confirmed
                        # word-count ceiling as a real integer, not re-derived by
                        # parsing proposed_content's prose (same structured-value-
                        # over-prose-parsing principle as sample_generation below).
                        # Null on every turn except the Length section's propose
                        # turn and final_review's compiled payload.
                        "word_count_ceiling": {"type": ["integer", "null"]},
                        # Never model-authored — the backend populates this
                        # after actually running the resume+cover-letter
                        # pipeline (internal design notes (not in this public copy) §5), which
                        # takes far too long to happen inside one model
                        # call. The model always emits null here; asserted
                        # in the prompt, not just assumed. Empty properties +
                        # additionalProperties: false, not a bare {"type":
                        # ["object", "null"]} — found live (not assumed):
                        # Anthropic's strict structured output rejects any
                        # object-typed schema node missing an explicit
                        # additionalProperties: false, even one the model is
                        # never meant to populate.
                        "sample_generation": {
                            "type": ["object", "null"],
                            "properties": {},
                            "additionalProperties": False,
                        },
                        # Semantic contradiction detection
                        # (internal design notes (not in this public copy) §4) —
                        # unlike proposed_content, this has one fixed shape
                        # regardless of candidate_type (resolution_options is
                        # always the same 3 values), so a real nested object
                        # works here without hitting the polymorphic-shape
                        # problem that forced proposed_content into a string.
                        "conflict": {
                            "type": ["object", "null"],
                            "properties": {
                                "existing_entry_id": {"type": "string"},
                                "existing_entry_summary": {"type": "string"},
                                "resolution_options": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["existing_entry_id", "existing_entry_summary", "resolution_options"],
                            "additionalProperties": False,
                        },
                    },
                    "required": [
                        "candidate_type", "target_section", "proposed_content", "source_evidence",
                        "question", "why_needed", "compiled_content", "candidate_turn_ids",
                        "sample_generation", "conflict", "word_count_ceiling",
                    ],
                    "additionalProperties": False,
                },
            },
            "required": ["turn_type", "narration", "payload"],
            "additionalProperties": False,
        },
    },
}


def _existing_facts_context(user_slug: str | None) -> str:
    """
    A compact, real summary of this user's pre-existing facts — not
    just this session's own confirmed candidates
    (internal design notes (not in this public copy) §4.1's real, newly-found
    context gap: the agent previously only saw same-session candidates,
    which is fine for pure first-time onboarding but not for a
    returning user adding to an already-populated profile, which Joe
    explicitly wants this same mechanism to support later). Scoped to
    facts specifically, matching the scope the now-dead
    run_llm_advisory() itself used (`_get_related_entries` in
    master_update_applier.py) — facts are where a real factual
    contradiction ("team of 6" vs. "team of 8") actually shows up;
    bullets/skills rarely contradict independently of the facts they
    derive from.
    """
    if not user_slug:
        return "(none — no existing profile yet)"
    try:
        facts = get_all_facts(user_id=user_slug)
    except Exception:
        return "(none — no existing profile yet)"
    if not facts:
        return "(none — no existing profile yet)"
    lines = []
    for f in facts[:30]:
        verified = "; ".join(f.get("verified_facts") or [])
        lines.append(f"[{f.get('id')}] {f.get('title', '')} — {verified}")
    return "\n".join(lines)


def _universal_schematic_context() -> str:
    """
    The real universal cover-letter prompt, read fresh — not a copy in
    this file that could drift from what generation actually uses. This
    is exactly what pipeline/nodes.py::generate_cover_letter appends a
    personal schematic on top of, so it's the accurate boundary a
    schematic_builder session needs to avoid duplicating
    (internal design notes (not in this public copy) §5's Joe-schematic example).
    """
    try:
        return _UNIVERSAL_SCHEMATIC_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "(universal schematic not found)"


def _load_system_prompt(prompt_path: Path, substitutions: dict[str, str]) -> str:
    template = prompt_path.read_text(encoding="utf-8")
    body = "\n".join(
        line for line in template.splitlines() if not line.startswith("#")
    ).strip()
    for placeholder, value in substitutions.items():
        body = body.replace("{" + placeholder + "}", value)
    return body


def _turn_to_messages(turn: AgenticChatTurn) -> list[dict]:
    """
    One persisted AgenticChatTurn replays as a real assistant/user
    message pair — genuine conversation history, not a flattened
    summary (internal design notes (not in this public copy) §5.1's message-construction
    decision).
    """
    payload = json.loads(turn.payload) if turn.payload else None
    assistant_content = json.dumps({
        "turn_type": turn.turn_type,
        "narration": turn.narration,
        "payload": payload,
    })
    messages = [{"role": "assistant", "content": assistant_content}]
    if turn.response:
        messages.append({"role": "user", "content": turn.response})
    return messages


def _error_turn(narration: str, error_type: str = "unknown_error") -> dict:
    return {
        "turn_type": "error",
        "narration": narration,
        "payload": {"error_type": error_type},
        "requires_response": False,
    }


def generate_next_turn(
    session: AgenticChatSession, turn_history: list[AgenticChatTurn], correction_note: str | None = None,
    user_slug: str | None = None,
) -> dict:
    """
    Calls the real agent for session.session_type and returns the next
    turn as a dict: {turn_type, narration, payload, requires_response}.

    Returns an "error"-shaped dict (internal design notes (not in this public copy) §4's
    5th turn type) rather than raising, on any failure that isn't "this
    session_type has no agent configured yet" — a transient model
    failure becomes a real, persisted turn the caller can retry from,
    not a bare 500.

    Raises NotImplementedError only when session.session_type has no
    node/prompt configured.

    correction_note: system-authored context appended as the final
    message before calling the model — used for category 2's
    agent-fixable-mistake auto-retry
    (internal design notes (not in this public copy) §3): a real validation
    failure (missing field, forbidden claim, etc.) described in plain
    terms, asking the agent to re-propose the specific candidate that
    failed. Distinct from a human's reject_reason only in who wrote it.

    user_slug: resolves this user's real pre-existing facts into the
    system prompt (§4.1) — needed for semantic contradiction detection
    against facts from *before* this session started, not just
    same-session candidates. None is a valid, real state (a genuinely
    new user with no bundle yet), not an error. Only meaningful for
    inventory_intake today — schematic_builder has no equivalent
    pre-existing-content check (a schematic has no "existing facts" to
    contradict the way inventory does).
    """
    config = _SESSION_TYPE_CONFIG.get(session.session_type)
    if config is None:
        raise NotImplementedError(
            "Agent turn generation isn't built yet (internal design notes (not in this public copy) "
            "§5) — session_type=%r has no node/prompt wired up." % session.session_type
        )

    target_context = json.loads(session.target_context) if session.target_context else {}
    raw_materials = target_context.get("raw_materials", [])
    materials_text = json.dumps(raw_materials, indent=2) if raw_materials else "(none supplied)"
    substitutions = {"raw_materials": materials_text}

    if session.session_type == "schematic_builder":
        substitutions["persona_group"] = target_context.get("persona_group") or "(not set)"
        substitutions["universal_schematic"] = _universal_schematic_context()
    else:
        substitutions["existing_facts"] = _existing_facts_context(user_slug)

    system_prompt = _load_system_prompt(config["prompt_path"], substitutions)

    # error turns carry no real conversational content -- just an
    # internal failure record -- and replaying an unresolved one (no
    # .response yet) leaves the message list ending on "assistant" with
    # nothing after it. Confirmed as a real, blocking bug via a live
    # retry attempt (internal design notes (not in this public copy) §6.3): Anthropic
    # rejects that shape outright ("This model does not support
    # assistant message prefill. The conversation must end with a user
    # message."), not just a cosmetic replay concern.
    replayable_turns = [t for t in turn_history if t.turn_type != "error"]

    messages = [{"role": "system", "content": system_prompt}]
    for turn in replayable_turns:
        messages.extend(_turn_to_messages(turn))
    if correction_note:
        messages.append({"role": "user", "content": correction_note})
    elif not replayable_turns:
        messages.append({"role": "user", "content": "Begin the conversation."})

    try:
        response = call_model(
            node_name=config["node_name"],
            messages=messages,
            application_id=f"chat-session-{session.id}",
            prompt_path=str(config["prompt_path"]),
            response_format=_TURN_RESPONSE_SCHEMA,
        )
    except ModelCallError as e:
        return _error_turn(f"The agent call failed: {e}", error_type=e.error_type)

    if response.is_stub:
        return _error_turn(
            "config/models.yaml is in stub_mode — no real turn was generated.",
            error_type="stub_mode",
        )

    try:
        parsed = json.loads(response.content)
        turn_type = parsed["turn_type"]
        if turn_type not in _ALLOWED_MODEL_TURN_TYPES:
            raise ValueError(f"model returned disallowed turn_type {turn_type!r}")
    except (json.JSONDecodeError, KeyError, ValueError) as e:
        # Model output occasionally fails shape validation despite
        # response_format — observed live (§5.1). Opt-in raw-content dump
        # for diagnosing a real occurrence, zero-cost otherwise.
        if os.environ.get("AGENTIC_CHAT_DEBUG"):
            debug_path = Path(__file__).parent.parent / "logs" / "agentic_chat_debug_raw.txt"
            debug_path.parent.mkdir(exist_ok=True)
            debug_path.write_text(response.content, encoding="utf-8")
            print(f"[DEBUG] raw content ({len(response.content)} chars) written to {debug_path}")
        return _error_turn(f"Agent response failed shape validation: {e}", error_type="invalid_response")

    return {
        "turn_type": turn_type,
        "narration": parsed.get("narration", ""),
        "payload": parsed.get("payload"),
        "requires_response": True,
    }
