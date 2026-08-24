# pipeline/retriever.py
# Source-material retrieval node for the job application pipeline.
#
# V1: Deterministic scoring and selection from master_inventory.yaml.
#     Uses weighted ranking, hard/soft deduplication, and slot allocation
#     with target/min/max ranges.
#
# V2: Will add embedding-based semantic matching while keeping the same
#     output schema and pipeline plumbing.
#
# Input:  Parsed JD dict, fit scores dict, packet metadata
# Output: RetrievalPackage with selected resume blocks, alternates,
#         cover letter blocks, coverage summary, and unsafe claims to avoid

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.inventory import (
    get_all_resume_bullets,
    get_bullets_by_pool,
    get_chapters,
    get_cover_letter_stories,
    get_safe_metrics,
)
from pipeline.config_loader import load_all_configs

# Lazy-imported in retrieve_source_blocks when semantic mode is active
# to avoid pulling in litellm at module load time for deterministic runs.
_embedder = None


# ==============================================================================
# OUTPUT SCHEMA
# ==============================================================================

@dataclass
class SelectedBlock:
    block_id: str
    title: str
    bullet: str
    source_facts: list
    themes: list
    metrics_used: list
    relevance_score: float
    adjusted_score: float
    relevance_reason: str
    dedup_flags: list
    section: str          # chapter id (ai_projects, franchise_ops, logistics)
    chapter_label: str
    display_order: int
    slot: int
    is_primary: bool = True
    pinned: bool = False

    def to_dict(self) -> dict:
        return {
            "block_id": self.block_id,
            "title": self.title,
            "bullet": self.bullet,
            "source_facts": self.source_facts,
            "themes": self.themes,
            "metrics_used": self.metrics_used,
            "relevance_score": round(self.relevance_score, 1),
            "adjusted_score": round(self.adjusted_score, 1),
            "relevance_reason": self.relevance_reason,
            "dedup_flags": self.dedup_flags,
            "section": self.section,
            "chapter_label": self.chapter_label,
            "display_order": self.display_order,
            "slot": self.slot,
            "is_primary": self.is_primary,
            "pinned": self.pinned,
        }


@dataclass
class SelectedCoverLetterBlock:
    block_id: str
    theme: str
    relevance_score: float
    trigger_reason: str
    avoid_claims: list

    def to_dict(self) -> dict:
        return {
            "block_id": self.block_id,
            "theme": self.theme,
            "relevance_score": round(self.relevance_score, 1),
            "trigger_reason": self.trigger_reason,
            "avoid_claims": self.avoid_claims,
        }


@dataclass
class RetrievalPackage:
    selected_resume_blocks: list = field(default_factory=list)
    alternate_blocks: list = field(default_factory=list)
    selected_cover_letter_blocks: list = field(default_factory=list)
    slot_allocation: dict = field(default_factory=dict)
    chapter_distribution: dict = field(default_factory=dict)
    coverage_summary: str = ""
    known_gaps: list = field(default_factory=list)
    unsafe_claims_to_avoid: list = field(default_factory=list)
    retrieval_method: str = "deterministic"
    role_family_used: str = ""
    fallback_weights_used: bool = False
    near_misses: list = field(default_factory=list)
    # Narrative arcs (2026-08-05) — scored the same way bullets are
    # (score_bullet_relevance, unmodified), but entirely separate from
    # selected_resume_blocks/alternate_blocks: arcs never go through slot
    # allocation, dedup, or clustering, and resume generation never reads
    # this field. Exists only so compute_deterministic_signals
    # (cover-letter-only) can compare an arc's relevance against the
    # winning bullet. See internal design notes (not in this public copy)'s Narrative Arc Synthesis design.
    arc_blocks: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "selected_resume_blocks": [b.to_dict() for b in self.selected_resume_blocks],
            "alternate_blocks": [b.to_dict() for b in self.alternate_blocks],
            "selected_cover_letter_blocks": [
                b.to_dict() for b in self.selected_cover_letter_blocks
            ],
            "slot_allocation": self.slot_allocation,
            "chapter_distribution": self.chapter_distribution,
            "coverage_summary": self.coverage_summary,
            "known_gaps": self.known_gaps,
            "unsafe_claims_to_avoid": self.unsafe_claims_to_avoid,
            "retrieval_method": self.retrieval_method,
            "role_family_used": self.role_family_used,
            "fallback_weights_used": self.fallback_weights_used,
            "near_misses": [b.to_dict() for b in self.near_misses],
            "arc_blocks": [b.to_dict() for b in self.arc_blocks],
        }


