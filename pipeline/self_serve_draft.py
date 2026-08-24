# pipeline/self_serve_draft.py
# Self-Serve Profile Agent Phase 2 (2A) — AI-drafting for genuinely new
# content. Single input -> one structured draft in one call, using the
# same response_format structured-output mechanism already proven live
# in pipeline/agentic_chat_driver.py (Stage 2/3) — not a separate,
# looser prompt-and-parse approach.
#
# Draft only. Nothing here writes to the inventory — the caller reviews
# the draft, then applies it through the normal add_fact validated write
# path (pipeline/master_update_applier.py), same trust model as every
# other write in this app.

from pathlib import Path

from pipeline.model_caller import call_model

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "self_serve_draft_fact.md"
_BULLET_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "self_serve_draft_bullet.md"
_SKILL_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "self_serve_draft_skill.md"
_ARC_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "self_serve_draft_arc.md"

# Same bound as agentic_chat.py's _MAX_SOURCE_EVIDENCE_RETRIES — a
# separate, smaller in-process retry loop, not shared state, since this
# is a different caller of the same real grounding check.
_MAX_GROUNDING_RETRIES = 2

# theme_rationale is requested as an array of {theme, reason} pairs, not
# an open-keyed object — Anthropic's strict structured output requires
# additionalProperties: false on every object node (found live building
# agentic_chat_driver.py's _TURN_RESPONSE_SCHEMA), which rules out a
# dict with arbitrary theme-name keys. Converted to the real dict shape
# in _parse_fact_draft below.
_FACT_DRAFT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "self_serve_fact_draft",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "verified_facts": {"type": "array", "items": {"type": "string"}},
                # Kept separate from verified_facts (2026-08-03, found
                # while wiring tier grounding) — real facts already
                # carry a distinct verified_metrics field for structured
                # quantified data (confirmed against real data), but the
                # original draft schema had nowhere for a newly-drafted
                # fact to put one; it would have gotten folded into
                # verified_facts prose instead. Empty array when the raw
                # input genuinely has no quantified data — never invent
                # a number to fill this.
                "verified_metrics": {"type": "array", "items": {"type": "string"}},
                "mechanism_arc": {"type": "string"},
                "narrative_anchor": {"type": "string"},
                "themes": {"type": "array", "items": {"type": "string"}},
                "theme_rationale": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "theme": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["theme", "reason"],
                        "additionalProperties": False,
                    },
                },
                # Outcome-tier coaching (2026-08-03) — grounded in
                # verified_metrics where possible, not pure self-report;
                # see prompts/self_serve_draft_fact.md's tier framework.
                # Always present, not nullable: every draft gets
                # classified. upgrade_questions is an empty array (not
                # null) when there's nothing left to suggest — no
                # meaningful difference between "already excellent" and
                # "couldn't think of one" for the user, so one state
                # covers both rather than adding an unneeded null branch.
                "outcome_tier": {"type": "integer"},
                "upgrade_questions": {"type": "array", "items": {"type": "string"}},
                # F's sharpened nudge trigger (internal design notes (not in this public copy),
                # Section 3F) — a second signal alongside outcome_tier, not a
                # replacement for it. Only meaningful when outcome_tier >= 4:
                # distinguishes a tier-4 answer with real, specific, developable
                # detail (concrete enough that one added result would make it
                # bullet-worthy) from one that's genuinely too thin to build on.
                # Always present, same "no meaningful null state" reasoning as
                # outcome_tier itself.
                "bullet_potential": {"type": "boolean"},
            },
            "required": [
                "title", "verified_facts", "verified_metrics", "mechanism_arc",
                "narrative_anchor", "themes", "theme_rationale",
                "outcome_tier", "upgrade_questions", "bullet_potential",
            ],
            "additionalProperties": False,
        },
    },
}


def _get_candidate_themes(user_id: str) -> list[str]:
    """This user's own real theme vocabulary (from their bullets), so the
    draft prompt can be steered toward reuse over invention — same
    discipline the Phase 1 backfill used."""
    from pipeline.inventory import get_all_resume_bullets
    themes = {t for b in get_all_resume_bullets(user_id=user_id) for t in b.get("themes", [])}
    return sorted(themes)


