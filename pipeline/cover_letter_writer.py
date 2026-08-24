# pipeline/cover_letter_writer.py
# Cover letter brief assembly node (generate_cover_letter_brief).
# Schematic reference: docs/cover_letter_construction_schematic.md §2, §2a, §4, §17
#
# This module assembles the source_facts candidate pool with enriched static fields
# and computes application-specific fields deterministically (no model call).
# It does NOT select stories, derive a thesis, or pre-build bridge/thesis constructs.
# Those are the Stage 1 planner's job.

from typing import Optional
from pipeline.inventory import _load_inventory as load_inventory, get_role_family_positioning
from pipeline.config_loader import load_all_configs
from pipeline.schemas import CoverLetterBriefSchema


# ==============================================================================
# SOURCE FACTS CANDIDATE POOL ASSEMBLY
# Reads every chapter's fact_pool from this user's master_inventory.yaml —
# not hardcoded to logistics_experience/franchise_ops_experience, since a
# different user's chapters point at entirely different fact_pool names.
# Includes static fields (stored in inventory) and computes application-specific
# fields deterministically from parsed_jd_requirements (no model call).
# Coverage requirement: at least 2 blocks per chapter with distinct mechanism arcs.
# ==============================================================================

def _build_source_facts(
    parsed_jd_requirements: Optional[dict] = None,
    role_family: Optional[str] = None,
    *,
    user_id: Optional[str] = None,
) -> tuple[list, bool, Optional[str]]:
    """
    Build enriched source_facts candidate pool from this user's inventory.
    Returns (source_facts, chapter_coverage_warning, chapter_coverage_notes).
    """
    from pipeline.inventory import get_chapters, get_facts_by_pool

    blocks = []

    # Fixed 2026-08-03: these read fields ("problem_statement"/"key_requirements")
    # that ParsedJD (pipeline/jd_parser.py) has never actually produced — the
    # real fields are job_summary/hard_requirements, already used correctly
    # elsewhere (retriever.py, gap_analyzer.py). This meant _compute_jd_match()
    # always received empty inputs and hit its early "no requirements" return,
    # for every user, on every real JD, independent of the Phase 1 item 5
    # keyword-category bug — found live while verifying that fix actually
    # takes effect in production.
    jd_problem = parsed_jd_requirements.get("job_summary", "") if parsed_jd_requirements else ""
    jd_requirements = parsed_jd_requirements.get("hard_requirements", []) if parsed_jd_requirements else []

    # Same theme-matching signals retriever.py::score_bullet_relevance()
    # uses for resume bullets — requirement_theme_map.yaml is shared/
    # global, preferred_themes is this user's own role_families.yaml.
    # Replaces the old hardcoded keyword-category scoring in
    # _compute_jd_match (internal design notes (not in this public copy)'s Self-Serve Profile Agent Phase 1
    # item 5 — that scoring was Joe's own target-role vocabulary, not
    # generic language).
    configs = load_all_configs(user_id=user_id)
    requirement_theme_map = configs.get("requirement_theme_map", {})
    preferred_themes = (
        configs.get("role_families", {}).get(role_family, {}).get("preferred_themes", [])
        if role_family else []
    )

    chapters = get_chapters(user_id=user_id)
    for chapter in chapters:
        fact_pool = chapter.get("fact_pool")
        if not fact_pool:
            continue
        for section in get_facts_by_pool(fact_pool, user_id=user_id):
            block = _build_block(
                section, chapter.get("id", fact_pool), jd_problem, jd_requirements,
                requirement_theme_map, preferred_themes, user_id=user_id,
            )
            if block:
                blocks.append(block)

    # Narrative Arc Synthesis, Layer 1 — selection-time competition
    # (2026-08-05). Arc blocks are appended to the same pool the writer
    # actually reads (this is the real, effective merge point — the
    # writer picks its proof block from this ranked list, not from a
    # single deterministic pick computed elsewhere). Each arc gets its
    # own jd_match_score via the same _compute_jd_match used for facts,
    # so a strong arc can rank above every one of its own member facts
    # without needing anything special — "competing on equal footing," as
    # designed, not a separate preference mechanism.
    for arc_block in _build_arc_blocks(chapters, jd_problem, jd_requirements,
                                        requirement_theme_map, preferred_themes, user_id=user_id):
        blocks.append(arc_block)

    # Coverage check: need at least 2 distinct mechanism arcs per chapter
    chapter_coverage_warning = False
    chapter_coverage_notes = None

    for chapter in chapters:
        chapter_id = chapter.get("id", "")
        chapter_blocks = [b for b in blocks if b["context"] == chapter_id and b.get("mechanism_arc")]
        if len(chapter_blocks) < 2:
            chapter_coverage_warning = True
            note = (
                f"{chapter.get('label', chapter_id)} chapter: only {len(chapter_blocks)} "
                "block(s) with mechanism_arc. Planner may have limited selection. "
                "Recommend calibration mode."
            )
            chapter_coverage_notes = (
                f"{chapter_coverage_notes} | {note}" if chapter_coverage_notes else note
            )

    return blocks, chapter_coverage_warning, chapter_coverage_notes