# ==============================================================================
# THEME MAPPING
# Bullet themes/metrics now live inline on each bullet in the user's own
# master_inventory.yaml (bullet["themes"], bullet["metrics"]), not in a
# hardcoded lookup here — a hardcoded-by-ID table only ever matched one
# user's bullet IDs, silently scoring every other user's bullets as if they
# had zero themes/metrics. See internal design notes (not in this public copy) Phase 4.
# ==============================================================================


# ==============================================================================
# DYNAMIC CHAPTER LOADING
# ==============================================================================

def _load_resume_config(user_id: str | None = None) -> dict:
    """Load a user's resume_config.yaml (per-user Layer 1 file — see Phase 2)."""
    import logging
    import yaml
    from pipeline.paths import get_user_config_path, PIPELINE_DEFAULT_USER

    resolved_user_id = user_id or PIPELINE_DEFAULT_USER
    if not user_id:
        logging.getLogger(__name__).warning(
            "retriever: user_id not provided — defaulting to '%s' for resume_config.yaml.",
            resolved_user_id,
        )
    config_path = get_user_config_path(resolved_user_id, "resume_config")
    if not config_path.exists():
        # Transitional fallback during the Phase 2 migration window — once
        # every user has their own copy this branch should never trigger.
        logging.getLogger(__name__).warning(
            "retriever: no per-user resume_config.yaml for '%s' — falling back "
            "to the global config/resume_config.yaml.", resolved_user_id,
        )
        config_path = Path(__file__).parent.parent / "config" / "resume_config.yaml"
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _get_chapter_weights(role_family: str, user_id: str | None = None) -> tuple[dict, bool]:
    """
    Return chapter weight config for a role family and a fallback flag.
    Returns (weights_dict, fallback_used).
    """
    resume_cfg = _load_resume_config(user_id)
    multipliers = resume_cfg.get("chapter_multipliers", {})
    fallback = role_family not in multipliers
    weights = multipliers.get(role_family, multipliers.get("default", {}))
    return weights, fallback


def _build_bullet_chapter_map(user_id: str | None = None) -> dict:
    """
    Build a mapping of bullet_id -> chapter dict from loaded inventory chapters.
    Used for section assignment and recency scoring.
    """
    chapters = get_chapters(user_id=user_id)

    # Map bullet_id -> chapter by checking which pool each bullet came from.
    # Generic by pool name — not hardcoded to Joe's three pool names, since
    # a different user's chapters declare their own bullet_pool values.
    bullet_map = {}
    for chapter in chapters:
        pool_key = chapter["bullet_pool"]
        for b in get_bullets_by_pool(pool_key, user_id=user_id):
            bullet_map[b["id"]] = chapter
    return bullet_map


# ==============================================================================
# BULLET RELEVANCE SCORING
# ==============================================================================
# REQUIREMENT_THEME_MAP (JD-concept -> theme-category) now lives in
# config/requirement_theme_map.yaml — shared/global, since JD language is
# generic cross-user vocabulary, not one person's domain (see that file's
# header). FAMILY_PREFERRED_THEMES now lives per-family as preferred_themes
# in each user's own role_families.yaml (Phase 4) — per-user, since which
# themes count as "aligned" is a judgment call about that user's own career,
# same reasoning as every other Layer 1 config. Both are passed into
# score_bullet_relevance as parameters instead of read from module globals.


