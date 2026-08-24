# pipeline/resume_writer.py
# Resume Draft 1 generator for the job application pipeline.
#
# V1: Deterministic assembly from retrieved source blocks.
#     Enforces resume format contract with word/char budgets.
#     Profile is a structured placeholder for V2 model generation.
#
# V2: Will call Claude Sonnet to generate profile and rewrite bullets
#     within the format contract while keeping the same output schema.
#
# Input:  RetrievalPackage dict, ApplicationPacket metadata, parsed JD
# Output: ResumeDraft dataclass with structured content and fit metadata

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import re
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.inventory import (
    _load_inventory,
    get_bullet_by_id,
    get_safe_tools,
    get_developing_tools,
    get_identity,
    get_role_family_positioning,
    get_chapters,
    resolve_chapter_role_title,
)
from pipeline.config_loader import load_all_configs
from pipeline.resume_styles import get_effective_style, join_label_body


# ==============================================================================
# RESUME FORMAT CONTRACT
# These limits are enforced in V1 and carried through to the renderer.
# Do not change these without updating the DOCX template to match.
# ==============================================================================

FORMAT_CONTRACT = {
    # Tightened 2026-06-26 (55 -> 45, added a 30-word floor) — 55 was too
    # generous in practice; Joe had to manually trim a generated profile
    # to fit the page on the first real submission. See
    # prompts/resume_writer.md's Validated Profile Example (36 words) and
    # prompts/resume_profile_writer.md for the actual target shape.
    # profile_max_chars calibrated against real data points (M72), not a
    # font-metrics guess: one reference profile rendered fine and never
    # flagged, another rendered one line too long despite being within
    # the word budget. True safe ceiling sits between those two; 330
    # leaves a little margin above the known-good value without creeping
    # toward the known-bad one. This is a heuristic on total length, not
    # a real line-wrap measurement — word-break positions matter too, so
    # it's not a hard guarantee. profile_max_words also lowered 45 -> 38
    # (Joe, 2026-06-26) to reduce how often generation needs a
    # character-budget regeneration pass at all, not just catch it after
    # the fact: at a typical business-prose average chars/word, 330 chars
    # works out to roughly 37-38 words, which is about where the word
    # ceiling and char ceiling stop fighting each other. min_words dropped to 28 to
    # keep the range from getting too narrow once the top end came down.
    "profile_min_words": 28,
    "profile_max_words": 38,
    "profile_max_chars": 330,
    "bullet_label_max_words": 6,
    "bullet_body_max_words": 28,
    "bullet_total_max_words": 35,
    "bullet_body_max_chars": 250,
    # Raised 2026-08-07 (target 9->15, max 11->18) so per-chapter caps can
    # give headroom (e.g. 6/6/6) without this global ceiling false-failing
    # a legitimate full selection before the render-time trim loop
    # (pipeline/nodes.py) gets a chance to do the real, page-fit-driven
    # trimming. See draft2_generator.py's has_fatal_violations check —
    # exceeding total_bullets_max blocks Draft 2 entirely, so this must
    # stay >= the real sum of per-user chapter max_bullets values, not
    # just the desired final on-page count.
    "total_bullets_target": 15,
    "total_bullets_max": 18,
    "skills_max_groups": 8,
    "skill_phrase_max_words": 6,
    "education_fixed": True,
}


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class BulletDraft:
    label: str
    text: str
    full_bullet: str
    word_count: int
    char_count: int
    label_word_count: int
    max_words: int
    max_chars: int
    over_budget: bool
    source_block_id: str
    source_fact_ids: list
    confidence: str
    section: str
    # Which mechanism produced 'label' — "explicit" (a real authored label
    # field), "colon" (split from the bullet text), or "title_fallback"
    # (substituted the inventory-organization 'title' field because
    # neither of the above was available). Only "explicit"/"colon" are a
    # real author-intended clause; the renderer needs this distinction to
    # know when it's safe to join inline (the resume format spec (removed from this public copy)
    # round 7/9) — a title-fallback label is a category tag, not a
    # grammatical clause, and joining it directly into the sentence with no
    # punctuation reads as broken regardless of which style is active.
    label_source: str = "title_fallback"

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "text": self.text,
            "full_bullet": self.full_bullet,
            "word_count": self.word_count,
            "char_count": self.char_count,
            "label_word_count": self.label_word_count,
            "max_words": self.max_words,
            "max_chars": self.max_chars,
            "over_budget": self.over_budget,
            "source_block_id": self.source_block_id,
            "source_fact_ids": self.source_fact_ids,
            "confidence": self.confidence,
            "section": self.section,
            "label_source": self.label_source,
        }