def _build_block(
    section: dict,
    context: str,
    jd_problem: str,
    jd_requirements: list,
    requirement_theme_map: Optional[dict] = None,
    preferred_themes: Optional[list] = None,
    *,
    user_id: Optional[str] = None,
) -> Optional[dict]:
    """
    Assemble one source_facts block with static and application-specific fields.
    Returns None if block has no usable content.
    """
    block_id = section.get("id", "")
    if not block_id:
        return None

    verified_facts = section.get("verified_facts", [])
    verified_metrics = section.get("verified_metrics", [])
    if not verified_facts and not verified_metrics:
        return None

    safe_phrasing = section.get("safe_phrasing", "")
    if isinstance(safe_phrasing, list):
        safe_phrasing = " ".join(safe_phrasing)

    # Static fields — from inventory
    block = {
        "source_block_id": block_id,
        "context": context,
        "title": section.get("title", ""),
        "verified_facts": verified_facts,
        "verified_metrics": verified_metrics,
        "safe_phrasing": safe_phrasing,
        "avoid": section.get("avoid", []),
        "mechanism_arc": section.get("mechanism_arc", ""),
        "narrative_anchor": section.get("narrative_anchor", ""),
        "claim_risk": section.get("claim_risk", "low"),
        "narrative_anchor_strength": section.get("narrative_anchor_strength", "medium"),
        "themes": section.get("themes", []),
    }

    # Narrative Arc Synthesis, Layer 2 — enrichment-time overlay
    # (2026-08-05). If this fact is a member of a stored arc, its
    # connective_synthesis is attached here so it reaches the writer
    # regardless of which fact the model ends up picking as primary
    # proof — the model chooses from this whole ranked pool
    # (jd_match_score) rather than a single deterministic pick, so
    # enrichment has to travel with every candidate fact, not just one
    # precomputed "winner". Never verbatim-checked (same trust tier as
    # narrative_anchor) — it's cross-fact synthesis, not a quote.
    arc_context = _build_arc_context(block_id, user_id=user_id)
    if arc_context:
        block["arc_context"] = arc_context

    # Application-specific fields — computed deterministically
    jd_match_score, jd_match_notes, matched_requirements = _compute_jd_match(
        block, jd_problem, jd_requirements,
        requirement_theme_map or {}, preferred_themes or [],
    )
    block["jd_match_score"] = jd_match_score
    block["jd_match_notes"] = jd_match_notes
    block["matched_jd_requirements"] = matched_requirements

    return block


def _build_arc_context(fact_id: str, *, user_id: Optional[str] = None) -> str:
    """
    Return the connective synthesis of any stored arc(s) this fact
    belongs to, joined into one string — empty string if none. A fact
    could in principle belong to more than one arc; each is labeled by
    its own title rather than silently concatenated unlabeled.
    """
    from pipeline.inventory import get_arcs_by_source_fact

    arcs = get_arcs_by_source_fact(fact_id, user_id=user_id)
    if not arcs:
        return ""
    return "\n\n".join(
        f"[{a.get('title', a.get('id', ''))}] {a.get('connective_synthesis', '')}"
        for a in arcs if a.get("connective_synthesis")
    )