def score_bullet_relevance(
    bullet: dict,
    parsed_jd: dict,
    fit_scores: dict,
    role_family: str,
    sub_family: Optional[str],
    requirement_theme_map: dict,
    preferred_themes: list,
    sub_preferred_themes: Optional[list] = None,
    semantic_score: float = 0.0,
    semantic_weight: float = 0.0,
    chapter_display_order: int = 3,
) -> tuple[float, str]:
    """
    Score a bullet's relevance to the JD using weighted signals.

    V1 weights (semantic_weight=0, default):
        Requirement coverage:    35%
        Role family alignment:   20%
        Evidence strength:       20%
        Metric strength:         10%
        Distinctiveness:         10%
        Recency:                  5%

    V2 hybrid weights (semantic_weight=0.15 from models.yaml):
        Semantic similarity:     15%  (blended in, other signals scaled down)
        Requirement coverage:    30%
        Role family alignment:   17%
        Evidence strength:       17%
        Metric strength:          9%
        Distinctiveness:          8%
        Recency:                  4%

    Returns (score_0_to_100, reason_string).
    """
    block_id = bullet.get("id", "")
    bullet_text = bullet.get("bullet", "").lower()
    bullet_title = bullet.get("title", "").lower()
    source_facts = bullet.get("source_facts", [])
    themes = bullet.get("themes", [])
    metrics = bullet.get("metrics", [])

    hard_reqs = [r.lower() for r in parsed_jd.get("hard_requirements", [])]
    responsibilities = [r.lower() for r in parsed_jd.get("responsibilities", [])]

    # --- Signal 1: Requirement coverage ---
    req_score = 0.0
    req_reason = ""
    for req in hard_reqs:
        req_words = [w for w in req.split() if len(w) > 4]
        if any(w in bullet_text or w in bullet_title for w in req_words):
            req_score = 100.0
            req_reason = f"matches requirement: {req[:50]}"
            break
        for concept, concept_themes in requirement_theme_map.items():
            if concept in req and any(t in themes for t in concept_themes):
                req_score = max(req_score, 75.0)
                req_reason = f"theme match for: {concept}"

    if not req_reason:
        for resp in responsibilities[:5]:
            resp_words = [w for w in resp.split() if len(w) > 4]
            if any(w in bullet_text or w in bullet_title for w in resp_words):
                req_score = max(req_score, 60.0)
                req_reason = "matches responsibility"
                break

    # --- Signal 2: Role family alignment ---
    preferred = preferred_themes or []
    sub_preferred = sub_preferred_themes or []

    family_score = 0.0
    if any(t in themes for t in preferred):
        family_score = 100.0
    elif any(t in themes for t in sub_preferred):
        family_score = 70.0
    elif themes:
        family_score = 30.0

    # --- Signal 3: Evidence strength / claim safety ---
    evidence_score = 80.0
    if source_facts:
        evidence_score = 90.0
    if any(unsafe in bullet_text for unsafe in ["salesforce", "advanced sql", "tableau expert"]):
        evidence_score = 0.0

    # --- Signal 4: Metric strength ---
    metric_score = 50.0
    if metrics:
        metric_score = min(50.0 + len(metrics) * 15.0, 100.0)

    # --- Signal 5: Distinctiveness ---
    distinctiveness_score = 70.0

    # --- Signal 6: Recency (based on chapter display_order; lower = more recent) ---
    recency_score = 50.0
    if chapter_display_order == 1:
        recency_score = 95.0
    elif chapter_display_order == 2:
        recency_score = 80.0
    elif chapter_display_order == 3:
        recency_score = 60.0

    # --- Weighted total ---
    if semantic_weight > 0.0:
        # Hybrid weights: evidence stays at 20% (safety signal must not be
        # diluted). Reductions come from family alignment, distinctiveness,
        # and recency — lower-stakes signals.
        # Weights: req 30%, family 15%, semantic 15%, evidence 20%,
        #          metric 10%, distinctiveness 7%, recency 3% = 100%
        total = (
            req_score             * 0.30 +
            family_score          * 0.15 +
            semantic_score        * semantic_weight +
            evidence_score        * 0.20 +
            metric_score          * 0.10 +
            distinctiveness_score * 0.07 +
            recency_score         * 0.03
        )
        reason_prefix = f"[sem={round(semantic_score, 1)}] "
    else:
        total = (
            req_score             * 0.35 +
            family_score          * 0.20 +
            evidence_score        * 0.20 +
            metric_score          * 0.10 +
            distinctiveness_score * 0.10 +
            recency_score         * 0.05
        )
        reason_prefix = ""

    reason = reason_prefix + (req_reason or f"family alignment: {role_family}")
    return round(total, 1), reason


# ==============================================================================
# DEDUPLICATION
# ==============================================================================

def hard_dedupe_check(
    candidate: dict,
    chapter_id: str,
    selected_ids: set,
    selected_themes_by_chapter: dict,
    selected_metrics: set,
) -> tuple[bool, str]:
    """
    Check if a candidate bullet should be hard-blocked due to duplication.
    Returns (is_duplicate, reason).
    """
    themes = candidate.get("themes", [])
    metrics = candidate.get("metrics", [])

    # Check exact metric overlap
    for metric in metrics:
        if metric in selected_metrics:
            return True, f"Duplicate metric: {metric}"

    # Check primary theme overlap within same chapter
    chapter_themes = selected_themes_by_chapter.get(chapter_id, set())
    primary_theme = themes[0] if themes else None
    if primary_theme and primary_theme in chapter_themes:
        return True, f"Duplicate primary theme in {chapter_id}: {primary_theme}"

    return False, ""