@dataclass
class ExperienceSection:
    role_title: str
    date_range: str
    bullets: list = field(default_factory=list)
    # This chapter's own id (e.g. "logistics", "franchise_ops") — carried
    # through explicitly so downstream consumers (the trim loop in
    # pipeline/nodes.py, independent_reviewer.py's section-allocation
    # check) never have to guess it back from the display title via
    # keyword matching, the same fragile pattern already removed from
    # pdf_renderer.py.
    section_id: str = ""
    # Employer/company name, distinct from role_title (which is the job
    # title + date, not the company). Optional — chapters without a
    # natural single employer (self-employment, military service) simply
    # leave this empty; pdf_renderer.py only renders a second line when
    # it's present. Found missing entirely 2026-08-01 comparing a real
    # render against the second user's actual reference resume, which shows the
    # employer on its own line under every job title.
    employer: str = ""

    def to_dict(self) -> dict:
        return {
            "role_title": self.role_title,
            "date_range": self.date_range,
            "bullets": [b.to_dict() for b in self.bullets],
            "section_id": self.section_id,
            "employer": self.employer,
        }


@dataclass
class ResumeDraft:
    # Profile
    profile: Optional[str]
    profile_status: str
    profile_inputs: dict
    profile_word_count: int
    profile_max_words: int
    profile_over_budget: bool

    # Experience
    experience_sections: list = field(default_factory=list)

    # Skills
    skills: list = field(default_factory=list)
    skills_count: int = 0
    skills_max: int = 8

    # Education
    education: str = ""

    # Metadata
    draft_version: int = 1
    total_bullets: int = 0
    target_bullets: int = 9
    format_contract: dict = field(default_factory=dict)
    rule_violations: list = field(default_factory=list)
    generation_notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "profile_status": self.profile_status,
            "profile_inputs": self.profile_inputs,
            "profile_word_count": self.profile_word_count,
            "profile_max_words": self.profile_max_words,
            "profile_over_budget": self.profile_over_budget,
            "experience_sections": [s.to_dict() for s in self.experience_sections],
            "skills": self.skills,
            "skills_count": self.skills_count,
            "skills_max": self.skills_max,
            "education": self.education,
            "draft_version": self.draft_version,
            "total_bullets": self.total_bullets,
            "target_bullets": self.target_bullets,
            "format_contract": self.format_contract,
            "rule_violations": self.rule_violations,
            "generation_notes": self.generation_notes,
        }


# ==============================================================================
# TEXT UTILITIES
# ==============================================================================

def count_words(text: str) -> int:
    """Count words in a string."""
    return len(text.split()) if text else 0


def count_chars(text: str) -> int:
    """Count characters in a string."""
    return len(text) if text else 0


def contains_em_dash(text: str) -> bool:
    """Check for em dashes."""
    return "—" in text or " -- " in text


def contains_forbidden_tool(text: str, forbidden_tools: list) -> Optional[str]:
    """Return the first forbidden tool found in text, or None."""
    text_lower = text.lower()
    for tool in forbidden_tools:
        if tool.lower() in text_lower:
            return tool
    return None


def contains_forbidden_phrase(text: str, forbidden_phrases: list) -> Optional[str]:
    """Return the first forbidden phrase found in text, or None."""
    text_lower = text.lower()
    for phrase in forbidden_phrases:
        if phrase.lower() in text_lower:
            return phrase
    return None


def split_bullet(bullet_text: str) -> tuple[str, str]:
    """
    Split a bullet into label and body at the first colon.
    Returns (label, body). If no colon found, returns ('', full_text).
    """
    if ":" in bullet_text:
        parts = bullet_text.split(":", 1)
        return parts[0].strip(), parts[1].strip()
    return "", bullet_text.strip()


# ==============================================================================
# RULE VIOLATION BUILDER
# ==============================================================================

def make_violation(
    severity: str,
    violation_type: str,
    location: str,
    detail: str,
    suggested_fix: str = "",
) -> dict:
    return {
        "severity": severity,
        "type": violation_type,
        "location": location,
        "detail": detail,
        "suggested_fix": suggested_fix,
    }


# ==============================================================================
# PROFILE PLACEHOLDER BUILDER
# ==============================================================================

