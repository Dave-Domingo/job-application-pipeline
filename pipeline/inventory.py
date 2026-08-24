# pipeline/inventory.py
# Reads each user's master_inventory.yaml and exposes clean retrieval
# functions for every pipeline node that needs experience facts, resume
# bullets, safe metrics, forbidden claims, and positioning rules.
#
# This is the single access point for master inventory data.
# All nodes import from here. Never read master_inventory.yaml directly.
# When master_inventory.yaml is updated, these functions reflect the change
# automatically with no code changes needed.
#
# Every function takes an optional trailing `user_id` keyword argument.
# Omitting it falls back to PIPELINE_DEFAULT_USER with a warning — the same
# transitional pattern already used in pipeline/nodes.py's route_branch().
# Callers that know which user they're serving should pass user_id
# explicitly rather than relying on the default.

import logging
import yaml
from pathlib import Path

from pipeline.paths import get_user_inventory_path, PIPELINE_DEFAULT_USER

logger = logging.getLogger(__name__)

# Keyed by user_id — a global, unkeyed cache would return the first-loaded
# user's data for every subsequent call regardless of which user_id was
# requested.
_inventory_cache: dict[str, dict] = {}


def _resolve_user_id(user_id: str | None) -> str:
    if user_id:
        return user_id
    logger.warning(
        "[inventory] user_id not provided — defaulting to "
        f"'{PIPELINE_DEFAULT_USER}'. Pass user_id explicitly when the "
        "caller knows which user it's serving."
    )
    return PIPELINE_DEFAULT_USER


def invalidate_cache(user_id: str | None = None) -> None:
    """
    Clear the inventory cache. Call after any write to a user's
    master_inventory.yaml. If user_id is given, clears only that user's
    entry; otherwise clears the whole cache.
    """
    global _inventory_cache
    if user_id:
        _inventory_cache.pop(user_id, None)
    else:
        _inventory_cache = {}


def _load_inventory(user_id: str | None = None) -> dict:
    """Load and cache the master inventory YAML for a specific user."""
    resolved = _resolve_user_id(user_id)
    if resolved in _inventory_cache:
        return _inventory_cache[resolved]

    inventory_path = get_user_inventory_path(resolved)

    with open(inventory_path, "r", encoding="utf-8") as f:
        _inventory_cache[resolved] = yaml.safe_load(f)

    return _inventory_cache[resolved]


# ==============================================================================
# IDENTITY AND POSITIONING
# ==============================================================================

def get_identity(*, user_id: str | None = None) -> dict:
    """Return the user's contact and identity facts."""
    inv = _load_inventory(user_id)
    return inv.get("identity", {})


def get_education(*, user_id: str | None = None) -> dict:
    """Return the user's education (institution/degree/years) — its own
    top-level inventory key, not nested under identity."""
    inv = _load_inventory(user_id)
    return inv.get("education", {})


def get_licenses(*, user_id: str | None = None) -> list:
    """Return the user's licenses/certifications — a flat list of display
    strings, its own top-level inventory key. Empty for a user who has
    none (most, today); pdf_renderer.py only renders the Licenses
    section when this is non-empty."""
    inv = _load_inventory(user_id)
    return inv.get("licenses", []) or []


def get_positioning_thesis(*, user_id: str | None = None) -> dict:
    """Return the core positioning thesis and recurring themes."""
    inv = _load_inventory(user_id)
    return inv.get("positioning", {})


def _role_family_to_old_positioning_shape(key: str, data: dict) -> dict:
    """Adapt a role_families.yaml family entry to the old
    {family, best_positioning, emphasize} shape both live callers expect,
    so neither caller needed to change its own field names."""
    positioning = data.get("positioning", "")
    return {
        "family": key,
        "best_positioning": positioning.strip() if isinstance(positioning, str) else "",
        "emphasize": data.get("preferred_themes", []),
    }