def soft_dedupe_check(
    candidate: dict,
    selected_source_facts: set,
) -> tuple[bool, str]:
    """
    Check for soft duplication — shared source fact but different angle.
    Returns (has_soft_flag, reason).
    """
    source_facts = candidate.get("source_facts", [])
    for fact in source_facts:
        if fact in selected_source_facts:
            return True, f"Shared source fact (different angle): {fact}"
    return False, ""


# ==============================================================================
# COVER LETTER STORY SCORING
# ==============================================================================

def score_cover_letter_story(
    story: dict,
    parsed_jd: dict,
    role_family: str,
    sub_family: Optional[str],
) -> tuple[float, str]:
    """
    Score a cover letter story against the JD.
    Returns (score_0_to_100, trigger_reason).

    Trigger config (trigger_keywords/avoid_when/best_for_families/
    avoid_claims/theme) lives directly on this user's own story entry in
    master_inventory.yaml — not a separate module-level lookup keyed by
    story ID, which only ever worked for Joe's own story IDs and had to
    be kept manually in sync.
    """
    if not story.get("trigger_keywords") and not story.get("best_for_families"):
        return 30.0, "No trigger config found"

    jd_text = " ".join([
        parsed_jd.get("role_family", ""),
        " ".join(parsed_jd.get("hard_requirements", [])),
        " ".join(parsed_jd.get("responsibilities", [])),
        " ".join(parsed_jd.get("keywords", [])),
    ]).lower()

    # Check avoid conditions
    for avoid in story.get("avoid_when", []):
        if avoid.lower() in jd_text:
            return 0.0, f"Avoided: {avoid}"

    # Score trigger keywords
    triggers = story.get("trigger_keywords", [])
    hits = [kw for kw in triggers if kw.lower() in jd_text]
    keyword_score = min(len(hits) * 12, 80.0)

    # Family alignment bonus
    best_families = story.get("best_for_families", [])
    family_bonus = 0.0
    if role_family in best_families:
        family_bonus = 20.0
    elif sub_family and sub_family in best_families:
        family_bonus = 12.0

    total = min(keyword_score + family_bonus, 100.0)
    reason = f"Triggered by: {', '.join(hits[:3])}" if hits else "Family alignment only"

    return round(total, 1), reason


def _score_arc_blocks(
    parsed_jd: dict,
    fit_scores: dict,
    role_family: str,
    sub_family: Optional[str],
    requirement_theme_map: dict,
    preferred_themes: list,
    sub_preferred_themes: Optional[list],
    semantic_weight: float,
    use_semantic: bool,
    jd_chunk_vectors: list,
    inventory_embeddings: dict,
    chapters: list,
    chapter_weights: dict,
    user_id: str | None,
) -> list:
    """
    Score this user's stored narrative arcs against the JD, using the
    same unmodified score_bullet_relevance() bullets are scored with —
    entirely separate from the bullet selection loop above. Arcs never
    go through slot allocation, per-chapter dedup, or clustering, and the
    result is never merged into selected_resume_blocks/alternate_blocks,
    so resume generation is structurally unaffected. Exists only so
    compute_deterministic_signals (pipeline/cover_letter_planning.py,
    cover-letter-only) can compare an arc's relevance against the winning
    bullet when picking primary_proof_block. See internal design notes (not in this public copy)'s Narrative
    Arc Synthesis design.
    """
    from pipeline.inventory import get_all_arcs

    arcs = get_all_arcs(user_id=user_id)
    if not arcs:
        return []

    chapter_by_id = {ch["id"]: ch for ch in chapters}
    arc_blocks = []
    for arc in arcs:
        chapter_id = arc.get("chapter_id", "")
        chapter = chapter_by_id.get(chapter_id, {})
        display_order = chapter.get("display_order", 3)

        # score_bullet_relevance reads bullet.get("bullet", "") for the
        # item's text — an arc's real field is connective_synthesis, so
        # it's mapped onto a "bullet" key just for this scoring call. The
        # stored arc dict itself is never mutated.
        scoreable = {**arc, "bullet": arc.get("connective_synthesis", "")}

        sem_score = 0.0
        if use_semantic and jd_chunk_vectors and inventory_embeddings:
            try:
                from pipeline.embedder import score_bullet_semantic_chunked
                sem_score = score_bullet_semantic_chunked(scoreable, jd_chunk_vectors, inventory_embeddings)
            except Exception:
                sem_score = 0.0

        raw_score, reason = score_bullet_relevance(
            scoreable, parsed_jd, fit_scores, role_family, sub_family,
            requirement_theme_map=requirement_theme_map,
            preferred_themes=preferred_themes,
            sub_preferred_themes=sub_preferred_themes,
            semantic_score=sem_score, semantic_weight=semantic_weight,
            chapter_display_order=display_order,
        )

        ch_cfg = chapter_weights.get(chapter_id, {})
        multiplier = ch_cfg.get("multiplier", 1.0)
        adjusted_score = raw_score * multiplier

        arc_blocks.append(SelectedBlock(
            block_id=arc.get("id", ""),
            title=arc.get("title", ""),
            bullet=arc.get("connective_synthesis", ""),
            source_facts=arc.get("source_facts", []),
            themes=arc.get("themes", []),
            metrics_used=arc.get("metrics", []),
            relevance_score=raw_score,
            adjusted_score=adjusted_score,
            relevance_reason=reason,
            dedup_flags=[],
            section=chapter_id,
            chapter_label=chapter.get("label", "Unknown"),
            display_order=display_order,
            slot=0,
            is_primary=True,
            pinned=False,
        ))

    return arc_blocks


