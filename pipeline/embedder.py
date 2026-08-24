# pipeline/embedder.py
# Embedding utilities for semantic retrieval (Phase 2).
#
# Uses the Gemini text-embedding-004 model via litellm so the dependency
# profile stays identical to the rest of the pipeline (no PyTorch, no
# local model download, no extra packages beyond what is already installed).
#
# Cache strategy: embeddings are computed once per inventory state and
# reused. Cache is keyed on the master_inventory.yaml modification time
# so a YAML edit automatically invalidates stale vectors without a manual
# flush step.
#
# All embedding calls are wrapped in try/except. Any failure returns a
# zero vector and logs a warning so the retriever can fall back to its
# deterministic score without crashing the pipeline.

import logging
import math
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

from pipeline.paths import get_user_inventory_path, PIPELINE_DEFAULT_USER

EMBEDDING_MODEL = "gemini/gemini-embedding-001"

# Keyed by user_id -> (mtime_float, {section_id: vector}). A single
# unkeyed cache would return one user's embeddings for every other user's
# request regardless of whose inventory was actually asked for.
_embedding_cache: dict[str, tuple[float, dict[str, list[float]]]] = {}


# ==============================================================================
# CORE EMBEDDING
# ==============================================================================

def embed_text(text: str) -> list[float]:
    """
    Embed a single text string using Gemini text-embedding-004 via litellm.
    Returns a zero vector of length 768 on failure (logged as warning).
    """
    if not text or not text.strip():
        return [0.0] * 3072

    try:
        import litellm
        response = litellm.embedding(model=EMBEDDING_MODEL, input=[text])
        return response.data[0]["embedding"]
    except Exception as exc:
        logger.warning("embedder: embed_text failed (%s) — returning zero vector", exc)
        return [0.0] * 768


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    """
    Cosine similarity between two vectors.
    Returns 0.0 if either vector is a zero vector.
    """
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0

    dot = sum(a * b for a, b in zip(v1, v2))
    mag1 = math.sqrt(sum(a * a for a in v1))
    mag2 = math.sqrt(sum(b * b for b in v2))

    if mag1 == 0.0 or mag2 == 0.0:
        return 0.0

    return dot / (mag1 * mag2)


# ==============================================================================
# INVENTORY EMBEDDING CACHE
# ==============================================================================

def _build_section_text(section: dict) -> str:
    """
    Build the embedding input for a single inventory fact section.
    Includes: title, mechanism_arc, narrative_anchor, safe_phrasing,
    verified_facts, verified_metrics. Excludes `avoid` — we don't want the
    vector space polluted by phrases that should never match.
    """
    parts = []

    title = section.get("title", "")
    if title:
        parts.append(title)

    mechanism_arc = section.get("mechanism_arc", "")
    if mechanism_arc:
        parts.append(mechanism_arc)

    narrative_anchor = section.get("narrative_anchor", "")
    if narrative_anchor:
        parts.append(narrative_anchor)

    for phrase in section.get("safe_phrasing", []):
        if phrase:
            parts.append(phrase)

    for fact in section.get("verified_facts", []):
        if fact:
            parts.append(fact)

    for metric in section.get("verified_metrics", []):
        if metric:
            parts.append(str(metric))

    return " ".join(parts)


def get_inventory_embeddings(user_id: str | None = None) -> dict[str, list[float]]:
    """
    Return a dict mapping section_id -> embedding vector for every fact section
    in a specific user's master_inventory.yaml. Results are cached per user and
    invalidated when that user's YAML file is modified (mtime-based cache key).

    Returns {} on any load or embedding failure.
    """
    global _embedding_cache

    resolved_user_id = user_id or PIPELINE_DEFAULT_USER
    if not user_id:
        logger.warning(
            "embedder: user_id not provided — defaulting to '%s'.", resolved_user_id
        )

    # Check inventory file mtime
    try:
        inventory_path = get_user_inventory_path(resolved_user_id)
        current_mtime = inventory_path.stat().st_mtime
    except OSError:
        logger.warning("embedder: cannot stat inventory for user '%s' — skipping embeddings", resolved_user_id)
        return {}

    cached_mtime, cached_embeddings = _embedding_cache.get(resolved_user_id, (0.0, {}))
    if current_mtime == cached_mtime and cached_embeddings:
        return cached_embeddings

    # Load inventory and collect all fact sections
    try:
        from pipeline.inventory import get_all_facts
        sections = get_all_facts(user_id=resolved_user_id)
    except Exception as exc:
        logger.warning("embedder: failed to load inventory for user '%s' (%s)", resolved_user_id, exc)
        return {}

    if not sections:
        return {}

    # Build and embed all section texts
    embeddings: dict[str, list[float]] = {}
    for section in sections:
        section_id = section.get("id")
        if not section_id:
            continue
        text = _build_section_text(section)
        vector = embed_text(text)
        embeddings[section_id] = vector

    _embedding_cache[resolved_user_id] = (current_mtime, embeddings)
    logger.info(
        "embedder: cached %d section embeddings for user '%s' (mtime=%s)",
        len(embeddings), resolved_user_id, current_mtime,
    )
    return embeddings