def _build_arc_blocks(
    chapters: list,
    jd_problem: str,
    jd_requirements: list,
    requirement_theme_map: Optional[dict] = None,
    preferred_themes: Optional[list] = None,
    *,
    user_id: Optional[str] = None,
) -> list:
    """
    Build source_facts-shaped blocks from this user's stored arcs — the
    real Layer 1 merge point (see _build_source_facts's caller comment).
    Shaped like a fact block so the writer can treat it the same way,
    with two differences: `connective_synthesis` stands in for
    mechanism_arc/narrative_anchor (the arc's own already-synthesized
    throughline, not raw fact prose), and `source_evidence` (the arc's
    grounded per-fact excerpts) stands in for verified_facts.
    `is_arc: True` lets the prompt — and any future code — tell the two
    block shapes apart without guessing from field presence.
    """
    from pipeline.inventory import get_all_arcs

    chapter_by_id = {ch.get("id"): ch for ch in chapters}
    blocks = []
    for arc in get_all_arcs(user_id=user_id):
        arc_id = arc.get("id", "")
        connective_synthesis = arc.get("connective_synthesis", "")
        if not arc_id or not connective_synthesis:
            continue

        chapter_id = arc.get("chapter_id", "")
        chapter = chapter_by_id.get(chapter_id, {})

        block = {
            "source_block_id": arc_id,
            "context": chapter_id,
            "title": arc.get("title", ""),
            "verified_facts": [],
            "verified_metrics": arc.get("metrics", []),
            "safe_phrasing": "",
            "avoid": [],
            "mechanism_arc": "",
            "narrative_anchor": "",
            "connective_synthesis": connective_synthesis,
            "source_evidence": arc.get("source_evidence", []),
            "claim_risk": "low",
            "narrative_anchor_strength": "medium",
            "themes": arc.get("themes", []),
            "is_arc": True,
        }

        jd_match_score, jd_match_notes, matched_requirements = _compute_jd_match(
            block, jd_problem, jd_requirements,
            requirement_theme_map or {}, preferred_themes or [],
        )
        block["jd_match_score"] = jd_match_score
        block["jd_match_notes"] = jd_match_notes
        block["matched_jd_requirements"] = matched_requirements

        blocks.append(block)

    return blocks


def _compute_jd_match(
    block: dict,
    jd_problem: str,
    jd_requirements: list,
    requirement_theme_map: dict,
    preferred_themes: list,
) -> tuple[int, str, list]:
    """
    Deterministic JD matching. No model call.
    Returns (jd_match_score, jd_match_notes, matched_requirements).

    Mirrors retriever.py::score_bullet_relevance()'s design instead of a
    fixed keyword-category list — those 5 categories (decision/systems/
    alignment/execution/growth) were Joe's own target-role vocabulary
    (kpi/gtm/cross-functional/throughput/operator), not generic language,
    and produced near-zero real signal for other users' JDs (found live
    2026-08-02 against the second user's clinical-veterinary target roles —
    internal design notes (not in this public copy)'s Self-Serve Profile Agent Phase 1 item 5).

    Scoring:
    - Direct text overlap between the JD problem statement and this
      fact's own combined text
    - requirement_theme_map.yaml concept -> theme fallback (shared/
      global JD vocabulary, same map score_bullet_relevance() uses)
    - This user's own role_families.yaml preferred_themes alignment
    - Direct text overlap against individual JD requirements (unchanged)

    Arc blocks (2026-08-05) carry their content in `connective_synthesis`
    rather than mechanism_arc/narrative_anchor/verified_facts — included
    here so an arc scores on its own real content instead of an empty
    string, which would otherwise sink every arc to a near-zero score
    regardless of actual relevance.
    """
    score = 0
    notes = []
    matched = []

    if not jd_problem and not jd_requirements:
        return 0, "No JD requirements provided.", []

    # Normalize everything for comparison
    mechanism = block.get("mechanism_arc", "").lower()
    narrative = block.get("narrative_anchor", "").lower()
    connective = block.get("connective_synthesis", "").lower()
    facts_text = " ".join(str(f) for f in block.get("verified_facts", [])).lower()
    safe_text = block.get("safe_phrasing", "").lower()
    combined_block_text = f"{mechanism} {narrative} {connective} {facts_text} {safe_text}"
    themes = block.get("themes", [])

    jd_lower = jd_problem.lower()

    # --- Signal 1: direct text overlap with the JD problem statement ---
    jd_words = [w for w in jd_lower.split() if len(w) > 4]
    if any(w in combined_block_text for w in jd_words):
        score += 2
        notes.append("Direct language overlap with JD problem statement")

    # --- Signal 2: requirement_theme_map concept -> theme fallback ---
    for concept, concept_themes in requirement_theme_map.items():
        if concept in jd_lower and any(t in themes for t in concept_themes):
            score += 1
            notes.append(f"Theme match for: {concept}")

    # --- Signal 3: this user's role-family preferred_themes alignment ---
    if any(t in themes for t in preferred_themes):
        score += 1
        notes.append("Aligned with role family's preferred themes")

    # --- Signal 4: direct text overlap against individual JD requirements ---
    for req in jd_requirements:
        req_text = str(req).lower()
        if any(word in combined_block_text for word in req_text.split() if len(word) > 4):
            score += 1
            matched.append(str(req))

    note_str = "; ".join(notes) if notes else "No strong JD overlap detected."
    return score, note_str, matched