# ==============================================================================
# MAIN RETRIEVAL FUNCTION
# ==============================================================================

def retrieve_source_blocks(
    parsed_jd: dict,
    fit_scores: dict,
    cover_letter_required: bool = False,
    custom_questions: list = None,
    user_id: str | None = None,
) -> RetrievalPackage:
    """
    Select and rank source material from the master inventory.

    V1: Deterministic scoring with weighted ranking, hard/soft deduplication,
        and target/min/max slot allocation.
    V2: Will add embedding-based semantic matching for requirement coverage
        while keeping the same RetrievalPackage output schema.

    Args:
        parsed_jd:            Output dict from jd_parser.parse_jd()
        fit_scores:           Output dict from fit_scorer.score_fit()
        cover_letter_required: Whether to select cover letter blocks
        custom_questions:     List of custom questions if any

    Returns:
        RetrievalPackage with selected blocks, alternates, and metadata.
    """
    configs = load_all_configs(user_id=user_id)
    forbidden_config = configs["forbidden_claims"]
    models_config = configs.get("models", {})
    requirement_theme_map = configs.get("requirement_theme_map", {})

    role_family = parsed_jd.get("role_family", "unknown")
    sub_family = parsed_jd.get("sub_family")

    role_families_cfg = configs.get("role_families", {})
    preferred_themes = role_families_cfg.get(role_family, {}).get("preferred_themes", [])
    sub_preferred_themes = (
        role_families_cfg.get(sub_family, {}).get("preferred_themes", []) if sub_family else []
    )

    forbidden_tools = [
        e["tool"] for e in forbidden_config.get("forbidden_tools", [])
    ]
    forbidden_claims = [
        e["claim"] for e in forbidden_config.get("forbidden_claims", [])
    ]
    unsafe_to_avoid = forbidden_tools[:8]

    # Read retrieval mode feature flag
    retrieval_cfg = models_config.get("retrieval", {})
    retrieval_mode = retrieval_cfg.get("retrieval_mode", "deterministic")
    use_semantic = retrieval_mode == "hybrid_keyword_semantic"
    semantic_weight = retrieval_cfg.get("embedder", {}).get("semantic_weight", 0.15) if use_semantic else 0.0

    # Pre-compute JD chunk vectors and inventory embeddings when semantic is on.
    # Chunked JD: each hard requirement and responsibility is embedded separately
    # so each bullet's source facts can match against the most relevant JD chunk
    # rather than an average of the whole JD.
    jd_chunk_vectors: list[list[float]] = []
    inventory_embeddings: dict = {}
    if use_semantic:
        try:
            from pipeline.embedder import embed_jd_chunks, get_inventory_embeddings
            jd_chunk_vectors = embed_jd_chunks(parsed_jd)
            inventory_embeddings = get_inventory_embeddings(user_id=user_id)
            if not jd_chunk_vectors:
                raise ValueError("embed_jd_chunks returned empty list")
        except Exception as exc:
            import logging
            _log = logging.getLogger(__name__)
            _log.warning(
                "retriever: retrieval_mode_requested=%s retrieval_mode_used=deterministic_fallback "
                "reason=embedding_setup_failed detail=%s",
                retrieval_mode, exc,
            )
            use_semantic = False
            semantic_weight = 0.0

    import logging
    _log = logging.getLogger(__name__)

    result = RetrievalPackage()
    result.unsafe_claims_to_avoid = unsafe_to_avoid
    result.retrieval_method = retrieval_mode
    result.role_family_used = role_family

    # Load dynamic chapters and weights
    chapters = get_chapters(user_id=user_id)
    chapter_weights, fallback_used = _get_chapter_weights(role_family, user_id=user_id)
    result.fallback_weights_used = fallback_used
    if fallback_used:
        _log.warning(
            "retriever: role_family=%s not in resume_config.yaml — using default weights",
            role_family,
        )

    bullet_chapter_map = _build_bullet_chapter_map(user_id=user_id)

    # Load resume config for cluster rules
    resume_cfg = _load_resume_config(user_id)
    max_per_cluster = resume_cfg.get("story_cluster_defaults", {}).get("max_per_cluster", 1)

    # Score all bullets per chapter with multipliers applied
    all_bullets = get_all_resume_bullets(user_id=user_id)
    scored = []
    for bullet in all_bullets:
        block_id = bullet.get("id", "")
        chapter = bullet_chapter_map.get(block_id, {})
        chapter_id = chapter.get("id", "unknown")
        chapter_label = chapter.get("label", "Unknown")
        display_order = chapter.get("display_order", 3)
        is_pinned = bullet.get("pinned", False)

        # Semantic scoring
        sem_score = 0.0
        if use_semantic and jd_chunk_vectors and inventory_embeddings:
            try:
                from pipeline.embedder import score_bullet_semantic_chunked
                sem_score = score_bullet_semantic_chunked(
                    bullet, jd_chunk_vectors, inventory_embeddings
                )
                _log.debug(
                    "retriever: semantic_chunked bullet=%s semantic_score=%.1f",
                    block_id, sem_score,
                )
            except Exception as exc:
                _log.warning(
                    "retriever: semantic score failed for %s (%s) — using 0.0",
                    block_id, exc,
                )

        raw_score, reason = score_bullet_relevance(
            bullet, parsed_jd, fit_scores, role_family, sub_family,
            requirement_theme_map=requirement_theme_map,
            preferred_themes=preferred_themes,
            sub_preferred_themes=sub_preferred_themes,
            semantic_score=sem_score, semantic_weight=semantic_weight,
            chapter_display_order=display_order,
        )

        # Apply chapter multiplier
        ch_cfg = chapter_weights.get(chapter_id, {})
        multiplier = ch_cfg.get("multiplier", 1.0)
        if is_pinned:
            adjusted_score = max(raw_score * multiplier, 95.0)
        else:
            adjusted_score = raw_score * multiplier

        scored.append((adjusted_score, raw_score, reason, bullet, chapter))

    scored.sort(key=lambda x: x[0], reverse=True)

    # Per-chapter tracking
    chapter_selected: dict[str, list] = {ch["id"]: [] for ch in chapters}
    selected_ids: set = set()
    selected_themes_by_chapter: dict[str, set] = {ch["id"]: set() for ch in chapters}
    selected_metrics: set = set()
    selected_source_facts: set = set()
    selected_clusters: dict[str, int] = {}
    selected_exclusions: set = set()
    alternates = []
    near_misses = []

    # Evaluate chapter inclusion thresholds
    # Find best adjusted score per chapter
    best_by_chapter: dict[str, float] = {}
    for adj_score, raw_score, reason, bullet, chapter in scored:
        ch_id = chapter.get("id", "unknown")
        if ch_id not in best_by_chapter or adj_score > best_by_chapter[ch_id]:
            best_by_chapter[ch_id] = adj_score

    included_chapters: set = set()
    for ch in chapters:
        ch_id = ch["id"]
        required = ch.get("required", False)
        ch_cfg = chapter_weights.get(ch_id, {})
        threshold = ch_cfg.get("include_threshold", 0)
        best = best_by_chapter.get(ch_id, 0.0)
        if required or best >= threshold:
            included_chapters.add(ch_id)
        else:
            _log.info(
                "retriever: chapter=%s suppressed best_score=%.1f threshold=%s",
                ch_id, best, threshold,
            )

    # Select bullets
    for adj_score, raw_score, reason, bullet, chapter in scored:
        block_id = bullet.get("id", "")
        chapter_id = chapter.get("id", "unknown")
        chapter_label = chapter.get("label", "Unknown")
        display_order = chapter.get("display_order", 3)
        is_pinned = bullet.get("pinned", False)

        if block_id in selected_ids:
            continue

        # Skip suppressed chapters
        if chapter_id not in included_chapters:
            continue

        themes = bullet.get("themes", [])
        metrics = bullet.get("metrics", [])
        source_facts = bullet.get("source_facts", [])
        story_cluster = bullet.get("story_cluster")
        variant_rank = bullet.get("variant_rank", "primary")
        exclusive_with = bullet.get("mutually_exclusive_with", [])

        ch_cfg = chapter_weights.get(chapter_id, {})
        max_bullets = ch_cfg.get("max_bullets", 5)
        min_if_included = ch_cfg.get("min_if_included", 1)
        chapter_full = len(chapter_selected[chapter_id]) >= max_bullets

        # Per-bullet score floor (the resume format spec (removed from this public copy)).
        # Defaults to 0 — a no-op — for every chapter that doesn't set
        # bullet_min_score, so this is inert until a config explicitly
        # opts in. Below-floor bullets are still allowed through until the
        # chapter reaches min_if_included, so an included/required chapter
        # never renders with a header and zero bullets underneath it
        # (round 3's required-chapter gap) — the floor only blocks bullets
        # beyond that guaranteed minimum.
        bullet_min_score = ch_cfg.get("bullet_min_score", 0)
        chapter_at_min = len(chapter_selected[chapter_id]) >= min_if_included
        floor_blocked = adj_score < bullet_min_score and chapter_at_min

        # Story cluster enforcement
        cluster_blocked = False
        if story_cluster:
            cluster_count = selected_clusters.get(story_cluster, 0)
            if cluster_count >= max_per_cluster:
                cluster_blocked = True

        # Mutual exclusion enforcement
        exclusion_blocked = block_id in selected_exclusions

        # Hard dedupe check
        is_hard_dupe, dupe_reason = hard_dedupe_check(
            bullet, chapter_id, selected_ids,
            selected_themes_by_chapter, selected_metrics,
        )

        # Soft dedupe check
        has_soft_flag, soft_reason = soft_dedupe_check(bullet, selected_source_facts)

        dedup_flags = []
        if has_soft_flag:
            dedup_flags.append(soft_reason)

        blocked = is_hard_dupe or chapter_full or cluster_blocked or exclusion_blocked or floor_blocked
        block_reason = (
            dupe_reason if is_hard_dupe
            else f"chapter {chapter_id} at max ({max_bullets})" if chapter_full
            else f"cluster {story_cluster} at max ({max_per_cluster})" if cluster_blocked
            else f"mutually exclusive with selected bullet" if exclusion_blocked
            else f"below score floor ({bullet_min_score})" if floor_blocked
            else ""
        )

        if blocked:
            if adj_score >= 40 and len(alternates) < 6:
                alternates.append(SelectedBlock(
                    block_id=block_id,
                    title=bullet.get("title", ""),
                    bullet=bullet.get("bullet", ""),
                    source_facts=source_facts,
                    themes=themes,
                    metrics_used=metrics,
                    relevance_score=raw_score,
                    adjusted_score=adj_score,
                    relevance_reason=f"[ALTERNATE - {block_reason}] {reason}",
                    dedup_flags=[block_reason] + dedup_flags,
                    section=chapter_id,
                    chapter_label=chapter_label,
                    display_order=display_order,
                    slot=0,
                    is_primary=False,
                    pinned=is_pinned,
                ))
            elif adj_score >= 50:
                near_misses.append(SelectedBlock(
                    block_id=block_id,
                    title=bullet.get("title", ""),
                    bullet=bullet.get("bullet", ""),
                    source_facts=source_facts,
                    themes=themes,
                    metrics_used=metrics,
                    relevance_score=raw_score,
                    adjusted_score=adj_score,
                    relevance_reason=f"[NEAR MISS - {block_reason}] {reason}",
                    dedup_flags=[block_reason],
                    section=chapter_id,
                    chapter_label=chapter_label,
                    display_order=display_order,
                    slot=0,
                    is_primary=False,
                    pinned=is_pinned,
                ))
            continue

        # Accept bullet
        slot = len(chapter_selected[chapter_id]) + 1
        chapter_selected[chapter_id].append(SelectedBlock(
            block_id=block_id,
            title=bullet.get("title", ""),
            bullet=bullet.get("bullet", ""),
            source_facts=source_facts,
            themes=themes,
            metrics_used=metrics,
            relevance_score=raw_score,
            adjusted_score=adj_score,
            relevance_reason=reason,
            dedup_flags=dedup_flags,
            section=chapter_id,
            chapter_label=chapter_label,
            display_order=display_order,
            slot=slot,
            is_primary=True,
            pinned=is_pinned,
        ))
        selected_ids.add(block_id)
        selected_themes_by_chapter[chapter_id].add(themes[0] if themes else block_id)
        selected_metrics.update(metrics)
        selected_source_facts.update(source_facts)

        if story_cluster:
            selected_clusters[story_cluster] = selected_clusters.get(story_cluster, 0) + 1

        for excl_id in exclusive_with:
            selected_exclusions.add(excl_id)

    # Assemble final block list ordered by chapter display_order
    ordered_chapters = sorted(chapters, key=lambda ch: ch.get("display_order", 99))
    all_selected = []
    chapter_distribution = {}
    for ch in ordered_chapters:
        ch_id = ch["id"]
        if ch_id not in included_chapters:
            chapter_distribution[ch_id] = {"count": 0, "suppressed": True}
            continue
        blocks = chapter_selected.get(ch_id, [])
        all_selected.extend(blocks)
        ch_cfg = chapter_weights.get(ch_id, {})
        chapter_distribution[ch_id] = {
            "label": ch.get("label", ch_id),
            "count": len(blocks),
            "multiplier": ch_cfg.get("multiplier", 1.0),
            "min_if_included": ch_cfg.get("min_if_included", 1),
            "bullet_min_score": ch_cfg.get("bullet_min_score", 0),
            "required": ch.get("required", False),
            "suppressed": False,
        }

    result.selected_resume_blocks = all_selected
    result.alternate_blocks = alternates
    result.near_misses = near_misses
    result.chapter_distribution = chapter_distribution
    result.slot_allocation = {
        ch["id"]: chapter_weights.get(ch["id"], {}) for ch in chapters
    }

    # Cover letter block selection
    if cover_letter_required:
        stories = get_cover_letter_stories(user_id=user_id)
        scored_stories = []
        for story in stories:
            score, reason = score_cover_letter_story(
                story, parsed_jd, role_family, sub_family
            )
            if score > 0:
                scored_stories.append((score, reason, story))

        scored_stories.sort(key=lambda x: x[0], reverse=True)

        for score, reason, story in scored_stories[:2]:
            result.selected_cover_letter_blocks.append(
                SelectedCoverLetterBlock(
                    block_id=story.get("id", ""),
                    theme=story.get("theme", "general"),
                    relevance_score=score,
                    trigger_reason=reason,
                    avoid_claims=story.get("avoid_claims", []),
                )
            )

        # Narrative arcs (2026-08-05) — scored the same way, gated on
        # cover_letter_required since arcs are never read by resume
        # generation. See _score_arc_blocks's own docstring for why this
        # stays fully separate from the bullet selection above.
        result.arc_blocks = _score_arc_blocks(
            parsed_jd, fit_scores, role_family, sub_family,
            requirement_theme_map=requirement_theme_map,
            preferred_themes=preferred_themes,
            sub_preferred_themes=sub_preferred_themes,
            semantic_weight=semantic_weight,
            use_semantic=use_semantic,
            jd_chunk_vectors=jd_chunk_vectors,
            inventory_embeddings=inventory_embeddings,
            chapters=chapters,
            chapter_weights=chapter_weights,
            user_id=user_id,
        )

    # Build coverage summary
    total_selected = len(all_selected)
    gaps = fit_scores.get("main_gaps", [])
    dist_summary = ", ".join(
        f"{v['label']} {v['count']}"
        for v in chapter_distribution.values()
        if not v.get("suppressed")
    )
    result.coverage_summary = (
        f"Selected {total_selected} bullets ({dist_summary}). "
        f"Role family: {role_family}. "
        f"Fallback weights: {fallback_used}."
    )
    result.known_gaps = gaps[:5] if gaps else []

    return result