def _parse_fact_draft(raw_json: str) -> dict:
    import json
    parsed = json.loads(raw_json)
    theme_rationale = {
        pair["theme"]: pair["reason"]
        for pair in parsed.get("theme_rationale", [])
    }
    return {
        "title": parsed.get("title", ""),
        "verified_facts": parsed.get("verified_facts", []),
        "verified_metrics": parsed.get("verified_metrics", []),
        "mechanism_arc": parsed.get("mechanism_arc", ""),
        "narrative_anchor": parsed.get("narrative_anchor", ""),
        "themes": parsed.get("themes", []),
        "theme_rationale": theme_rationale,
        "outcome_tier": parsed.get("outcome_tier"),
        "upgrade_questions": parsed.get("upgrade_questions", []),
        "bullet_potential": parsed.get("bullet_potential", False),
    }


def draft_fact(
    raw_input: str,
    chapter_label: str,
    *,
    gap_context: str = "",
    user_id: str,
) -> dict:
    """
    Draft one structured fact from a user's raw free-text idea. Returns
    the draft dict (title/verified_facts/verified_metrics/mechanism_arc/
    narrative_anchor/themes/theme_rationale/outcome_tier/
    upgrade_questions/bullet_potential) — not applied, not yet validated
    against the inventory. The caller is responsible for showing this to
    the user and, on accept, running it through the real add_fact write
    path.
    """
    candidate_themes = _get_candidate_themes(user_id)
    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
    prompt = prompt_template.format(
        raw_input=raw_input,
        chapter_label=chapter_label,
        candidate_themes=", ".join(candidate_themes) or "(none found)",
        gap_context=gap_context or "(none — free-form entry)",
    )

    response = call_model(
        node_name="self_serve_draft_entry",
        messages=[{"role": "user", "content": prompt}],
        application_id="self_serve_draft",
        response_format=_FACT_DRAFT_SCHEMA,
    )
    return _parse_fact_draft(response.content)


# ==============================================================================
# BULLET DRAFTING (2A-bullets) — synthesizes a bullet from 1+ existing
# facts. Every field nullable/required together, not omittable — same
# established pattern as _FACT_DRAFT_SCHEMA and agentic_chat_driver.py's
# _TURN_RESPONSE_SCHEMA. coherence_concern is the escape hatch: when
# populated, no real draft was produced and every other field is null —
# a plain nullable field, not the propose|clarify turn-type branching
# originally considered (that's chat-turn vocabulary; this is a
# single-shot call, same shape fact-drafting already is).
# ==============================================================================

_BULLET_DRAFT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "self_serve_bullet_draft",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": ["string", "null"]},
                "bullet": {"type": ["string", "null"]},
                "source_evidence": {
                    "type": ["array", "null"],
                    "items": {
                        "type": "object",
                        "properties": {
                            "fact_id": {"type": "string"},
                            "excerpt": {"type": "string"},
                        },
                        "required": ["fact_id", "excerpt"],
                        "additionalProperties": False,
                    },
                },
                "themes": {"type": ["array", "null"], "items": {"type": "string"}},
                "theme_rationale": {
                    "type": ["array", "null"],
                    "items": {
                        "type": "object",
                        "properties": {
                            "theme": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["theme", "reason"],
                        "additionalProperties": False,
                    },
                },
                "metrics": {"type": ["array", "null"], "items": {"type": "string"}},
                "outcome_tier": {"type": ["integer", "null"]},
                "coherence_concern": {"type": ["string", "null"]},
            },
            "required": [
                "title", "bullet", "source_evidence", "themes",
                "theme_rationale", "metrics", "outcome_tier", "coherence_concern",
            ],
            "additionalProperties": False,
        },
    },
}


