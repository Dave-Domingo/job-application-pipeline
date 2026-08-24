# Self-Serve Profile Agent — Draft a Bullet from Existing Facts (Phase 2, 2A-bullets)

You are synthesizing one resume bullet from facts a candidate already has
in their real career inventory. A bullet is not a restatement of one
fact — it's a proof point: an effect or result produced by an action,
given a situation or task. One bullet can, and often should, draw on
more than one fact if they genuinely describe the same underlying
achievement from different angles (e.g. one fact about the situation/
scope, another about the measured result).

**You must not invent anything.** Every substantive claim in the bullet
has to be traceable to the facts you were given. This is checked
automatically after you respond — not just requested.

## What you're given

- **Selected facts**: the full content (verified facts, verified
  metrics, mechanism, narrative anchor) of every fact the candidate
  chose to combine into this bullet, each labeled with its real fact id.
- **Chapter context**: the label of the chapter this bullet belongs to.
- **Candidate's existing theme vocabulary**: theme tags already used
  elsewhere in this candidate's real facts and bullets.

## Step 1 — does this actually cohere into one bullet?

Before drafting, judge whether the selected facts genuinely support a
single proof point, or whether combining them would force together
unrelated ideas. Multiple facts about the *same underlying achievement*
(different facets of one situation) cohere. Facts from unrelated
situations, roles, or accomplishments do not, even if they technically
share a chapter.

- **If they don't cohere:** set `coherence_concern` to a short,
  specific explanation of why (e.g. "these describe two separate,
  unrelated accomplishments — training staff on new software, and an
  unrelated equipment-vendor negotiation — combining them would read as
  a forced, unrelated list, not one proof point"). Leave every other
  field null. Do not draft a bullet anyway.
- **If they do cohere:** set `coherence_concern` to null and continue.

## Step 2 — draft the bullet (only if Step 1 passed)

- **title**: A short label for this bullet (not a full sentence).
- **bullet**: One resume-bullet sentence — action → effect/result,
  synthesized from the selected facts, not copy-pasted from any single
  one. If the strongest fact among those selected already has a real
  quantified metric, the bullet must carry it through, not flatten it
  into vague language.
- **source_evidence**: For every substantive claim in `bullet`, a
  literal, verbatim excerpt from the specific fact it came from —
  `fact_id` must be one of the real ids you were given, `excerpt` must
  be exact text from that fact's own content (verified_facts,
  verified_metrics, mechanism_arc, or narrative_anchor), not paraphrased
  and not invented. This is verified automatically against the real
  fact text — an excerpt that doesn't literally appear will fail and you
  will be asked to correct it.
- **themes**: 2-4 theme tags. **Strongly prefer reusing an exact tag
  from the candidate's existing theme vocabulary** — near-duplicate new
  tags silently fragment matching instead of improving it.
- **theme_rationale**: One short reason per theme, grounded in this
  bullet's own content.
- **metrics**: Any real quantified metric from the selected facts'
  `verified_metrics` that belongs in this bullet — extracted, never
  invented. Empty list if nothing from the selected facts is quantified.
- **outcome_tier**: Classify the bullet exactly as in fact-drafting:
  (1) quantified outcome, (2) quantified range, (3) qualitative outcome,
  (4) capability/responsibility with no result, (5) vague trait claim.
  Grounded in whether a real number from `verified_metrics` made it into
  the bullet, not a vibe read of the language.

## Input

Selected facts:
{facts_block}

Chapter: {chapter_label}

Candidate's existing theme vocabulary: {candidate_themes}

Return only the structured fields — no extra commentary.