def get_role_family_positioning(family_name: str = None, *, user_id: str | None = None):
    """
    Return positioning guide for a specific role family, sourced from
    role_families.yaml's own positioning/preferred_themes fields via
    config_loader — not master_inventory.yaml's role_family_positioning
    list.

    Fixed 2026-07-27: that list is a stale, pre-Phase-2 duplicate of
    role_families.yaml content, and this function — plus
    cover_letter_writer.py's _build_role_family_overlay(), which read the
    same stale list directly rather than through this accessor — had gone
    silently empty for any user built without that legacy section
    (the second user's cover letters were getting zero positioning guidance,
    silently, despite role_families.yaml having real content for all 3 of
    her families). family_name is expected to be the family's real config
    key (e.g. "business_operations"), matching get_role_family_names() —
    an exact lookup, not the old list's fuzzy word-overlap match against a
    human-readable "family" string, which only ever worked by coincidence.
    If no family_name is given, returns every family in this shape.
    """
    from pipeline.config_loader import load_all_configs
    families_config = load_all_configs(user_id=user_id)["role_families"]
    named_families = {
        key: value for key, value in families_config.items()
        if isinstance(value, dict) and "type" in value
    }

    if family_name is None:
        return [_role_family_to_old_positioning_shape(k, v) for k, v in named_families.items()]

    data = named_families.get(family_name)
    if data is not None:
        return _role_family_to_old_positioning_shape(family_name, data)
    return None

    return None


# ==============================================================================
# EXPERIENCE FACTS
# ==============================================================================

def _is_active(entry: dict) -> bool:
    """
    Return True if an entry isn't retired/archived. Generic — checks a
    plain status field, nothing bullet-specific despite the historical
    name — now shared by facts too
    (internal design notes (not in this public copy) §6, item 4: adding a
    status field to facts without this same filter would make
    "archive" purely cosmetic, since nothing would actually stop a
    retired fact from still being pulled into real resume/cover-letter
    generation).
    """
    return entry.get("status") != "retired"


def get_facts_by_pool(fact_pool: str, *, user_id: str | None = None, include_retired: bool = False) -> list:
    """Return active fact sections for one named fact_pool (a chapter's
    fact_pool value), for any user — generalizes the old get_franchise_ops_facts/
    get_logistics_facts/get_ai_facts, which only ever worked for Joe's own
    three fact_pool names.

    include_retired (2E, 2026-08-04): False everywhere by default, so
    every real generation call site is unaffected. Correction endpoints
    that need to find a fact to restore it pass True — restoring a
    retired fact is otherwise impossible, since the lookup that finds
    it would itself filter it out."""
    inv = _load_inventory(user_id)
    sections = inv.get(fact_pool, {}).get("sections", [])
    if include_retired:
        return sections
    return [f for f in sections if _is_active(f)]


def get_all_facts(*, user_id: str | None = None, include_retired: bool = False) -> list:
    """
    Return all active fact sections across every chapter this user
    defines under chapters: — not hardcoded to three named pools
    (franchise_ops_experience/logistics_experience/ai_projects_experience),
    since a different user's chapters point at entirely different
    fact_pool names.
    """
    facts = []
    for chapter in get_chapters(user_id=user_id):
        fact_pool = chapter.get("fact_pool")
        if fact_pool:
            facts.extend(get_facts_by_pool(fact_pool, user_id=user_id, include_retired=include_retired))
    return facts


def get_fact_by_id(fact_id: str, *, user_id: str | None = None, include_retired: bool = False) -> dict | None:
    """Return a specific fact section by its ID. Returns None if not found."""
    for fact in get_all_facts(user_id=user_id, include_retired=include_retired):
        if fact.get("id") == fact_id:
            return fact
    return None