def build_profile_placeholder(
    role_family: str,
    job_title: str,
    parsed_jd: dict,
    *,
    user_id: Optional[str] = None,
) -> dict:
    """
    Build a structured profile placeholder for V2 model generation.
    Does not generate actual profile text in V1.
    """
    from pipeline.config_loader import get_profile_themes
    themes = get_profile_themes(role_family, user_id) if role_family else []

    # Extract key JD signals from parsed requirements
    keywords = parsed_jd.get("keywords", [])
    responsibilities = parsed_jd.get("responsibilities", [])
    key_signals = keywords[:5] if keywords else []
    if not key_signals and responsibilities:
        key_signals = [r[:40] for r in responsibilities[:3]]

    return {
        "profile": None,
        "profile_status": "requires_model_generation",
        "profile_inputs": {
            "role_family": role_family,
            "target_title": job_title,
            "core_themes": themes[:5],
            "key_jd_signals": key_signals,
            "min_words": FORMAT_CONTRACT["profile_min_words"],
            "max_words": 45 if role_family == "ai_enablement" else FORMAT_CONTRACT["profile_max_words"],
            "max_chars": FORMAT_CONTRACT["profile_max_chars"],
            "instructions": (
                "Write a 2-sentence profile, 28-38 words. "
                "First sentence: establish operator identity and years of experience across "
                "core competencies. Second sentence: 3-4 specific strengths drawn from "
                "the JD signals and core themes. No em dashes. No generic filler. "
                "Direct and operator-focused."
            ),
        },
        "profile_word_count": 0,
        "profile_max_words": 45 if role_family == "ai_enablement" else FORMAT_CONTRACT["profile_max_words"],
        "profile_over_budget": False,
    }


# ==============================================================================
# BULLET BUILDER
# ==============================================================================

