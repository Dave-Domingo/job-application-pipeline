# pipeline/source_evidence.py
# Real, deterministic grounding verification — confirms a model's cited
# excerpts actually appear in the real source material it was given,
# rather than trusting its self-report. Originally built inside
# api/routers/agentic_chat.py for Stage 2/3's onboarding chat; extracted
# 2026-08-03 so Self-Serve Profile Agent Phase 2's bullet-drafting
# (pipeline/self_serve_draft.py, which synthesizes a bullet from
# multiple facts and must prove it didn't invent anything) uses the
# same real implementation instead of a second copy that can drift.
#
# Both functions are pure — no chat-session state, no DB dependency —
# confirmed before extracting, not assumed.

import re

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_for_match(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip().lower()


def verify_source_evidence(payload: dict, raw_materials: list) -> list[dict]:
    """
    Real, deterministic check that a proposal's source_evidence excerpts
    actually appear in the raw material it was given — same "compute the
    answer in code, don't trust the model's self-report" principle as
    every other validation in this pipeline
    (internal design notes (not in this public copy) §4.6/§4.7's own instances).

    Found live (2026-07-31, Stage 2/3): source_evidence records what a
    claim *cites*, never whether the citation is real — a real run cited
    source_evidence for letters that hadn't actually been read yet,
    and a real length-related finding traced to a bracketed computed
    word-count annotation embedded inside an excerpt,
    which reads as evidence but isn't literal source text at all.

    Deliberately checks against the full combined raw-material text, not
    per-declared-source — `source` labels aren't reliable enough to key
    on. Verifying "this text exists somewhere in what was actually
    supplied" is the check that matters; precise per-source attribution
    is a real but separate, lower-stakes gap.

    `raw_materials` is a list of dicts with a `content` key (Stage 2/3's
    shape) OR a list of plain strings (bullet-drafting's shape, one
    entry per cited fact's combined text) — both handled, since callers
    have genuinely different natural shapes for what "the source
    material" is.

    Returns the list of source_evidence entries that failed to verify
    (empty list = everything checked out).
    """
    source_evidence = payload.get("source_evidence")
    if not source_evidence:
        return []

    def _material_text(item) -> str:
        if isinstance(item, dict):
            return item.get("content", "")
        if isinstance(item, str):
            return item
        return ""

    corpus = normalize_for_match("\n".join(_material_text(item) for item in raw_materials))

    failures = []
    for entry in source_evidence:
        excerpt = (entry.get("excerpt") or "").strip()
        if not excerpt:
            continue
        # Leading/trailing ellipsis (ASCII "..." or the unicode
        # character) marks a real truncation the model made for length,
        # not literal source text — stripping it can only make matching
        # more permissive, never mask a genuine mismatch.
        normalized = normalize_for_match(excerpt.strip(". …"))
        if not normalized or normalized not in corpus:
            failures.append(entry)
    return failures