def check_theme_overlap(fact_ids: list[str], *, user_id: str) -> bool:
    """
    Deterministic pre-check (2026-08-03) — cheap, no model call. True if
    the selected facts share at least one theme; False if zero overlap,
    a real signal worth a non-blocking warning before spending a model
    call on facts that likely don't cohere. Only meaningful with 2+
    facts — the caller should skip this entirely for a single-fact
    bullet, which has nothing to overlap against.
    """
    from pipeline.inventory import get_fact_by_id

    if len(fact_ids) < 2:
        return True
    theme_sets = [set(get_fact_by_id(fid, user_id=user_id).get("themes", []) or []) for fid in fact_ids]
    theme_sets = [s for s in theme_sets if s]
    if len(theme_sets) < 2:
        return True
    common = set.intersection(*theme_sets)
    return bool(common)


def _facts_block(facts: list[dict]) -> str:
    parts = []
    for f in facts:
        lines = [f"[{f.get('id', '')}] {f.get('title', '')}"]
        for vf in f.get("verified_facts", []) or []:
            lines.append(f"- {vf}")
        for vm in f.get("verified_metrics", []) or []:
            lines.append(f"- (metric) {vm}")
        if f.get("mechanism_arc"):
            lines.append(f"Mechanism: {f['mechanism_arc']}")
        if f.get("narrative_anchor"):
            lines.append(f"Why it mattered: {f['narrative_anchor']}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _fact_raw_material(f: dict) -> str:
    """One fact's full real text, as a single string — the corpus a
    source_evidence excerpt citing this fact must literally appear in."""
    return " ".join(
        (f.get("verified_facts") or [])
        + (f.get("verified_metrics") or [])
        + [f.get("mechanism_arc", ""), f.get("narrative_anchor", "")]
    )


def _parse_bullet_draft(raw_json: str) -> dict:
    import json
    parsed = json.loads(raw_json)
    theme_rationale = {
        pair["theme"]: pair["reason"]
        for pair in (parsed.get("theme_rationale") or [])
    }
    return {
        "title": parsed.get("title"),
        "bullet": parsed.get("bullet"),
        "source_evidence": parsed.get("source_evidence") or [],
        "themes": parsed.get("themes") or [],
        "theme_rationale": theme_rationale,
        "metrics": parsed.get("metrics") or [],
        "outcome_tier": parsed.get("outcome_tier"),
        "coherence_concern": parsed.get("coherence_concern"),
    }


def draft_bullet(
    fact_ids: list[str],
    chapter_label: str,
    *,
    user_id: str,
) -> dict:
    """
    Draft one bullet synthesized from 1+ existing facts. Returns a draft
    dict (title/bullet/source_evidence/themes/theme_rationale/metrics/
    outcome_tier/coherence_concern) — not applied. When the selected
    facts don't cohere into one proof point, coherence_concern explains
    why and every other field is None; the caller shows that instead of
    a bullet.

    Grounding is enforced, not just requested: source_evidence excerpts
    are verified against the real, exact text of the selected facts
    (pipeline/source_evidence.py — the same real mechanism proven for
    Stage 2/3, not a second implementation). A failed excerpt retries
    in-process with a corrective note, bounded at
    _MAX_GROUNDING_RETRIES, mirroring agentic_chat.py's
    _generate_verified_turn exactly — on exhaustion the draft is still
    returned (never silently dropped), with the unverified excerpts
    flagged in `grounding_warning` rather than trusted as checked.
    """
    from pipeline.inventory import get_fact_by_id
    from pipeline.source_evidence import verify_source_evidence

    facts = [get_fact_by_id(fid, user_id=user_id) for fid in fact_ids]
    facts = [f for f in facts if f]
    if not facts:
        raise ValueError("No valid facts selected.")

    candidate_themes = _get_candidate_themes(user_id)
    prompt_template = _BULLET_PROMPT_PATH.read_text(encoding="utf-8")
    base_prompt = prompt_template.format(
        facts_block=_facts_block(facts),
        chapter_label=chapter_label,
        candidate_themes=", ".join(candidate_themes) or "(none found)",
    )
    raw_materials = [_fact_raw_material(f) for f in facts]

    prompt = base_prompt
    draft = None
    for attempt in range(1, _MAX_GROUNDING_RETRIES + 1):
        response = call_model(
            node_name="self_serve_draft_entry",
            messages=[{"role": "user", "content": prompt}],
            application_id="self_serve_draft",
            response_format=_BULLET_DRAFT_SCHEMA,
        )
        draft = _parse_bullet_draft(response.content)

        if draft["coherence_concern"] is not None or not draft["source_evidence"]:
            return draft

        failures = verify_source_evidence({"source_evidence": draft["source_evidence"]}, raw_materials)
        if not failures:
            return draft

        if attempt >= _MAX_GROUNDING_RETRIES:
            draft["grounding_warning"] = failures
            return draft

        excerpt_lines = "\n".join(
            f"- fact_id: {f.get('fact_id', '(unknown)')} | excerpt: \"{(f.get('excerpt') or '')[:150]}\""
            for f in failures
        )
        prompt = base_prompt + (
            "\n\nSYSTEM CORRECTION NEEDED — the following source_evidence excerpt(s) in "
            f"your last draft did not match anything in the selected facts' real text "
            f"(attempt {attempt} of {_MAX_GROUNDING_RETRIES}):\n{excerpt_lines}\n"
            "Re-draft with a literal, verbatim excerpt from the fact text you were "
            "actually given — no paraphrase, no invented specifics. If you cannot find "
            "a real supporting excerpt for a claim, remove that claim from the bullet."
        )

    return draft


# ==============================================================================
# NARRATIVE ARC DRAFTING (2026-08-05) — synthesizes the connective
# throughline across 2+ related facts, for cover-letter generation only
# (never read by resume generation — see internal design notes (not in this public copy)'s "Narrative Arc
# Synthesis for Cover Letters"). Structurally close to draft_bullet, but
# the grounding model is deliberately two-tier, not all-verbatim like a
# bullet: source_evidence (per-fact excerpts) is verified the same way a
# bullet's is, but connective_synthesis — the prose actually threading
# the facts together — cannot be a verbatim substring of any single fact
# by construction, so it sits at the same trust tier as a fact's own
# narrative_anchor (the model's own judgment, only required non-empty,
# never checked against source text). Decided 2026-08-05: this synthesis
# should be medium-rich, not publish-ready — it feeds the existing
# judgment-attribution generation step rather than trying to be a cold
# one-shot final draft, and shouldn't spare detail since the downstream
# cover-letter generator is the one already constrained by word count.
# ==============================================================================

_ARC_DRAFT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "self_serve_arc_draft",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": ["string", "null"]},
                "connective_synthesis": {"type": ["string", "null"]},
                "source_evidence": {
                    "type": ["array", "null"],
                    "items": {
                        "type": "object",
                        "properties": {
                            "fact_id": {"type": "string"},
                            "excerpt": {"type": "string"},
                        },
                        "required": ["fact_id", "excerpt"],
                        "additionalProperties": False,
                    },
                },
                "themes": {"type": ["array", "null"], "items": {"type": "string"}},
                "theme_rationale": {
                    "type": ["array", "null"],
                    "items": {
                        "type": "object",
                        "properties": {
                            "theme": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["theme", "reason"],
                        "additionalProperties": False,
                    },
                },
                "metrics": {"type": ["array", "null"], "items": {"type": "string"}},
                "coherence_concern": {"type": ["string", "null"]},
            },
            "required": [
                "title", "connective_synthesis", "source_evidence", "themes",
                "theme_rationale", "metrics", "coherence_concern",
            ],
            "additionalProperties": False,
        },
    },
}