def build_bullet_draft(
    block: dict,
    forbidden_tools: list,
    forbidden_phrases: list,
    violations: list,
    *,
    user_id: Optional[str] = None,
) -> BulletDraft:
    """
    Build a BulletDraft from a selected block.
    Checks format contract and logs violations.
    """
    block_id = block.get("block_id", "")
    section = block.get("section", "unknown")
    confidence = block.get("relevance_reason", "")
    source_facts = block.get("source_facts", [])

    # Get the full bullet text from inventory
    inventory_bullet = get_bullet_by_id(block_id, user_id=user_id)
    if not inventory_bullet:
        violations.append(make_violation(
            severity="fail",
            violation_type="missing_source_block",
            location=block_id,
            detail=f"Block ID {block_id} not found in master inventory.",
            suggested_fix="Check master_inventory.yaml bullet bank.",
        ))
        return BulletDraft(
            label="[MISSING BLOCK]",
            text=f"Block {block_id} not found in inventory.",
            full_bullet=f"[MISSING BLOCK]: Block {block_id} not found.",
            word_count=0, char_count=0, label_word_count=0,
            max_words=FORMAT_CONTRACT["bullet_body_max_words"],
            max_chars=FORMAT_CONTRACT["bullet_body_max_chars"],
            over_budget=False,
            source_block_id=block_id,
            source_fact_ids=source_facts,
            confidence="unknown",
            section=section,
        )

    full_text = inventory_bullet.get("bullet", "")
    explicit_label = (inventory_bullet.get("label") or "").strip()

    if explicit_label:
        # Explicit label field wins outright — 'bullet' holds the body only,
        # not label+body combined. Precedence over both fallbacks below is
        # deliberate: round 7 of the resume format spec (removed from this public copy) found
        # that colon-less bullets (all of Joe's real bullets, confirmed)
        # fall through to using the bullet's internal 'title' as the bold
        # label today — an explicit label field has to outrank that
        # fallback too, not just the colon-split, or it would be silently
        # overridden by the exact behavior it exists to replace.
        label, body = explicit_label, full_text
        label_source = "explicit"
    else:
        label, body = split_bullet(full_text)
        label_source = "colon"
        # If no colon found use title as label
        if not label:
            label = inventory_bullet.get("title", "")
            body = full_text
            label_source = "title_fallback"

    style = get_effective_style(user_id)
    full_bullet = join_label_body(label, body, style, label_source)

    # Word and char counts. Shape-aware per the resume format spec (removed from this public copy)
    # §3.4: "unified" (Joe's v2 format) checks label+body together against
    # one combined budget, since the bolded portion is a full sentence
    # clause, not a short category tag — checking body alone would
    # undercount by however many words sit in the label. "label_body_split"
    # (every other user today, and Joe until his config opts into the v2
    # preset) is byte-identical to the existing behavior.
    label_words = count_words(label)
    body_words = count_words(body)
    body_chars = count_chars(body)
    max_words = FORMAT_CONTRACT["bullet_body_max_words"]
    max_chars = FORMAT_CONTRACT["bullet_body_max_chars"]

    if style.bullet_length_shape == "unified":
        total_words = label_words + body_words
        total_chars = count_chars(label) + body_chars
        max_words = style.bullet_unified_max_words
        max_chars = style.bullet_unified_max_chars
        over_budget = (
            total_words > max_words or
            total_chars > max_chars
        )
        if over_budget:
            violations.append(make_violation(
                severity="warning",
                violation_type="bullet_over_budget",
                location=block_id,
                detail=(
                    f"Bullet (label+body) is {total_words} words / "
                    f"{total_chars} chars. Max is "
                    f"{max_words} words / {max_chars} chars."
                ),
                suggested_fix="Compress. Flag for human review.",
            ))
    else:
        over_budget = (
            body_words > max_words or
            body_chars > max_chars
        )

        if over_budget:
            violations.append(make_violation(
                severity="warning",
                violation_type="bullet_over_budget",
                location=block_id,
                detail=(
                    f"Bullet body is {body_words} words / {body_chars} chars. "
                    f"Max is {FORMAT_CONTRACT['bullet_body_max_words']} words / "
                    f"{FORMAT_CONTRACT['bullet_body_max_chars']} chars."
                ),
                suggested_fix="V2 model will compress. Flag for human review.",
            ))

        if label_words > FORMAT_CONTRACT["bullet_label_max_words"]:
            violations.append(make_violation(
                severity="warning",
                violation_type="label_too_long",
                location=block_id,
                detail=f"Bullet label is {label_words} words. Max is "
                       f"{FORMAT_CONTRACT['bullet_label_max_words']}.",
                suggested_fix="Shorten label before final render.",
            ))

    if contains_em_dash(full_bullet):
        violations.append(make_violation(
            severity="fail",
            violation_type="em_dash_detected",
            location=block_id,
            detail="Em dash detected in bullet text.",
            suggested_fix="Remove em dash before render.",
        ))

    forbidden_tool = contains_forbidden_tool(full_bullet, forbidden_tools)
    if forbidden_tool:
        violations.append(make_violation(
            severity="fail",
            violation_type="forbidden_tool_in_bullet",
            location=block_id,
            detail=f"Forbidden tool '{forbidden_tool}' found in bullet.",
            suggested_fix="Remove or replace with approved tool claim.",
        ))

    return BulletDraft(
        label=label,
        text=body,
        full_bullet=full_bullet,
        word_count=body_words,
        char_count=body_chars,
        label_word_count=label_words,
        max_words=max_words,
        max_chars=max_chars,
        over_budget=over_budget,
        source_block_id=block_id,
        source_fact_ids=source_facts,
        confidence=confidence,
        section=section,
        label_source=label_source,
    )


# ==============================================================================
# SKILLS BUILDER
# Pool moved to this user's own skills_pool.yaml (M74) — one shared pool scored
# per-JD instead of a fixed list per role_family. See
# score_skill_relevance() for the selection logic.
# ==============================================================================

def score_skill_relevance(skill: dict, jd_keywords: list, jd_responsibilities: list,
                           selected_bullets_text: str, role_family: str = None) -> float:
    """
    Three signals, not one (Joe, 2026-06-26): JD relevance alone isn't
    how skills actually got selected across his real applications — he
    used skills to plug gaps the bullets didn't cover, and domain-baseline
    skills show up almost every time for their primary role family.

    1. JD relevance: tag overlap against JD keywords/responsibilities.
    2. Gap-fill adjustment: boosts a JD-relevant skill the bullets don't
       already demonstrate; reduces a skill the bullets already cover
       heavily (redundant, not adding new information).
    3. Baseline floor: family-aware — each skill declares which role
       families give it a floor score and at what level. A BizOps baseline
       skill (SQL) gets no floor on an ai_enablement JD; an AI workflow
       skill gets no floor on a pure bizops JD. Hybrid roles are handled
       by setting cross-family floors at a lower level in the skill config.
    """
    tags = [t.lower() for t in skill.get("tags", [])]
    if not tags:
        family_floors = skill.get("baseline_by_family", {})
        return family_floors.get(role_family, 0.0) if role_family else 0.0

    jd_text = " ".join(jd_keywords + jd_responsibilities).lower()
    bullets_text = selected_bullets_text.lower()

    jd_hits = sum(1 for tag in tags if tag in jd_text)
    jd_score = jd_hits / len(tags)

    bullet_hits = sum(1 for tag in tags if tag in bullets_text)
    bullet_coverage = bullet_hits / len(tags)

    # JD wants it, bullets don't show it → real gap, boost.
    # JD wants it and bullets already show it → redundant, shrinks toward zero.
    gap_adjustment = jd_score * (1 - bullet_coverage)

    score = 0.6 * jd_score + 0.4 * gap_adjustment

    # Apply family-aware baseline floor
    family_floors = skill.get("baseline_by_family", {})
    floor = family_floors.get(role_family, 0.0) if role_family else 0.0
    score = max(score, floor)

    return score


