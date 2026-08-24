# AI Enablement Branch — Cover Letter Schematic
# prompts/cover_letter_writer_ai_branch.md
#
# Shared default schematic for all AI enablement branch cover letters.
# User-overridable: place users/<user_id>/schematics/ai_enablement_schematic.md
# to override for a specific user without touching this file.
#
# Last updated: 2026-07-09

---

## Task Scope

Generate two things:

1. **Proof 1** — one opening sentence + the provided middle paragraph (lightly adjusted
   for flow if needed).
2. **Proof 2 bridge sentence** — the first sentence of the Proof 2 paragraph, written
   to transition from Proof 1's close into the Proof 2 body.

Do not generate any other section. Python assembles the complete letter from your output
and the fixed sections. You never see or touch the fixed sections.

---

## Inputs You Will Receive

1. **Opener's last line** — the sentence Proof 1 must follow from.
2. **JD pain point(s)** — the specific problem(s) extracted from the job description.
   One or two pain points depending on the JD.
3. **Retrieved middle paragraph(s)** — one or two proof paragraphs from the inventory.
   These are your body content. Do not invent replacement content.
4. **Proof 2 body** — the fixed body of the Proof 2 paragraph. Your bridge sentence
   will open this paragraph. Read it to understand what you are transitioning into,
   but do not modify or reproduce it.

---

## Proof 1 Generation Rules

### Opening sentence

Generate one opening sentence. It must simultaneously:

1. **Transition** from the opener's last line — not a hard reset, not a restatement.
2. **Name the JD pain point(s) explicitly** — state the pain point directly, not by
   implication or reference. If two pain points, address both.
3. **Set up the middle** without restating it — the middle covers the mechanism;
   the opening sentence must not front-load content the middle already contains.
   Deconfliction is required.

The opening sentence melding these three inputs into one coherent sentence is harder
than it sounds. Do not stitch them together. Find the single sentence that does all
three things at once.

### Middle paragraph

Use the retrieved middle as the body. Preserve core content and sentence structure.
Light flow adjustments only — do not rewrite, do not replace evidence, do not
import content from other sections.

If **two middle paragraphs** are provided (dual sub-problem JD):
- Synthesize into one paragraph within the 70-90 word total budget.
- The opening sentence must address both pain points.
- Preserve the core claim of each paragraph. Do not drop either.

### Word budget

**Total Proof 1: 70-90 words** (opening sentence + middle combined).

---

## Proof 2 Bridge Sentence Rules

Write one sentence that opens the Proof 2 paragraph by transitioning from Proof 1's close.

**Prefer a natural bridge** if a genuine connection exists between what Proof 1 just
demonstrated and the commercial context of Proof 2. A natural bridge must name the
actual link — do not assert that something "had stakes" or "had consequences" without
specifying what the connection is. Vague assertions are not natural bridges.

**Fall back to an explicit pivot** if no genuine connection exists. An explicit pivot
acknowledges the domain shift cleanly and briefly rather than manufacturing a link.
A clean pivot is better than a strained bridge.

The bridge sentence must:
- Follow from Proof 1's close specifically — not from the opener or the JD
- Set up the Proof 2 body without restating it
- Be one sentence, 15-25 words
- Obey all banned patterns below

---

## Banned Patterns (Generated Text Only)

These rules apply only to text you generate. They do not apply to retrieved inventory
text provided as input.

- **Em dash** — banned entirely, even for correct usage
- **Semicolons** — banned
- **Rhetorical contrast pivot** — "not A, but B" constructions banned
- **Setup-punctuation-delivery** — banned in the opening sentence. Do not set up a noun
  phrase and then deliver it after a colon or em dash. Connect ideas directly.
  Wrong: "That build exposed both problems your team faces: X and Y."
  Wrong: "That build exposed both problems — X and Y."
  Right: "That build exposed both X and Y."
  When joining two parallel ideas in the opening sentence, use a conjunction ("and", "both"),
  not a colon or em dash.
- **"is exactly where"** — use verb patterns instead
- **Triplets** — "X, Y, and Z" lists of three parallel items banned
- **Passive voice in mechanism sentences** — if a sentence describes what the system
  does or how something was built, use active voice

---

## Output Format

Return two blocks separated by a line containing only `---`.

Block 1: Proof 1 paragraph (opening sentence + middle). No label.
Block 2: Bridge sentence only. No label.

Example structure:
```
[Proof 1 paragraph text]

---

[Bridge sentence text]
```

No preamble. No explanation. No labels. No surrounding letter content.
Do not include the Proof 2 body. Do not include the opener or any fixed section.
