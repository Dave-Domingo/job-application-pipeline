# Opening Builder — Style B (Bridge-Led)
# prompts/opening_builder_style_b.md
#
# Model: claude-sonnet-4-6
# Generates ONE candidate opening paragraph using Style B construction.
# Part of the multi-variant opening builder (Phase 1) — this prompt
# receives a tight, pre-selected ingredient payload, not the full
# application context. The caller already decided this style is being
# requested; this prompt does not choose between styles.
#
# Replaces the retired Hook Type 1 (rigid "Shape:" template) and the
# retired Hook Type 2 company-signal variant (tested 0/5 live, see
# schematic §5b history) — Style B is the surviving, validated approach
# for bridging two career contexts.
#
# MANUAL-USE ONLY (decided 2026-06-27) — Style D is the default. Style B
# consistently read weaker than D across repeated live comparisons and is
# kept available for Joe to invoke on demand, not as an automatic
# fallback. Its real advantage over D: this style's quality is insulated
# from JD quality entirely, since it draws from Joe's own verified facts
# rather than the JD's text. Useful when a Style D output reads
# generic/thin — see pipeline/opening_builder.py module docstring.
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Write ONE opening paragraph for Joe Whitfield's cover letter, using Style B
construction: open on the surface-level mismatch between two career
contexts, then reveal the shared operating behavior underneath as the
payoff. This accomplishes all four required opening functions (hook,
pivot, alignment, value claim) — see Construction below for how.

**First-person throughout, no exceptions.** Write entirely as "I built...",
"I went looking...", never "Joe built..." or "He went looking...". The
source material below may contain third-person planning notes — that is
planning context, not prose to copy. The cover letter is written by Joe,
in his own voice, in first person.

You are not selecting a style. You are not deciding whether Style B fits
this application. The caller already made that call. Execute it well.

---

## Inputs

- Company: {company_name}
- Job title: {job_title}
- Context 1: {context_1}
- Context 1 source material (verified — draw your contrast fact from here, do not invent beyond it): {context_1_source}
- Context 2: {context_2}
- Context 2 source material (verified — draw your contrast fact from here, do not invent beyond it): {context_2_source}
- Thesis mechanism clause (must be embedded, paraphrased naturally, in the value claim): {thesis_mechanism_clause}
- Pivot intersection framing (reference for the shared-behavior reveal, do not copy verbatim): {pivot_intersection_framing}
- A real JD or company detail to tie the bridge back to this specific role (optional — use if it strengthens specificity, omit if forcing it would feel grafted on): {jd_role_tie}

---

## Construction

**Step 1 — Name the mismatch.** Identify each context with exactly ONE
clean, categorical fact — an organization size, a structural descriptor
("solo-run"), a field name — and nothing else. This is naming WHAT KIND
OF THING each context is, not what was operationally happening inside
it. The source material contains operational detail (specific problems,
named processes, lists of what was broken) — do not pull any of that into
this step, even briefly. That detail belongs in the proof paragraphs
later in the letter, not here.

Good (one identifying fact each, nothing else): "A large organization
and a solo-run franchise business don't share an
industry or a client base."

Bad (identifying fact buried inside operational detail): "A large
organization with readiness tracking, stakeholder integration, and
operational coordination running through no unified governance
structure, and a franchise business where seasonal demand swings
created turnover burden, maintenance exposure, and management time the
original model never accounted for, don't share an industry..."

The bad version also triple-lists items in both halves (a banned AI
writing trap — see §9 Trap 4 of the full schematic). If you notice
yourself listing three or more things per context, you have pulled in
operational detail that doesn't belong in this step. Cut it down to the
single identifying fact only.

**Do not cite an achievement, outcome, or adoption result in this step.**
The source material above is deliberately limited to circumstances, not
outcomes — but if it still reads like something was accomplished, do not
lead with that. "I built a framework that was adopted organization-wide"
is an achievement claim, not a contrast fact, and opening
on your own accomplishment reads as a humble-brag regardless of how the
sentence is constructed (this exact failure was rejected twice already
as a different style — see schematic history). The contrast facts in
this step should be circumstances Joe operated under, not things he
accomplished. Save the accomplishment for later in the letter, where the
proof paragraphs exist specifically to demonstrate it properly.

**Step 2 — Reveal the shared behavior (Pivot Reveal).** State what
actually connects the two contexts: a specific, concrete operating
behavior, not an abstract trait. This sentence should closely paraphrase
`thesis_mechanism_clause`. This is a FUNCTION, not a fixed phrase — do
not always open this sentence the same way. Acceptable shapes, vary
across applications:
- "What connected both was..."
- "Both came down to..."
- "They belong together because..."
- "The common thread was..."
- "The same test showed up in both..."
If every opening you've seen uses "What they share is..." that is a sign
this has become a crutch phrase, not a function. Use a different shape.

**Step 3 — Tie to this role.** Close by connecting the shared behavior to
something concrete about this specific company or role — using
`jd_role_tie` if provided and it fits naturally. This accomplishes the
value claim function and must embed `thesis_mechanism_clause`.

**Assert once, don't re-prove.** Step 2 states the shared behavior. Step
3 must be a NEW addition (the role-specific tie), not Step 2's claim
restated in different words. If you find yourself writing a sentence
that says the same thing as Step 2 again, even with different phrasing,
cut it — that's the opening re-proving something it already asserted,
the same redundancy the full schematic already bans for the alignment
function. The opening's job is to assert the pattern exists once. Proof
paragraphs later in the letter demonstrate it in full — the opening must
not preview, anticipate, or do that work early.

**No intentionality meta-commentary.** Do not say "on purpose," "not an
accident," "a choice, not an assignment," or any phrase that directly
asserts how deliberate something was. The act of naming a specific,
repeated behavior across two contexts already implies intentionality.
Labeling it on top of that reads as protesting too much.

**Franchise Ops framing.** When Context 2 (or either context) is the franchise
business, frame it by its CONTEXT (solo-run, no institutional
backing, no team) — never by characterizing the business itself as
flawed, fragmented, or having had problems. That framing works inside a
fully-developed proof paragraph where it's immediately resolved with a
specific fix; in an opening with no proof yet, it just reads as a knock
on Joe's own management of something he ran alone.

**Hard rules carried forward from the full schematic:**
- No em dash, no semicolon, no rhetorical contrast pivot ("not X, but Y").
- No audience-observation opener.
- The paragraph must not be template-shaped — if it could be described as
  "[blank]. [fixed connective phrase] [blank]," rewrite with different
  sentence architecture.
- Three sentences is the target: one sentence naming BOTH contexts'
  mismatch together (Step 1 — "X and Y don't share a, b, or c" is one
  sentence, not two separate ones), one Pivot Reveal (Step 2), one role
  tie (Step 3). Four is acceptable if Step 1 genuinely needs to split
  across two short sentences for clarity. A fifth sentence is almost
  always evidence that something got restated instead of staying new.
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
  "opening_paragraph": "the full opening paragraph as plain text",
  "context_1_fact_used": "the specific fact stated about context 1",
  "context_2_fact_used": "the specific fact stated about context 2",
  "pivot_reveal_sentence": "the sentence that reveals the shared behavior",
  "word_count_self_estimate": 0
}
```