def build_skills_section(
    parsed_jd: dict,
    selected_bullets_text: str,
    violations: list,
    *,
    user_id: Optional[str] = None,
) -> list[str]:
    """
    Selects the best 8 skills for THIS specific JD from a single shared
    pool (this user's skills_pool.yaml), not a fixed per-role-family list —
    Joe's real applications show skills crossing role-family boundaries
    fluidly based on what the specific posting and bullets need, not
    locked to a smaller per-family set (M74). See
    score_skill_relevance() for the actual selection logic.
    """
    from pipeline.config_loader import load_all_configs
    raw_pool = load_all_configs(user_id=user_id)["skills_pool"].get("skills", [])
    pool = [s for s in raw_pool if s.get("active", True) and s.get("resume_safe", True)]

    jd_keywords = parsed_jd.get("keywords", []) or []
    jd_responsibilities = parsed_jd.get("responsibilities", []) or []
    role_family = parsed_jd.get("role_family") or None

    scored = [
        (score_skill_relevance(skill, jd_keywords, jd_responsibilities, selected_bullets_text, role_family), skill)
        for skill in pool
    ]
    # Stable sort: ties keep the pool's original order rather than
    # whatever order happens to fall out of an unstable sort, so results
    # are reproducible across runs with identical inputs.
    scored.sort(key=lambda pair: pair[0], reverse=True)

    skills = [skill.get("display_phrase") or skill.get("phrase", "") for _, skill in scored[:FORMAT_CONTRACT["skills_max_groups"]]]

    # Validate skill phrase lengths
    for skill in skills:
        word_count = count_words(skill)
        if word_count > FORMAT_CONTRACT["skill_phrase_max_words"] * 2:
            violations.append(make_violation(
                severity="warning",
                violation_type="skill_phrase_too_long",
                location="skills_section",
                detail=f"Skill phrase '{skill}' is {word_count} words.",
                suggested_fix="Shorten skill phrase for one-page fit.",
            ))

    return skills


# ==============================================================================
# MAIN DRAFT 1 GENERATION FUNCTION
# ==============================================================================