def get_fact_pool_for_id(fact_id: str, *, user_id: str | None = None, include_retired: bool = False) -> str | None:
    """
    Return which chapter's fact_pool owns a given fact id — needed as the
    required routing key (`fact_pool`) for edit_fact writes, since fact
    sections don't carry their own pool name inline. Mirrors
    get_bullet_pool_for_id's reasoning.
    """
    for chapter in get_chapters(user_id=user_id):
        fact_pool = chapter.get("fact_pool")
        if not fact_pool:
            continue
        if any(f.get("id") == fact_id for f in get_facts_by_pool(fact_pool, user_id=user_id, include_retired=include_retired)):
            return fact_pool
    return None


# ==============================================================================
# RESUME BULLETS
# ==============================================================================

def get_all_resume_bullets(*, user_id: str | None = None, include_retired: bool = False) -> list:
    """
    Return all active resume bullets across every chapter pool this user
    defines under resume_bullets: — not hardcoded to three named pools
    (franchise_ops/logistics/ai_projects), since a different user's chapters have
    different pool names entirely.

    include_retired (2E, 2026-08-04): same convention as get_all_facts —
    False by default, real generation call sites unaffected.
    """
    inv = _load_inventory(user_id)
    pools = inv.get("resume_bullets", {})
    all_bullets = [b for bullets in pools.values() for b in bullets]
    if include_retired:
        return all_bullets
    return [b for b in all_bullets if _is_active(b)]


def get_bullets_by_pool(pool_name: str, *, user_id: str | None = None) -> list:
    """Return active resume bullets for one named pool (a chapter's
    bullet_pool value), for any user — generalizes the old
    get_franchise_ops_bullets/get_logistics_bullets/get_ai_bullets, which only
    ever worked for Joe's own three pool names."""
    inv = _load_inventory(user_id)
    bullets = inv.get("resume_bullets", {}).get(pool_name, [])
    return [b for b in bullets if _is_active(b)]


def get_chapters(*, user_id: str | None = None) -> list:
    """
    Return chapter definitions from the inventory.
    Each chapter has: id, label, bullet_pool, fact_pool, display_order,
    required, and an optional role_title (default + by_role_family).
    """
    inv = _load_inventory(user_id)
    return inv.get("chapters", [])


def resolve_chapter_role_title(chapter: dict, role_family: str | None = None) -> str:
    """
    Resolve a chapter's resume section header line ("Title | Date range"),
    preferring a role-family-specific framing variant if this chapter
    defines one for the given role_family (same underlying experience,
    described differently depending on the audience), falling back to the
    chapter's default title, falling back to just its label if no title
    is configured at all — never fabricating career narrative content
    that isn't actually there.
    """
    role_title = chapter.get("role_title") or {}
    by_family = role_title.get("by_role_family", {})
    if role_family and role_family in by_family:
        return by_family[role_family]
    if role_title.get("default"):
        return role_title["default"]
    return chapter.get("label") or chapter.get("id", "Experience")


def get_bullet_by_id(block_id: str, *, user_id: str | None = None, include_retired: bool = False) -> dict | None:
    """
    Return a specific resume bullet by its ID.
    Returns None if not found.
    """
    for bullet in get_all_resume_bullets(user_id=user_id, include_retired=include_retired):
        if bullet.get("id") == block_id:
            return bullet
    return None


def get_bullet_pool_for_id(block_id: str, *, user_id: str | None = None) -> str | None:
    """
    Return which resume_bullets pool key owns a given bullet id — needed
    as the required routing key (`bullet_pool`) for edit_bullet writes,
    since bullets don't carry their own pool name inline.
    """
    inv = _load_inventory(user_id)
    for pool_name, bullets in inv.get("resume_bullets", {}).items():
        if any(b.get("id") == block_id for b in (bullets or [])):
            return pool_name
    return None


def get_bullets_by_source_fact(fact_id: str, *, user_id: str | None = None) -> list:
    """
    Return all resume bullets that cite a specific source fact ID.
    Useful for the audit node to verify bullet-to-fact mapping.
    """
    results = []
    for bullet in get_all_resume_bullets(user_id=user_id):
        if fact_id in bullet.get("source_facts", []):
            results.append(bullet)
    return results