def _parse_arc_draft(raw_json: str) -> dict:
    import json
    parsed = json.loads(raw_json)
    theme_rationale = {
        pair["theme"]: pair["reason"]
        for pair in (parsed.get("theme_rationale") or [])
    }
    return {
        "title": parsed.get("title"),
        "connective_synthesis": parsed.get("connective_synthesis"),
        "source_evidence": parsed.get("source_evidence") or [],
        "themes": parsed.get("themes") or [],
        "theme_rationale": theme_rationale,
        "metrics": parsed.get("metrics") or [],
        "coherence_concern": parsed.get("coherence_concern"),
    }


def draft_arc(
    fact_ids: list[str],
    chapter_label: str,
    *,
    user_id: str,
) -> dict:
    """
    Draft one narrative arc synthesized from 2+ existing facts within the
    same chapter. Returns a draft dict (title/connective_synthesis/
    source_evidence/themes/theme_rationale/metrics/coherence_concern) —
    not applied. When the selected facts don't actually form one
    throughline, coherence_concern explains why and every other field is
    None, same escape hatch as draft_bullet.

    Grounding is two-tier, not all-verbatim (see module docstring above):
    source_evidence excerpts are verified against the real, exact text of
    the selected facts, same mechanism and same in-process retry loop as
    draft_bullet. connective_synthesis is never verified — by
    construction it's prose that spans multiple facts, so it can't be a
    verbatim substring of any single one.
    """
    from pipeline.inventory import get_fact_by_id
    from pipeline.source_evidence import verify_source_evidence

    if len(fact_ids) < 2:
        raise ValueError("Arcs need at least 2 facts to synthesize a connective narrative.")

    facts = [get_fact_by_id(fid, user_id=user_id) for fid in fact_ids]
    facts = [f for f in facts if f]
    if len(facts) < 2:
        raise ValueError("At least 2 valid facts are required.")

    candidate_themes = _get_candidate_themes(user_id)
    prompt_template = _ARC_PROMPT_PATH.read_text(encoding="utf-8")
    base_prompt = prompt_template.format(
        facts_block=_facts_block(facts),
        chapter_label=chapter_label,
        candidate_themes=", ".join(candidate_themes) or "(none found)",
    )
    raw_materials = [_fact_raw_material(f) for f in facts]

    prompt = base_prompt
    draft = None
    for attempt in range(1, _MAX_GROUNDING_RETRIES + 1):
        response = call_model(
            node_name="self_serve_draft_entry",
            messages=[{"role": "user", "content": prompt}],
            application_id="self_serve_draft",
            response_format=_ARC_DRAFT_SCHEMA,
        )
        draft = _parse_arc_draft(response.content)

        if draft["coherence_concern"] is not None or not draft["source_evidence"]:
            return draft

        failures = verify_source_evidence({"source_evidence": draft["source_evidence"]}, raw_materials)
        if not failures:
            return draft

        if attempt >= _MAX_GROUNDING_RETRIES:
            draft["grounding_warning"] = failures
            return draft

        excerpt_lines = "\n".join(
            f"- fact_id: {f.get('fact_id', '(unknown)')} | excerpt: \"{(f.get('excerpt') or '')[:150]}\""
            for f in failures
        )
        prompt = base_prompt + (
            "\n\nSYSTEM CORRECTION NEEDED — the following source_evidence excerpt(s) in "
            f"your last draft did not match anything in the selected facts' real text "
            f"(attempt {attempt} of {_MAX_GROUNDING_RETRIES}):\n{excerpt_lines}\n"
            "Re-draft with a literal, verbatim excerpt from the fact text you were "
            "actually given — no paraphrase, no invented specifics. If you cannot find "
            "a real supporting excerpt for a claim, remove that claim from source_evidence "
            "(connective_synthesis itself is not verbatim-checked and may stay as is)."
        )

    return draft