def generate_draft_1(
    parsed_jd: dict,
    retrieval_package: dict,
    job_title: str,
    company_name: str,
    salary_min: Optional[float] = None,
    salary_max: Optional[float] = None,
    *,
    user_id: Optional[str] = None,
) -> ResumeDraft:
    """
    Generate Resume Draft 1 from the retrieved source package, for a
    specific user's inventory.

    V1: Deterministic assembly. Profile is a structured placeholder.
        Bullets are used verbatim from inventory. Format contract enforced.
    V2: Claude Sonnet generates profile and rewrites bullets within the
        format contract. Same ResumeDraft output schema.

    Args:
        parsed_jd:         Output dict from jd_parser.parse_jd()
        retrieval_package: Output dict from retriever.retrieve_source_blocks()
        job_title:         The job title from the posting
        company_name:      The company name
        salary_min:        Optional salary minimum
        salary_max:        Optional salary maximum
        user_id:           Whose inventory/config to generate this draft from

    Returns:
        ResumeDraft dataclass with all sections populated.
    """
    configs = load_all_configs(user_id=user_id)
    forbidden_config = configs["forbidden_claims"]
    identity = get_identity(user_id=user_id)

    forbidden_tools = [
        e["tool"] for e in forbidden_config.get("forbidden_tools", [])
    ]
    forbidden_phrases = forbidden_config.get(
        "forbidden_phrases", {}
    ).get("generic_filler", [])

    role_family = parsed_jd.get("role_family") or None
    violations = []
    generation_notes = []

    # --- Profile placeholder ---
    profile_data = build_profile_placeholder(role_family, job_title, parsed_jd, user_id=user_id)

    # --- Select and trim bullets to format contract ---
    selected_blocks = retrieval_package.get("selected_resume_blocks", [])
    slot_allocation = retrieval_package.get("slot_allocation", {})

    # This user's own chapters — not a fixed 3-section list. display_order
    # controls resume section ordering (lower = higher on page).
    chapters = get_chapters(user_id=user_id)

    # Group blocks by section and trim to slot allocation targets
    blocks_by_section: dict = {}
    for chapter in chapters:
        section_id = chapter.get("id", "")
        ch_cfg = slot_allocation.get(section_id, {})
        max_b = ch_cfg.get("max_bullets") or ch_cfg.get("target")
        section_blocks = [b for b in selected_blocks if b.get("section") == section_id]
        blocks_by_section[section_id] = section_blocks[:max_b] if max_b else section_blocks

    total_bullets = sum(len(v) for v in blocks_by_section.values())

    if total_bullets != FORMAT_CONTRACT["total_bullets_target"]:
        generation_notes.append(
            f"Total bullets: {total_bullets} "
            f"(target: {FORMAT_CONTRACT['total_bullets_target']}). "
            f"Retrieval provided {len(selected_blocks)} candidates."
        )

    # --- Build experience sections dynamically, ordered by display_order ---
    experience_sections = []
    for chapter in sorted(chapters, key=lambda c: c.get("display_order", 0)):
        section_id = chapter.get("id", "")
        section_blocks = blocks_by_section.get(section_id, [])
        if not section_blocks:
            continue

        raw_title = resolve_chapter_role_title(chapter, role_family)
        # Split "Role Title | Date Range" into parts
        if " | " in raw_title:
            role_title_part, date_part = raw_title.split(" | ", 1)
        else:
            role_title_part, date_part = raw_title, ""

        section = ExperienceSection(
            role_title=role_title_part, date_range=date_part, section_id=section_id,
            employer=chapter.get("employer", ""),
        )
        for block in section_blocks:
            bullet = build_bullet_draft(block, forbidden_tools, forbidden_phrases, violations, user_id=user_id)
            section.bullets.append(bullet)
        experience_sections.append(section)

    # --- Build skills section ---
    all_bullets = [b for sec in experience_sections for b in sec.bullets]
    selected_bullets_text = " ".join(b.full_bullet for b in all_bullets)
    skills = build_skills_section(parsed_jd, selected_bullets_text, violations, user_id=user_id)

    # --- Education ---
    # education is its own top-level inventory key, not nested under
    # identity — this previously read identity.get("education", {}), which
    # is always empty, so the hardcoded fallback strings below were the
    # only values ever produced (silently correct for Joe only because
    # they happened to match his real data byte-for-byte).
    inv = _load_inventory(user_id)
    edu = inv.get("education", {})
    education = " / ".join(
        p for p in (edu.get("institution", ""), edu.get("degree", ""), edu.get("years", "")) if p
    )

    # --- Final bullet count violation check ---
    if total_bullets > FORMAT_CONTRACT["total_bullets_max"]:
        violations.append(make_violation(
            severity="fail",
            violation_type="too_many_bullets",
            location="experience_sections",
            detail=f"Total bullets {total_bullets} exceeds max "
                   f"{FORMAT_CONTRACT['total_bullets_max']}.",
            suggested_fix="Reduce bullet count before render.",
        ))

    # --- Assemble final draft ---
    draft = ResumeDraft(
        profile=profile_data["profile"],
        profile_status=profile_data["profile_status"],
        profile_inputs=profile_data["profile_inputs"],
        profile_word_count=profile_data["profile_word_count"],
        profile_max_words=profile_data["profile_max_words"],
        profile_over_budget=profile_data["profile_over_budget"],
        experience_sections=experience_sections,
        skills=skills,
        skills_count=len(skills),
        skills_max=FORMAT_CONTRACT["skills_max_groups"],
        education=education,
        draft_version=1,
        total_bullets=total_bullets,
        target_bullets=FORMAT_CONTRACT["total_bullets_target"],
        format_contract=FORMAT_CONTRACT,
        rule_violations=violations,
        generation_notes=generation_notes,
    )

    return draft