# ==============================================================================
# NARRATIVE ARCS — synthesized multi-fact connective narratives for
# cover-letter generation only (never read by resume generation). Stored
# as a flat top-level `narrative_arcs` list, not chapter-pool-keyed like
# resume_bullets — arcs don't need per-chapter bulk-fetch the way
# facts/bullets do (that shape exists for those two because their own
# bulk-fetch functions are built around it), so chapter_id lives as a
# plain field on each entry instead of a routing key. See internal design notes (not in this public copy)'s
# "Narrative Arc Synthesis for Cover Letters" for the full design.
# ==============================================================================

def get_all_arcs(*, user_id: str | None = None, include_retired: bool = False) -> list:
    """Return all narrative arcs for this user. include_retired follows
    the same convention as get_all_facts/get_all_resume_bullets — False
    by default, so real generation call sites are unaffected."""
    inv = _load_inventory(user_id)
    arcs = inv.get("narrative_arcs", [])
    if include_retired:
        return arcs
    return [a for a in arcs if _is_active(a)]


def get_arcs_by_chapter(chapter_id: str, *, user_id: str | None = None, include_retired: bool = False) -> list:
    """Return arcs belonging to one chapter — arcs are constrained to
    facts within a single chapter (see internal design notes (not in this public copy)'s chapter-scoping
    rationale), so this is the natural lookup for both the self-serve UI
    and cover-letter generation's per-chapter arc pool."""
    return [
        a for a in get_all_arcs(user_id=user_id, include_retired=include_retired)
        if a.get("chapter_id") == chapter_id
    ]


def get_arc_by_id(arc_id: str, *, user_id: str | None = None, include_retired: bool = False) -> dict | None:
    """Return a specific narrative arc by its ID. Returns None if not found."""
    for arc in get_all_arcs(user_id=user_id, include_retired=include_retired):
        if arc.get("id") == arc_id:
            return arc
    return None


def get_arcs_by_source_fact(fact_id: str, *, user_id: str | None = None) -> list:
    """
    Return all narrative arcs that cite a specific source fact ID —
    mirrors get_bullets_by_source_fact. Needed by
    inventory_validator.py's _check_fact_dependents so retiring/editing a
    fact surfaces a warning when a stored arc cites it, not just bullets.
    """
    results = []
    for arc in get_all_arcs(user_id=user_id):
        if fact_id in arc.get("source_facts", []):
            results.append(arc)
    return results


def get_fact_sections_for_bullet(bullet_id: str, *, user_id: str | None = None) -> list[dict]:
    """
    Return full fact sections for every source_facts entry on a bullet.
    Gives V2 generator the mechanism_arc, narrative_anchor, safe_phrasing,
    avoid list, and verified metrics — the raw inputs for generation rather
    than the pre-written bullet text.
    Returns [] if bullet not found or source_facts is empty.
    """
    bullet = get_bullet_by_id(bullet_id, user_id=user_id)
    if not bullet:
        return []
    sections = []
    for section_id in bullet.get("source_facts", []):
        fact = get_fact_by_id(section_id, user_id=user_id)
        if fact:
            sections.append({
                "section_id": section_id,
                "title": fact.get("title", ""),
                "mechanism_arc": fact.get("mechanism_arc", ""),
                "narrative_anchor": fact.get("narrative_anchor", ""),
                "safe_phrasing": fact.get("safe_phrasing", []),
                "avoid": fact.get("avoid", []),
                "verified_facts": fact.get("verified_facts", []),
                "verified_metrics": fact.get("verified_metrics", []),
            })
    return sections


# ==============================================================================
# METRICS AND SAFE CLAIMS
# ==============================================================================

def get_safe_metrics(*, user_id: str | None = None) -> dict:
    """
    Return verified metrics organized by category.
    Returns dict with 'logistics' and 'franchise_ops' keys.
    """
    inv = _load_inventory(user_id)
    return inv.get("verified_metrics", {})


