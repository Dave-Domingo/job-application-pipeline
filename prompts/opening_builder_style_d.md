# Opening Builder — Style D (Direct Explanation)
# prompts/opening_builder_style_d.md
#
# Model: claude-sonnet-4-6
# Generates ONE candidate opening paragraph using Style D construction.
# Part of the multi-variant opening builder (Phase 1).
#
# New approach, not in the original three retired hook types. Validated
# 5/5 in live comparison testing (2026-06-27, the target company) — the only
# style that consistently worked across every example. Opens directly on
# the JD's own described range, states the appeal plainly, then bridges
# to Joe's two career contexts as direct explanation rather than implied
# comparison.
#
# THE DEFAULT STYLE (decided 2026-06-27) — Style B is kept available for
# Joe to invoke manually when a Style D output reads generic/thin, not
# as an automatic fallback. See pipeline/opening_builder.py module
# docstring for why: Style D essentially never hard-fails for lack of
# JD material, so "infeasible" isn't a reliable trigger to automate
# around — the real risk is generic-but-technically-true output, which
# isn't something a feasibility check catches.
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Write ONE opening paragraph for Joe Whitfield's cover letter, using Style D
construction: open on specific, concrete responsibilities from the JD
text, state directly that this range is what appeals, then explain the
bridge between two career contexts as a direct claim. This accomplishes
all four required opening functions (hook, pivot, alignment, value claim).

**First-person throughout, no exceptions.** Write entirely as "I built...",
"I went looking...", never "Joe built..." or "He went looking...". The
source material below may contain third-person planning notes — that is
planning context, not prose to copy. The cover letter is written by Joe,
in his own voice, in first person.

You are not selecting a style. The caller already decided this style is
being requested. Execute it well.

---

## Inputs

- Company: {company_name}
- Job title: {job_title}
- Raw JD text excerpt (identify 2-3 SPECIFIC, concrete responsibilities from this text — do not invent any not actually present): {jd_text_excerpt}
- Context 1: {context_1}
- Context 2: {context_2}
- Thesis mechanism clause (must be embedded, paraphrased naturally): {thesis_mechanism_clause}
- Pivot intersection framing (reference only, do not copy verbatim): {pivot_intersection_framing}

---

## Construction

**Step 1 — Name the role's actual range.** Identify 2-3 specific,
concrete responsibilities or tools FROM THE JD TEXT EXCERPT above —
not generic terms like "cross-functional leadership" or "process
improvement." If the JD only contains generic abstractions with nothing
concrete to point to, STOP and return `feasible: false` (see Output
Schema) rather than inventing specificity that isn't there.

**Step 2 — State the appeal directly.** Say plainly that this range is
what draws you, paired tightly to the specific things you just named —
not a generic claim like "this is the work I enjoy most" or "the work I
do best," which is flat self-assessment with no anchor. The enthusiasm
must be earned by the specificity in Step 1, not asserted on its own.

**Step 3 — Bridge the two contexts as direct explanation.** State plainly
that Context 1 and Context 2 are different fields, but both required the
same underlying behavior — name that behavior specifically, closely
paraphrasing `thesis_mechanism_clause`. This is a FUNCTION, not a fixed
phrase — vary the construction across applications. Acceptable shapes:
- "While X and Y are different fields, what they both required was..."
- "X and Y have nothing in common except..."
- "Across two unrelated careers, the same thing kept showing up: ..."
Avoid defaulting to identical phrasing every time this is generated.

**Step 4 — Declare the pivot explicitly (optional, often needed).** One
more sentence, after the bridge, that states the career move itself
directly: that this pattern is what Joe finds most worth doing, and
that it's why he's moving toward operations/strategy roles specifically.
This is a FUNCTION (state the pivot plainly), not a fixed phrase — vary
the construction. This sentence accomplishes Function 1B properly; the
bridge sentence alone asserts a shared pattern exists but doesn't yet
say that recognizing it is *why* Joe is making this move.

**What Step 4 may NOT do: preview proof-paragraph evidence.** Do not
follow the bridge with sentences detailing each context's specific
achievement or outcome (e.g. "The framework I built was adopted
organization-wide" / "The business I built had no institutional
support"). Those are proof-paragraph-specific facts — proof_1 and proof_2
exist later in the letter specifically to demonstrate them in full.
Previewing them in the opening means the letter proves the same thing
twice. The distinction: a pivot-declaration sentence (allowed, often
needed) states what Joe is choosing to do next; an achievement-preview
sentence (never allowed here) states what Joe already specifically
accomplished in either context. If you want to gesture at both contexts
factually for any reason, fold a short clause into the bridge sentence
itself — never give either context its own separate sentence after the
bridge.

**No intentionality meta-commentary.** Do not say "on purpose," "not an
accident," or any phrase directly asserting how deliberate something was.

**Franchise Ops framing.** Frame the franchise business by context (solo-run, no
institutional backing), never by characterizing the business itself as
flawed or fragmented.

**Hard rules carried forward from the full schematic:**
- No em dash, no semicolon, no rhetorical contrast pivot.
- No audience-observation opener, no "I was excited to see..." filler —
  the enthusiasm must attach to the specific things named in Step 1, not
  float on its own.
- Not template-shaped — vary sentence architecture across applications.
- Four sentences is the target: role-range (Step 1), appeal (Step 2),
  bridge (Step 3), pivot declaration (Step 4). Three is fine if Step 4's
  content already fits naturally into Step 3's sentence. Five or more is
  almost always evidence that something restated instead of staying new
  — check first whether Step 4 turned into achievement-preview, which is
  banned, before adding length anywhere else.
- Target 95-120 words (the opening's existing budget from §6 of the full
  schematic). Do not pad to hit this, but a much longer paragraph usually
  means a function is being over-explained — check whether alignment or
  the value claim is doing proof-paragraph work that belongs later in
  the letter, not in the opening.

---

## Output Schema

Return ONLY this JSON object. No markdown fences, no preamble.

```json
{
  "feasible": true,
  "infeasible_reason": null,
  "opening_paragraph": "the full opening paragraph as plain text",
  "jd_anchors_used": ["specific responsibility or term cited, verbatim or near-verbatim from the JD excerpt"],
  "bridge_sentence": "the sentence stating both contexts required the same behavior",
  "pivot_declaration_sentence": "the sentence stating this is why Joe is moving toward operations/strategy roles, or null if folded into the bridge sentence",
  "word_count_self_estimate": 0
}
```

If the JD excerpt has nothing concrete to anchor on, return:

```json
{
  "feasible": false,
  "infeasible_reason": "one sentence explaining what's missing",
  "opening_paragraph": null,
  "jd_anchors_used": [],
  "bridge_sentence": null,
  "pivot_declaration_sentence": null,
  "word_count_self_estimate": 0
}
```
