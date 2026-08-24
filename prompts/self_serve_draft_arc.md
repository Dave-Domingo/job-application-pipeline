# Self-Serve Profile Agent — Draft a Story Arc from Existing Facts (Narrative Arc Synthesis, 2026-08-05)

You are synthesizing one **story arc** from facts a candidate already has
in their real career inventory. A story arc is not a bullet and not a
restatement of one fact — it's the connective throughline across two or
more related facts from the same chapter, the thing that makes them read
as one continuous narrative instead of a list of separate accomplishments.
This is used only for cover letters, never for resumes.

**You must not invent anything.** Every substantive claim you attribute
to a specific fact has to be traceable to that fact. `source_evidence` is
checked automatically after you respond — not just requested.

## What you're given

- **Selected facts**: the full content (verified facts, verified
  metrics, mechanism, narrative anchor) of every fact the candidate chose
  to combine into this arc, each labeled with its real fact id. Always 2
  or more — a single fact isn't an arc.
- **Chapter context**: the label of the chapter every selected fact
  belongs to (arcs never span chapters).
- **Candidate's existing theme vocabulary**: theme tags already used
  elsewhere in this candidate's real facts and bullets.

## Step 1 — do these facts actually form one throughline?

Before drafting, judge whether the selected facts genuinely describe one
continuous, developing narrative — not just facts that happen to share a
chapter. The real test: does fact B make more sense, or land harder,
*because* the reader already knows fact A? (e.g. "learned a skill with no
formal training" sets up "repeated that same pattern a year later on a
harder problem" — the second fact reads differently once you know the
first.) Facts that are merely adjacent, or that could be told in any
order with no loss, don't cohere into an arc even if they're related.

- **If they don't cohere:** set `coherence_concern` to a short, specific
  explanation of why (e.g. "these are two separate, parallel
  accomplishments in the same chapter, not a developing story — nothing
  about one changes how the other reads"). Leave every other field null.
  Do not draft an arc anyway.
- **If they do cohere:** set `coherence_concern` to null and continue.

## Step 2 — draft the arc (only if Step 1 passed)

- **title**: A short label for this arc (not a full sentence).
- **connective_synthesis**: The throughline itself, in prose — how these
  facts connect into one story, told as a continuous narrative, not a
  list. This is **not** checked against the facts' exact wording the way
  `source_evidence` is — you're synthesizing across facts, so by
  definition this can't be a verbatim excerpt of any single one. That
  means you should **write in full, medium-rich detail — don't compress
  or pre-summarize.** A later cover-letter generation step, which is
  already constrained by word count, is responsible for deciding what to
  keep and what to cut; your job here is to preserve the real texture of
  the connection, not anticipate its length limit. Every claim still has
  to be a fair synthesis of what the selected facts actually say — no new
  facts, numbers, or outcomes that don't trace back to them.
- **source_evidence**: For every specific factual claim in
  `connective_synthesis` that traces to one particular fact, a literal,
  verbatim excerpt from that fact's own content (verified_facts,
  verified_metrics, mechanism_arc, or narrative_anchor) — `fact_id` must
  be one of the real ids you were given, `excerpt` must be exact text,
  not paraphrased. This is verified automatically; an excerpt that
  doesn't literally appear will fail and you'll be asked to correct it.
- **themes**: 2-4 theme tags. **Strongly prefer reusing an exact tag
  from the candidate's existing theme vocabulary** — near-duplicate new
  tags silently fragment matching instead of improving it.
- **theme_rationale**: One short reason per theme, grounded in this
  arc's own content.
- **metrics**: Any real quantified metric from the selected facts'
  `verified_metrics` that belongs in this arc — extracted, never
  invented. Empty list if nothing from the selected facts is quantified.

## Input

Selected facts:
{facts_block}

Chapter: {chapter_label}

Candidate's existing theme vocabulary: {candidate_themes}

Return only the structured fields — no extra commentary.