def get_all_safe_metrics_flat(*, user_id: str | None = None) -> list:
    """Return all verified metrics as a flat list."""
    metrics = get_safe_metrics(user_id=user_id)
    logistics = metrics.get("logistics", [])
    franchise_ops = metrics.get("franchise_ops", [])
    ai_projects = metrics.get("ai_projects", [])
    return logistics + franchise_ops + ai_projects


# ==============================================================================
# TOOLS AND SKILLS
# ==============================================================================

def get_safe_tools(*, user_id: str | None = None) -> list:
    """Return all tool categories the user can safely claim."""
    inv = _load_inventory(user_id)
    return inv.get("tools_and_skills", {}).get("safe_to_claim", [])


def get_developing_tools(*, user_id: str | None = None) -> list:
    """
    Return tools the user is actively developing.
    These are claimable at fundamentals level only.
    """
    inv = _load_inventory(user_id)
    return inv.get("tools_and_skills", {}).get("developing", [])


def get_forbidden_tools_from_inventory(*, user_id: str | None = None) -> list:
    """
    Return tool names this user cannot claim, from forbidden_claims.yaml —
    the authoritative source, per config_loader.get_forbidden_tools().

    Fixed 2026-07-27: this used to read a stale, duplicate copy embedded
    in master_inventory.yaml's tools_and_skills section instead — a
    pre-Phase-2 location that predates the per-user config split and was
    never actually removed after forbidden_claims.yaml became the real
    source. Silently returned [] for any user built without that legacy
    section (every user onboarded since Phase 2, including the second user), which
    meant pipeline/fit_scorer.py's forbidden-tool check — the one live
    caller of this function — never actually flagged a forbidden-tool
    match for those users. See internal design notes (not in this public copy).
    """
    from pipeline.config_loader import get_forbidden_tools
    return get_forbidden_tools(user_id)


def get_tool_safe_claim(tool_name: str, *, user_id: str | None = None) -> str | None:
    """
    Return the approved safe claim phrase for a developing tool.
    Returns None if tool is not in developing list.
    """
    for tool in get_developing_tools(user_id=user_id):
        if tool.get("tool", "").lower() == tool_name.lower():
            safe = tool.get("safe_claim")
            if isinstance(safe, list):
                return safe[0]
            return safe
    return None


# ==============================================================================
# UNSAFE CLAIMS
# ==============================================================================

def get_unsafe_claims(*, user_id: str | None = None) -> list:
    """
    Return all unsafe or approval-required claim strings, from
    forbidden_claims.yaml via config_loader.get_forbidden_claims() — same
    fix and same reasoning as get_forbidden_tools_from_inventory() above.
    No live generation-path caller currently reads this one (only the
    diagnostic get_inventory_summary()), but it was returning stale/
    incomplete data for the same reason.
    """
    from pipeline.config_loader import get_forbidden_claims
    return get_forbidden_claims(user_id)


def get_forbidden_phrases_from_inventory(*, user_id: str | None = None) -> list:
    """Return forbidden phrases from master inventory."""
    inv = _load_inventory(user_id)
    return inv.get("unsafe_claims", {}).get("forbidden_phrases", [])


def get_preferred_replacements(*, user_id: str | None = None) -> list:
    """Return avoid/prefer replacement pairs."""
    inv = _load_inventory(user_id)
    return inv.get("unsafe_claims", {}).get("preferred_replacements", [])


# ==============================================================================
# ENTERPRISE TRANSLATIONS
# ==============================================================================

def get_enterprise_translations(*, user_id: str | None = None) -> list:
    """
    Return raw experience to corporate language mappings.
    Used by the resume writer to translate logistics and franchise-ops
    experience into appropriate corporate framing.
    """
    inv = _load_inventory(user_id)
    return inv.get("enterprise_translations", [])