# ==============================================================================
# BULLET SEMANTIC SCORE
# ==============================================================================

def score_bullet_semantic(
    bullet: dict,
    jd_query_vector: list[float],
    inventory_embeddings: dict[str, list[float]],
) -> float:
    """
    Semantic similarity score (0–100) for a bullet against a single flat JD vector.
    Kept for backward compatibility and fallback. Prefer score_bullet_semantic_chunked
    when JD chunk vectors are available.
    """
    source_fact_ids = bullet.get("source_facts", [])
    if not source_fact_ids or not jd_query_vector or not inventory_embeddings:
        return 0.0

    similarities = []
    for fact_id in source_fact_ids:
        section_vector = inventory_embeddings.get(fact_id)
        if section_vector:
            sim = cosine_similarity(jd_query_vector, section_vector)
            similarities.append(sim)

    if not similarities:
        return 0.0

    top_sims = sorted(similarities, reverse=True)
    max_sim = top_sims[0]
    top2_avg = sum(top_sims[:2]) / min(len(top_sims), 2)

    blended = 0.75 * max_sim + 0.25 * top2_avg
    return round(max(blended, 0.0) * 100.0, 1)


def embed_jd_chunks(parsed_jd: dict) -> list[list[float]]:
    """
    Embed each hard requirement and each responsibility as its own query vector.
    Returns a list of vectors (one per chunk). Empty list on total failure.
    Chunks with embed failures are silently skipped so a single bad API call
    doesn't zero out the whole JD.
    """
    chunks = parsed_jd.get("hard_requirements", []) + parsed_jd.get("responsibilities", [])
    vectors = []
    for chunk in chunks:
        if not chunk or not chunk.strip():
            continue
        vec = embed_text(chunk)
        # embed_text returns a zero vector on failure — skip those
        if any(v != 0.0 for v in vec):
            vectors.append(vec)
    return vectors


def score_bullet_semantic_chunked(
    bullet: dict,
    jd_chunk_vectors: list[list[float]],
    inventory_embeddings: dict[str, list[float]],
) -> float:
    """
    Semantic similarity score (0–100) using per-chunk JD vectors.

    For each source fact section, finds the best-matching JD chunk (max cosine
    similarity across all chunks). Then applies the blended formula across the
    per-source best-chunk scores: 0.75 * max + 0.25 * top2_avg. This lets a
    bullet with two strong source facts score higher than one with a single match,
    while the per-chunk max ensures each fact finds its most relevant JD requirement
    rather than averaging across unrelated chunks.
    """
    source_fact_ids = bullet.get("source_facts", [])
    if not source_fact_ids or not jd_chunk_vectors or not inventory_embeddings:
        return 0.0

    best_per_source = []
    for fact_id in source_fact_ids:
        section_vector = inventory_embeddings.get(fact_id)
        if not section_vector:
            continue
        chunk_sims = [cosine_similarity(section_vector, cv) for cv in jd_chunk_vectors]
        best_per_source.append(max(chunk_sims))

    if not best_per_source:
        return 0.0

    top = sorted(best_per_source, reverse=True)
    blended = 0.75 * top[0] + 0.25 * (sum(top[:2]) / min(len(top), 2))
    return round(max(blended, 0.0) * 100.0, 1)