# ==============================================================================
# SKILL DRAFTING (2A-skills) — single-input, like facts (not multi-select
# like bullets): a skill can be a general capability claim not tied to one
# specific achievement. Skills are NOT chapter-scoped in the real schema
# (confirmed against skills_pool.yaml — no fact_pool/chapter field on any
# real entry), so unlike draft_fact/draft_bullet this takes no
# chapter_label. Optional linked_fact_id grounds the claim more strongly
# but isn't required; when given, its content is folded into the prompt
# for the model's own conceptual-overlap judgment — a softer LLM-advisory
# check, not source_evidence's mechanical verbatim-excerpt verification
# (justification is paraphrased free text in real data, not a quote).
# evidence_level is a distinct axis from outcome_tier: it's not asking
# "how quantified is the result" (skills often have no result to
# quantify), it's "how well-evidenced is this specific competency claim."
# resume_safe/active are deliberately NOT asked of the model — computed
# deterministically from evidence_level by the caller (accept endpoint),
# one source of truth instead of two fields that could drift apart.
# ==============================================================================

_SKILL_DRAFT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "self_serve_skill_draft",
        "schema": {
            "type": "object",
            "properties": {
                "display_phrase": {"type": "string"},
                "skill_type": {"type": "string", "enum": ["method", "tool", "technical", "domain"]},
                "tags": {"type": "array", "items": {"type": "string"}},
                "evidence_level": {"type": "string", "enum": ["light", "moderate", "strong"]},
                "justification": {"type": "string"},
                "linked_fact_id": {"type": ["string", "null"]},
                # Same "empty list, never forced" convention as facts'
                # upgrade_questions, but realistically 0-1 entries in
                # practice — evidence_level has no multi-rung ladder past
                # strong the way outcome_tier does, so this coaching loop
                # is expected to be shorter-lived, not a separate shape.
                "upgrade_questions": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "display_phrase", "skill_type", "tags", "evidence_level",
                "justification", "linked_fact_id", "upgrade_questions",
            ],
            "additionalProperties": False,
        },
    },
}