# ==============================================================================
# DEVELOPING SKILLS (gap-bridging source pool)
# ==============================================================================

def _build_developing_skills(*, user_id: Optional[str] = None) -> list:
    """
    Pull developing/fundamentals-level skills for this user.

    Fixed 2026-07-27: used to read master_inventory.yaml's
    tools_and_skills.developing — the same stale, pre-Phase-2 location
    fixed elsewhere for forbidden_tools/unsafe_claims (see
    internal design notes (not in this public copy)). The current equivalent is
    forbidden_claims.yaml's claimable_fundamentals (tools claimable at a
    bounded level, with approved_skill_phrases as the safe framing). For
    the second user this was silently returning [] — her one real
    claimable_fundamentals entry (research-support skills) was never
    reaching cover letter generation's {developing_skills} input at all.
    """
    from pipeline.config_loader import get_claimable_fundamentals
    fundamentals = get_claimable_fundamentals(user_id)
    result = []
    for item in fundamentals:
        result.append({
            "name": item.get("tool", ""),
            "level": "fundamentals",
            "safe_claim": item.get("approved_skill_phrases", []),
        })
    return result


def _select_gap_bridging_bullets(jd_text: str, *, user_id: Optional[str] = None) -> dict:
    """
    Deterministically selects which gap-bridging bullets apply to this JD,
    BEFORE any model call (M89, 2026-06-29). The writer/reviser never
    decides relevance — it only renders whatever this function selected,
    verbatim, with no judgment calls.

    Real bug this replaced: the old block had every bullet always
    included, with no mechanism to omit one based on JD relevance — an
    FP&A/DCF/M&A-modeling bullet got forced onto a Technical Support Ops
    JD with zero connection to corporate finance. The first fix attempt
    put the omission decision inside the writer prompt ("omit only if
    genuinely irrelevant"), which was rejected before building: that still
    let the model judge relevance mid-generation, the same failure mode
    that caused the bug in the first place. This function moves that
    decision to a deterministic pre-writer step instead — consistent with
    how resume skill selection already works (score_skill_relevance in
    resume_writer.py, M74), where the model never decides inclusion, it
    only renders what was already selected.

    Selection rule: a bullet is included if ANY of its trigger_terms
    appears (case-insensitive substring match) in jd_text. This applies
    uniformly regardless of a bullet's `inclusion` tier
    (default_include/conditional) — the tier is documentation of intent
    (which bullets are expected to almost always match a real ops JD vs.
    which are expected to often not apply), not a separate code path.
    default_include bullets carry deliberately broad trigger_terms lists
    so they realistically match almost every business-operations JD;
    conditional bullets (currently just financial_analysis) carry a
    narrow, specific list so they only fire when genuinely relevant.
    """
    inv = load_inventory(user_id)
    block = inv.get("cover_letter_rules", {}).get("gap_bridging_canonical_block", {})
    lead_sentence = block.get("lead_sentence", "").strip()
    bullets_config = block.get("bullets", [])
    jd_lower = (jd_text or "").lower()

    selected = []
    omitted = []
    for b in bullets_config:
        triggers = [t.lower() for t in b.get("trigger_terms", [])]
        matched = next((t for t in triggers if t in jd_lower), None)
        if matched:
            selected.append(b["text"])
        else:
            omitted.append({
                "id": b["id"],
                "text": b["text"],
                "reason": f"No trigger term matched in the JD (checked: {', '.join(b.get('trigger_terms', []))}).",
            })

    return {
        "lead_sentence": lead_sentence,
        "selected_bullets": selected,
        "omitted_bullets": omitted,
    }