def get_translation(raw_experience: str, *, user_id: str | None = None) -> str | None:
    """
    Return the corporate translation for a specific raw experience phrase.
    Case-insensitive match. Returns None if not found.
    """
    for entry in get_enterprise_translations(user_id=user_id):
        if entry.get("raw", "").lower() == raw_experience.lower():
            return entry.get("corporate")
    return None


# ==============================================================================
# COVER LETTER STORIES
# ==============================================================================

def get_cover_letter_stories(*, user_id: str | None = None) -> list:
    """Return all approved cover letter story bank entries."""
    inv = _load_inventory(user_id)
    return inv.get("cover_letter_stories", [])


def get_cover_letter_story_by_id(story_id: str, *, user_id: str | None = None) -> dict | None:
    """Return a specific cover letter story by ID."""
    for story in get_cover_letter_stories(user_id=user_id):
        if story.get("id") == story_id:
            return story
    return None


# ==============================================================================
# RESUME VARIANTS
# ==============================================================================

def get_resume_variants(*, user_id: str | None = None) -> list:
    """Return resume variant continuity notes."""
    inv = _load_inventory(user_id)
    return inv.get("resume_variants", [])


# ==============================================================================
# SUMMARY STATS
# ==============================================================================

def get_inventory_summary(*, user_id: str | None = None) -> dict:
    """
    Return a summary of inventory contents for verification.
    Used by scripts/check_inventory.py.

    Chapter breakdown is generic — keyed by whatever chapters this user
    defines, not hardcoded to Joe's logistics/franchise_ops/ai_projects three.
    """
    inv = _load_inventory(user_id)
    identity = get_identity(user_id=user_id)

    chapters = {}
    total_bullets = 0
    total_fact_sections = 0
    for ch in get_chapters(user_id=user_id):
        label = ch.get("label") or ch.get("id") or "unknown"
        bullets = get_bullets_by_pool(ch["bullet_pool"], user_id=user_id) if ch.get("bullet_pool") else []
        facts = get_facts_by_pool(ch["fact_pool"], user_id=user_id) if ch.get("fact_pool") else []
        chapters[label] = {"bullets": len(bullets), "fact_sections": len(facts)}
        total_bullets += len(bullets)
        total_fact_sections += len(facts)

    all_metrics = get_all_safe_metrics_flat(user_id=user_id)
    # safe_tools/developing_tools: still read master_inventory.yaml's old
    # tools_and_skills section (unfixed — logged on
    # internal design notes (not in this public copy), 2026-07-27). Unlike forbidden_tools/
    # unsafe_claims/role_family_positioning below, this one isn't a clean
    # 1:1 field rename onto skills_pool.yaml — it needs an actual design
    # decision about what "safe"/"developing" means against that schema's
    # resume_safe/active/claim_status fields, which nothing has decided yet.
    safe_tools = get_safe_tools(user_id=user_id)
    developing = get_developing_tools(user_id=user_id)
    forbidden_tools = get_forbidden_tools_from_inventory(user_id=user_id)
    unsafe = get_unsafe_claims(user_id=user_id)
    translations = get_enterprise_translations(user_id=user_id)
    stories = get_cover_letter_stories(user_id=user_id)
    families = get_role_family_positioning(user_id=user_id)

    return {
        "identity": f"{identity.get('name')} - {identity.get('location')}",
        "chapters": chapters,
        "total_bullets": total_bullets,
        "total_fact_sections": total_fact_sections,
        "safe_metrics": len(all_metrics),
        "safe_tool_categories": len(safe_tools),
        "developing_tools": len(developing),
        "developing_tool_names": [t.get("tool") or t.get("skill") for t in developing],
        "forbidden_tools": len(forbidden_tools),
        "unsafe_claims": len(unsafe),
        "enterprise_translations": len(translations),
        "cover_letter_stories": len(stories),
        "role_family_positioning": len(families),
    }