def _get_candidate_tags(user_id: str) -> list[str]:
    """This user's own real tag vocabulary (from their skills), for the
    same reuse-over-invention discipline _get_candidate_themes gives
    facts/bullets — a near-duplicate tag fragments matching instead of
    improving it."""
    from pipeline.config_loader import load_all_configs
    skills = load_all_configs(user_id=user_id)["skills_pool"].get("skills", [])
    tags = {t for s in skills for t in (s.get("tags") or [])}
    return sorted(tags)


def _parse_skill_draft(raw_json: str) -> dict:
    import json
    parsed = json.loads(raw_json)
    return {
        "display_phrase": parsed.get("display_phrase", ""),
        "skill_type": parsed.get("skill_type", ""),
        "tags": parsed.get("tags", []),
        "evidence_level": parsed.get("evidence_level", ""),
        "justification": parsed.get("justification", ""),
        "linked_fact_id": parsed.get("linked_fact_id"),
        "upgrade_questions": parsed.get("upgrade_questions", []),
    }


def draft_skill(
    raw_input: str,
    *,
    linked_fact_id: str = None,
    gap_context: str = "",
    user_id: str,
) -> dict:
    """
    Draft one structured skill entry from a user's raw free-text idea.
    Returns the draft dict (display_phrase/skill_type/tags/evidence_level/
    justification/linked_fact_id/upgrade_questions) — not applied, not
    yet validated against the inventory. If linked_fact_id is given, that
    fact's real content is included so the model can ground the claim
    more strongly (and echo linked_fact_id back); if not, the model may
    still set linked_fact_id to null and draft from the raw input alone.
    gap_context (2A-gap-seeded, 2026-08-04) is the JD requirement/question
    this skill is meant to help address, if drafted from a gap answer —
    same optional-context convention draft_fact already has, informs
    emphasis only, never invents claims the raw input doesn't support.
    """
    from pipeline.inventory import get_fact_by_id

    candidate_tags = _get_candidate_tags(user_id)
    linked_fact_block = "(none — no fact linked)"
    if linked_fact_id:
        fact = get_fact_by_id(linked_fact_id, user_id=user_id)
        if fact:
            linked_fact_block = f"[{fact.get('id', '')}] {_facts_block([fact])}"

    prompt_template = _SKILL_PROMPT_PATH.read_text(encoding="utf-8")
    prompt = prompt_template.format(
        raw_input=raw_input,
        candidate_tags=", ".join(candidate_tags) or "(none found)",
        linked_fact_block=linked_fact_block,
        linked_fact_id=linked_fact_id or "",
        gap_context=gap_context or "(none — free-form entry)",
    )

    response = call_model(
        node_name="self_serve_draft_entry",
        messages=[{"role": "user", "content": prompt}],
        application_id="self_serve_draft",
        response_format=_SKILL_DRAFT_SCHEMA,
    )
    return _parse_skill_draft(response.content)