# ==============================================================================
# RESUME CHAPTER SUMMARY (from approved retrieval manifest)
# ==============================================================================

def _build_resume_chapter_summary(manifest: Optional[dict]) -> tuple[Optional[dict], bool]:
    """
    Derive per-chapter bullet counts from an approved retrieval manifest.
    Returns (resume_chapter_summary, ai_chapter_prominent).

    resume_chapter_summary shape:
      {
        "counts": {"franchise_ops": 3, "logistics": 2, "ai_projects": 4},
        "dominant": ["ai_projects", "franchise_ops", "logistics"],   # sorted descending
      }

    ai_chapter_prominent: True if ai_projects has >= 2 bullets in the manifest.
    Returns (None, False) if manifest is absent or has no final_bullets.
    """
    if not manifest:
        return None, False

    final_bullets = manifest.get("final_bullets", [])
    if not final_bullets:
        return None, False

    counts: dict[str, int] = {}
    for b in final_bullets:
        chapter = b.get("chapter_id", "unknown")
        counts[chapter] = counts.get(chapter, 0) + 1

    dominant = sorted(counts, key=lambda c: counts[c], reverse=True)
    ai_prominent = counts.get("ai_projects", 0) >= 2

    return {"counts": counts, "dominant": dominant}, ai_prominent


# ==============================================================================
# ROLE FAMILY OVERLAY
# ==============================================================================

def _build_role_family_overlay(role_family: Optional[str], *, user_id: Optional[str] = None) -> dict:
    # role_family is already this user's real role_families.yaml key (e.g.
    # "veterinary_clinical_operations") by the time it reaches here — an
    # exact lookup via get_role_family_positioning(), not the fuzzy
    # word-overlap match against master_inventory.yaml's old, stale
    # role_family_positioning list this used to do directly.
    match = get_role_family_positioning(role_family, user_id=user_id) if role_family else None

    if not match:
        return {
            "role_family": role_family or "unknown",
            "positioning_note": (
                "No positioning guide found for this role family. "
                "Use a standard career-transition bridge."
            ),
            "emphasize": [],
        }

    return {
        "role_family": match.get("family", role_family),
        "positioning_note": match.get("best_positioning", ""),
        "emphasize": match.get("emphasize", []),
    }


# ==============================================================================
# COMPANY SPECIFICITY
# ==============================================================================

def _assess_company_specificity(company_name: str, cover_letter_type: str) -> tuple[str, bool, list]:
    if cover_letter_type == "high_priority":
        return (
            "missing",
            True,
            [
                f"high_priority cover letter for {company_name} requires company-specific "
                "application input before the planner runs. Add a 'company_application_note' "
                "to the application record and re-run generate_cover_letter_brief."
            ],
        )
    return "thin", False, []


# ==============================================================================
# JD PROBLEM STATEMENT EXTRACTION
# Pulls raw problem statement from parsed_jd_requirements if available.
# ==============================================================================

def _extract_jd_problem_statement(parsed_jd_requirements: Optional[dict]) -> str:
    if not parsed_jd_requirements:
        return ""
    # Try common field names the JD parser may use
    for field in ("problem_statement", "stated_problem", "jd_problem", "role_context"):
        val = parsed_jd_requirements.get(field, "")
        if val:
            return str(val)
    return ""


# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

def generate_cover_letter_brief(
    application_id: str,
    company_name: str,
    job_title: str,
    cover_letter_type: str,
    role_family: Optional[str] = None,
    parsed_jd_requirements: Optional[dict] = None,
    company_signal_type: Optional[str] = None,
    company_signal_text: Optional[str] = None,
    company_signal_source: Optional[str] = None,
    jd_text: str = "",
    retrieval_manifest: Optional[dict] = None,
    *,
    user_id: Optional[str] = None,
) -> CoverLetterBriefSchema:
    """
    Assemble the cover letter brief for the Stage 1 planner, for a specific
    user's inventory.
    Does not select stories, derive thesis, or pre-build bridge/thesis constructs.
    Output is consumed by plan_cover_letter (Stage 1).

    jd_text (M89, 2026-06-29): raw JD text, used only for deterministic
    gap-bridging bullet selection (_select_gap_bridging_bullets) - matched
    against trigger_terms, not passed to any model call here.
    """
    if cover_letter_type in ("none", "custom_prompt"):
        return CoverLetterBriefSchema(
            cover_letter_required=(cover_letter_type != "none"),
            cover_letter_type=cover_letter_type,
            strategy_version="v2_schematic_4.3",
            career_transition_required=False,
            source_facts=[],
            company_inputs={"company_name": company_name, "job_title": job_title},
            risk_controls=[],
            readiness_blockers=["custom_prompt type requires manual handling"] if cover_letter_type == "custom_prompt" else [],
            chapter_coverage_warning=False,
            manual_input_required=(cover_letter_type == "custom_prompt"),
            company_specificity_status="missing" if cover_letter_type == "custom_prompt" else "adequate",
            ready_for_draft=False,
        )

    source_facts, chapter_coverage_warning, chapter_coverage_notes = _build_source_facts(
        parsed_jd_requirements=parsed_jd_requirements,
        role_family=role_family,
        user_id=user_id,
    )

    resume_chapter_summary, ai_chapter_prominent = _build_resume_chapter_summary(retrieval_manifest)

    developing_skills = _build_developing_skills(user_id=user_id)
    role_family_overlay = _build_role_family_overlay(role_family, user_id=user_id)
    jd_problem_statement = _extract_jd_problem_statement(parsed_jd_requirements)

    company_specificity_status, manual_input_required, readiness_blockers = _assess_company_specificity(
        company_name, cover_letter_type
    )

    tone_rules = []  # tone rules now live in the schematic prompt files

    ready_for_draft = not manual_input_required

    return CoverLetterBriefSchema(
        cover_letter_required=True,
        cover_letter_type=cover_letter_type,
        strategy_version="v2_schematic_4.3",
        career_transition_required=True,
        source_facts=source_facts,
        jd_problem_statement=jd_problem_statement,
        parsed_jd_requirements=parsed_jd_requirements or {},
        company_inputs={
            "company_name": company_name,
            "job_title": job_title,
            "cover_letter_type": cover_letter_type,
            "company_signal_type": company_signal_type,
            "company_signal_text": company_signal_text,
            "company_signal_source": company_signal_source,
        },
        role_family=role_family,
        role_family_overlay=role_family_overlay,
        developing_skills=developing_skills,
        gap_bridging_canonical_block=_select_gap_bridging_bullets(jd_text, user_id=user_id),
        verified_skills=[],
        risk_controls=[],
        readiness_blockers=readiness_blockers,
        chapter_coverage_warning=chapter_coverage_warning,
        chapter_coverage_notes=chapter_coverage_notes,
        resume_chapter_summary=resume_chapter_summary,
        ai_chapter_prominent=ai_chapter_prominent,
        tone_rules=tone_rules,
        audit_requirements={},
        coverage_status="adequate" if not chapter_coverage_warning else "thin",
        coverage_warnings=[chapter_coverage_notes] if chapter_coverage_notes else [],
        manual_input_required=manual_input_required,
        company_specificity_status=company_specificity_status,
        ready_for_draft=ready_for_draft,
    )
