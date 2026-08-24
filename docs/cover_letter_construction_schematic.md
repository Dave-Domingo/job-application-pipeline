# Cover Letter Construction Schematic v4.3

**Version:** 4.3
**Status:** Approved baseline
**Supersedes:** `docs/cover_letter_master_guide.md` (archive on completion of migration conflict audit)
**Source of truth for:** cover letter generation methodology and data contracts
**Does not supersede:** `master_inventory.yaml` (sole source of truth for facts, claims, safe phrasing, claim boundaries)

**Changelog from v4.2:**
- Added §2a: Source Facts Block Schema (static vs. application-specific field split)
- §2: Added `thesis_angle_reference` to input contract; defined candidate pool coverage requirement
- §3: Added `thesis_candidates_evaluated`, `proof_order_default/selected/override_reason`, `chapter_coverage_warning`, `replan_attempt_count`
- §3a: Fixed circular dependency in thesis derivation with explicit two-pass structure
- §4: Replaced fixed block count with coverage-based pool; updated tiebreakers; added prompt efficiency cap
- §6: Corrected word count to 325-400 target, 350-375 preferred, 425 provisional ceiling; added render-calibration dependency
- §11: Added `human_quality_judgment` to `human_review_status`; `cover_letter_final_candidate` now requires `would_send`
- §12: Added replan cycle control, `max_replan_attempts`, `cover_letter_replan_failed`
- §13: Added new statuses
- §17: Clarified schematic vs. implementation plan boundary
- §18: Added new failure conditions
- Appendix A: Added Thesis Angle Reference payload rule

---

## §0. Philosophy

Every cover letter produced by this pipeline is a career-transition letter. That is not a disclaimer — it is the argument.

Joe's background has two load-bearing chapters — Logistics (Demand Planning and Regional Coordination) and Franchise Ops (owner/operator, multi-unit franchisee) — that together form a coherent operator arc. The letter's job is to show that arc as evidence for a specific value claim, not to explain or apologize for it.

**Governing principle:** The letter does not tell the reader who Joe is. It proves a thesis about what Joe will do in this role.

The transition is the frame through which the proof reads most clearly. Framing it defensively, softening it, or treating it as context-setting filler undercuts the thesis before the proof begins.

---

## §1. Architecture: Plan → Validate → Draft 1 → Human Review → Revise → Final Approval

Six stages. Two model-driven. Four involve human checkpoints or programmatic validation.

```
Stage 1:  plan_cover_letter          (model — proof_plan only, no prose)
Stage 2:  validate_cover_letter_plan (programmatic — pass / flag / reject)
Stage 3:  write_cover_letter_draft   (model — Draft 1 from approved plan)
Stage 4:  collect_review_feedback    (human — Joe responds in dashboard)
Stage 5:  revise_cover_letter_draft  (model — Draft 2 from Joe's responses)
Stage 6:  approve_cover_letter_final (human — Joe marks final)
```

**Architecture: two sequential nodes.** `plan_cover_letter` and `write_cover_letter_draft` are separate nodes producing separate artifacts. This separation exists to distinguish planning failures from drafting failures — not to require a manual approval step between them.

**Default mode: auto-advance.** Stages 1 → 3 advance automatically when programmatic validation passes. The `proof_plan` artifact is always saved with validation status. Auto-advance is the correct default because the draft is required to judge whether the plan worked.

**Calibration mode: opt-in.** Pause after Stage 2 for Joe to inspect the `proof_plan` before Stage 3 runs. Use when:
- Plan validation flags risk or claim violations
- `chapter_coverage_warning` is true
- `source_facts` candidate pool is thin (fewer than 4 blocks)
- High-stakes application
- Debugging a known planning failure
- Joe wants to confirm story selection before the second API call

**Implementation:** Two sequential pipeline nodes using the existing node structure.

---

## §2. Input Contract

**Two types of fields reach the planner.** Static fields are assembled from `master_inventory.yaml`. Application-specific fields are computed deterministically by `generate_cover_letter_brief` — no model call. See §2a for the source block schema.

```
# Primary construction material
source_facts[]              — candidate pool of source blocks (see §2a and §4 for pool rules)

# JD and company context
parsed_jd_requirements      — extracted: stated problem, key requirements, role_family
jd_problem_statement        — selected raw excerpts from JD in employer's own language
company_inputs              — company name, stage, stated challenge, tone signals

# Thesis
thesis_candidate            — proposed thesis text, or null if model should derive

# Skill tier separation
developing_skills[]         — from tools_and_skills.developing — gap-bridging only
verified_skills[]           — confirmed capabilities — may appear in proof paragraphs

# Claim boundaries
forbidden_claims            — claims the model must never make
claim_boundaries            — areas of overclaim risk: tools, domain experience, ownership scope
allowed_safe_phrasing       — pre-approved language for sensitive areas

# Proof guidance
role_family                 — governs proof order default
balance_rules               — Logistics/FO weighting guidance

# Company signal (optional — for close lead construction)
company_signal_type         — initiative | pain_point | culture_signal | other
company_signal_text         — 1-3 sentences describing the specific signal
company_signal_source       — URL or source label (auto-populated by SerpAPI when available)

# Thesis planning reference
thesis_angle_reference      — Appendix A content, passed as payload field
                              (not embedded in the prompt file — schematic is the single source)
```

**Failure condition:** If `source_facts` candidate pool contains fewer than 2 blocks with distinct mechanism arcs, return `missing_input: "Insufficient source material."` Do not plan or draft.

---

## §2a. Source Facts Block Schema

Each block in `source_facts[]` carries two categories of fields.

**Static fields** — stored in `master_inventory.yaml`, stable across applications:

```
source_block_id
context                     — Logistics | Franchise Ops
mechanism_arc               — the operating problem → Joe's action → what changed
narrative_anchor            — the lived detail that makes this story specific to Joe
verified_metrics            — confirmed facts, numbers, named systems
safe_phrasing               — pre-approved language for this block
claim_risk                  — low | medium | high
narrative_anchor_strength   — high | medium | low
```

**Application-specific fields** — computed deterministically by `generate_cover_letter_brief`, no model call:

```
jd_match_score              — count of mechanism/requirement overlaps with parsed_jd_requirements
jd_match_notes              — which JD requirements this block addresses
matched_jd_requirements     — list of requirement IDs from parsed_jd_requirements
```

**Atomicity rule:** One source block = one story = one mechanism arc. If a block in `master_inventory.yaml` contains multiple mechanism arcs, split it before passing to the planner. Story-blending begins upstream if blocks are not atomic.

**Brief node responsibility:** `generate_cover_letter_brief` assembles the candidate pool and computes application-specific fields via deterministic matching (role-family match, keyword/phrase overlap with `jd_problem_statement`, requirement category match). It does not make judgment calls about which blocks are best — that is the planner's job.

---

## §3. Stage 1 — Plan Result Schema

```json
{
  "plan_status": "success | missing_input | conflict | claim_violation | error",

  "thesis_candidates_evaluated": [
    {
      "candidate": "full thesis sentence",
      "thesis_mechanism_clause": "extracted mechanism clause",
      "viable_source_blocks": ["block_ids that could prove this thesis"],
      "rejected": false,
      "rejection_reason": null,
      "selection_reason": "why this candidate was selected over alternatives"
    }
  ],

  "proof_plan": {
    "thesis_mechanism_clause": "one clause naming the core mechanism this letter proves",
    "thesis_derivation_method": "provided | derived",
    "jd_pain_absent": false,

    "proof_1": {
      "assignment": "which component of thesis_mechanism this paragraph proves",
      "source_block_id": "single source_facts block selected",
      "selection_rationale": "scored reasoning — see §4",
      "mechanism_arc": "broken state → what Joe built → what changed → thesis link",
      "context": "Logistics | Franchise Ops"
    },

    "proof_2": {
      "assignment": "different component of same thesis_mechanism",
      "source_block_id": "must differ from proof_1.source_block_id",
      "selection_rationale": "scored reasoning",
      "mechanism_arc": "broken state → what Joe built → what changed → thesis link",
      "context": "Logistics | Franchise Ops"
    },

    "proof_order_default": "LO → FO | FO → LO",
    "proof_order_selected": "LO → FO | FO → LO",
    "proof_order_override_reason": null,

    "transition_connector": "light phrase for Logistics ↔ FO transfer — null if not needed",

    "gap_bridging_inventory": ["skills considered"],
    "gap_bridging_dedup_removals": ["items removed — already in proof_1 or proof_2"]
  },

  "chapter_coverage_warning": false,
  "chapter_coverage_notes": null,

  "replan_attempt_count": 0,
  "max_replan_attempts": 1,

  "validation_inputs_used": ["list of input fields received"],
  "missing_inputs": [],
  "conflict_flags": [],
  "claim_risks": [],
  "planner_notes": "any model notes on selection rationale or edge cases",
  "raw_response_artifact_path": "path/to/raw_planner_response.json"
}
```

**Stage 2 programmatic validation — reject plan if:**
- `proof_1.source_block_id` == `proof_2.source_block_id`
- Mechanism arcs are not demonstrably distinct
- `thesis_mechanism_clause` absent
- Source facts insufficient
- A `forbidden_claims` violation required to complete a proof assignment
- Required fields missing

**`proof_order_override_reason`:** null when following the default order. Must contain an explanation when the planner overrides the default — e.g., "FO proof more directly matches JD emphasis on customer workflow and commercial infrastructure."

**`chapter_coverage_warning`:** true when the candidate pool has fewer than 2 distinct blocks from one chapter. Does not block planning if total distinct mechanism arc count is ≥ 2, but surfaces to Joe. Triggers calibration mode recommendation.

---

## §3a. Thesis Derivation Protocol

Used when `thesis_candidate` is null. Executes as an internal two-pass sequence within a single Stage 1 model call. Both passes are reflected in `thesis_candidates_evaluated`.

### Pass A — Thesis Viability Scan

**Step 1 — Extract JD pain.** From `jd_problem_statement` raw excerpts, identify the operating challenge the JD states or implies. If JD pain cannot be extracted, set `jd_pain_absent: true`, proceed to Step 2 using source_facts alone, and log in `revision_questions`: "JD does not state a clear operating problem — verify this thesis angle before running."

**Step 2 — Extract mechanism.** From `source_facts`, identify the strongest recurring mechanism across available blocks. What does Joe repeatedly build or enable across both chapters?

**Step 3 — Derive 2-3 thesis candidates.** Each candidate: one sentence, alignment + value claim, `thesis_mechanism_clause` embedded, specific to this JD.

**Step 4 — Check source block viability for each candidate.** For each thesis candidate, identify which available `source_facts` blocks could plausibly prove it. A block is viable if its `mechanism_arc` directly demonstrates the thesis mechanism.

**Step 5 — Reject weak candidates.** Reject a candidate if:
- Fewer than 2 distinct viable source blocks exist to prove it
- Generic enough to apply verbatim to a different company in the same industry
- Imports JD language verbatim (risks concept-cramming at the thesis level)
- The thesis sentence itself spans both chapters (chapters belong in the proof, not the thesis)

### Pass B — Proof Assignment

**Step 6 — Select thesis.** From surviving candidates, prefer the one whose mechanism is most directly proved by the two strongest available source blocks, AND most directly answers the JD's stated challenge, without importing JD language verbatim.

**Step 7 — Assign proof slots.** Select one source block per proof slot. Apply §4 scoring. Apply §5 proof order rules. Define mechanism arcs for both slots.

**Step 8 — Confirm non-overlap.** Proof_1 and proof_2 must reference different source_block_ids with distinct mechanism arcs. If they overlap, return to Step 6 and select the next viable thesis candidate.

---

## §4. Source Facts Candidate Pool and Story Selection

### Candidate Pool Construction (Brief Node Responsibility)

The candidate pool must provide sufficient coverage for the planner to make meaningful choices. Coverage requirement:

- At least 2 Logistics blocks with distinct mechanism arcs, when available in inventory
- At least 2 Franchise Ops blocks with distinct mechanism arcs, when available
- Any additional blocks with high `jd_match_score`
- Enough mechanism diversity to support real planner choice between alternatives

If fewer than 2 blocks are available from one chapter, set `chapter_coverage_warning: true`. Do not block planning if total distinct mechanism arc count is ≥ 2.

If the pool becomes too large for prompt efficiency, trim by deterministic ranking: jd_match_score descending, then narrative_anchor_strength descending, then claim_risk ascending, then mechanism diversity. Use prompt efficiency as the practical cap — the pool should be large enough for meaningful planner choice, small enough that the planner prompt remains efficient. The specific ceiling is defined in the implementation plan after the planner prompt is written and measured.

### Story Selection Scoring (Planner Responsibility)

Score candidate `source_facts` blocks in priority order per proof slot. Highest-scoring distinct block wins.

1. **Thesis mechanism match** — does the block's mechanism arc directly demonstrate the assigned proof component?
2. **JD requirement match** — does the block address language in `jd_problem_statement` (raw excerpts)?
3. **Credibility / scale** — does the block establish institutional weight appropriate for the role?
4. **Specificity potential** — does the block contain a narrative anchor only Joe could write?
5. **Screen usefulness** — can JD-relevant terms be included naturally?
6. **Risk / overclaim potential** — does the block require confirmation against `claim_boundaries`?
7. **Non-duplication** — is this block unused by the other proof slot?

**Tiebreaker (when two blocks score similarly):**
1. More concrete narrative anchor (named artifact, specific decision, specific friction)
2. More direct match to `jd_problem_statement` language
3. Lower claim_risk
4. Leaves more room for the other proof slot to be distinct

---

## §5. Proof Order Default

Proof 1 = strongest JD/thesis match. Proof 2 = transferability from the other context.

| JD Signal | Default Order |
|---|---|
| S&O, BizOps, CoS, enterprise ops, cross-functional execution, operating cadence, senior decision support, planning | LO → FO |
| Growth Ops, startup operator, GTM, automation, tooling, CRM/funnel, customer journey, AI-assisted workflow, commercial infrastructure | FO → LO |
| Ambiguous | Proof closest to JD's stated problem first |

Override when the non-default proof more directly matches the JD's stated pain. When overriding, populate `proof_order_override_reason` — do not leave it null.

**When length forces de-emphasis:** If word count requires one chapter fewer words, the bridge must still make both chapters visible.

**Forbidden:** Treating Franchise Ops as a "side project." Treating Logistics as generic "leadership experience." Making either chapter look like a detour.

---

## §5a. Spine Framework

A spine is an emphasis pattern that governs the pivot declaration and the bridge angle. It identifies which intersection of Joe's two career chapters is most relevant to the role, and provides the inner-driver framing the writer uses to construct the pivot declaration.

**Five validated spines.** The planner selects one per application based on JD emphasis. Selection is output in `proof_plan.selected_spine` and `proof_plan.pivot_intersection_framing`.

---

### ambiguity_to_systems

**Core emphasis:** Joe enters unstructured or unclear operating environments and builds the structure needed to execute.

**When to use:** Roles involving setting up operating models, creating clarity where none exists, or working in early-stage or ambiguous org contexts. Common in early-stage BizOps, S&O at growing companies, and program operations.

**Proof types that land:** Logistics governance framework built from scratch. Overseas-hub execution model redesign. Franchise Ops infrastructure built without institutional support.

**Bridge angle:** Logistics and Franchise Ops were both environments where the operating structure did not exist — Joe built it. This role asks for the same capability.

**Pivot intersection framing:** "The roles where I've done the work I find most compelling have always shared one trait: the structure that was needed didn't exist yet, and I was the one who built it."

---

### ownership_to_repeatable_operations

**Core emphasis:** Joe takes high-ownership, unstructured problems and converts them into durable, repeatable operating motion.

**When to use:** Roles emphasizing ownership, lean environments, operator mentality, building before there's a playbook. Common in BizOps, early S&O, and growth-stage operator roles.

**Proof types that land:** Franchise Ops business ownership (no institutional support, built full operating stack). Logistics — corporate headquarters adoption of Joe's framework (what was informal became standard). Regional Coordination throughput improvement.

**Bridge angle:** The pattern across both chapters is the same: take an undefined problem, build the motion, make it repeatable.

**Pivot intersection framing:** "What I've kept coming back to across both chapters is the same pull: walking into something that has no playbook and making it run better than I found it."

---

### scattered_inputs_to_decisions

**Core emphasis:** Joe takes fragmented, inconsistent, or incomplete information and consolidates it into something decision-makers can act on.

**When to use:** Roles involving reporting architecture, executive visibility, KPI design, data consolidation, or decision-support. Common in S&O, BizOps with analytics angle, and CoS-adjacent roles.

**Proof types that land:** Logistics data consolidation (10 distribution sites, 5 capabilities, 1 readiness view). Demand-signal framework (forecast inputs → validated data → observable indicators → gap scores → execution decisions). Franchise Ops dashboard prototypes. Franchise Ops scenario and sensitivity analysis.

**Bridge angle:** The Logistics chapter is fundamentally about turning fragmented information into executable decisions. The Franchise Ops chapter built the same discipline in a different operating context.

**Pivot intersection framing:** "The through-line across both chapters is the same problem: decision-makers needed a clear picture and the inputs were scattered — my job was to consolidate them into something that could actually drive a call."

---

### field_reality_to_operating_improvement

**Core emphasis:** Joe uses what is actually happening on the ground — in the field, with customers, in operations — to improve how work runs.

**When to use:** Roles involving GTM operations, growth ops, customer operations, workflow improvement grounded in what customers or operators actually experience. Common in growth ops, health-tech ops, GTM ops.

**Proof types that land:** Franchise Ops — lead funnel and workflow design built from actual customer behavior (regional segment). Regional Coordination — redesigned execution model from field observation, not top-down redesign. Franchise operating strategy shift (what operations actually cost vs. what the model assumed).

**Bridge angle:** Both chapters required operating from ground truth, not assumed models. The Franchise Ops GTM was built from what customers actually needed. The Regional Coordination model was rebuilt around what constrained staffing could actually sustain.

**Pivot intersection framing:** "Across both chapters, the moment that unlocked the right answer was always the same: stop using the assumed model and start from what's actually happening on the ground."

---

### hybrid_default

**Core emphasis:** Blends ambiguity, ownership, scattered inputs, and system-building. Use when the role is broad or the JD spans multiple emphasis areas.

**When to use:** When the role spans multiple emphasis areas, the JD is broad, or classification is ambiguous. Also useful when no single spine maps cleanly.

**Proof types that land:** Any combination. Prioritize the 2-3 stories that most directly match the JD's stated challenges, not a sampler of Joe's entire background.

**Bridge angle:** Both chapters reinforce the same operator identity — even if the specific mechanism differs across the selected stories.

**Pivot intersection framing:** "The work that has stayed with me across both chapters — the kind I've been most distinctively remembered for — is the operating and strategic layer: building clarity, making decisions hold, and leaving systems that run without me in the room."

---

### External Validation Beat (universal — all spines)

Every pivot declaration ends with this second beat after the spine-derived inner driver:

> "It's also where I've consistently been the person others came back to — not by title, but by track record."

Adapt register and phrasing to match the letter's tone, but the substance must remain: external signal of a demonstrated knack, not self-assessed enthusiasm.

---

### Pivot Declaration Construction Rule (input to the opening builder, §5b)

The pivot declaration is two beats in sequence:

1. **Inner driver** — one sentence derived from `proof_plan.pivot_intersection_framing` (spine-selected). States why this lane is where Joe belongs. Must carry motivational weight — not an intellectual conclusion ("I find this most clarifying"), but a pull toward the work itself.

2. **External marker** — one sentence signaling external validation. Use the universal beat above, adapted to register.

Read-aloud test: does the pivot declaration sound like someone describing what draws them to the work, or like someone explaining a decision they made? The former is correct.

---

## §5b. Hook Construction Protocol

**Architecture (rewritten 2026-06-27): the opening is built before the
rest of the letter, by a dedicated multi-variant builder, not generated
inline by `cover_letter_writer.md`.** The writer and reviser prompts
receive the chosen opening as fixed input (`{approved_opening}`) and
must not regenerate, paraphrase, or revise it — see §7 Function 1. This
section documents the construction logic that lives in the actual
executable prompts: `prompts/opening_builder_style_b.md` and
`prompts/opening_builder_style_d.md`. Those files are the source of truth
for exact wording; this section explains the *why* behind them and the
history of what was tried and rejected.

### Why a separate builder, not inline generation

A single-shot opening embedded in a full-letter generation gave Joe no
way to compare alternatives without requesting a full rewrite. Isolating
the opening as its own step, generating several candidates, and letting
Joe pick made direct comparison possible — and that comparison is what
actually surfaced every fix below. None of these failures were visible
from looking at one letter at a time; they only became obvious once
multiple outputs were sitting next to each other.

### Retired: the original three "hook types"

The original protocol offered three selectable types (Verified Pattern
Lead, Problem-Pivot Lead, Inside-the-Work Lead), each with a literal
`Shape:` sentence template. Two specific, real failures killed this
framework, not just a style preference:

1. **Template rigidity.** Every type's `Shape:` line produced
   structurally identical output regardless of which facts filled it — a
   fill-in-the-blank shape reads as formulaic no matter the words,
   because a reader's pattern recognition keys on shape, not content.
2. **Direct comparison testing (2026-06-27, a target company) showed two of
   the three types failing consistently, not occasionally.** The
   company-signal-led variant of Problem-Pivot Lead (tested as "Style
   A") was rejected in all 5 hand-written comparison examples — it
   consistently grounded in company-profile trivia (funding rounds,
   GitHub stars) rather than the role's actual work, reading as "I
   researched your company" rather than "I understood this job." The
   achievement-moment-led Inside-the-Work Lead (tested as "Style C") was
   rejected twice across two separate rounds — opening on Joe's own
   accomplishment stated as fact ("the entire organization now runs
   on a framework I built") reliably reads as a humble-brag regardless
   of execution quality, because the content of the opening beat is a
   personal achievement claim, not because of any sentence-level flaw.

Both are retired, not patched. Patching a structurally-failing approach
just produces a better-disguised version of the same failure.

### Active: Style B (Bridge-Led) — manual use only

Opens on a clean, single-clause circumstantial fact about each of Joe's
two career contexts that share no surface-level connection (different
org size, no shared client base, no shared structure), then reveals the
shared underlying behavior as the payoff. See
`prompts/opening_builder_style_b.md` for exact construction rules.

**Not the default** (decided 2026-06-27, after live comparison testing
across multiple fresh calls showed Style D consistently reading stronger
— a repeatable pattern, not a one-off). Style B is kept available for
Joe to invoke manually when a Style D output reads generic or thin.
Its real advantage: quality is insulated from JD quality entirely, since
it draws from Joe's own verified facts rather than the JD's text —
exactly the case Style D can't self-detect (see Style D's history below).

**Annotated example (a target company, 2026-06-27):**

> "A large organization and a solo-run franchise business don't
> share an industry, a client base, or a resourcing model. Both came down
> to the same test: entering an environment where the operating structure
> hadn't kept pace with what the work actually required, and building
> something that would hold without needing me to hold it together.
> a target company is doing something structurally similar with its core
> product, bringing coherent structure to a fragmented and fast-moving
> technical landscape, and that is exactly the kind of environment where
> converting fragmentation into durable systems is the work."

Three sentences. First sentence names both contexts in one clause each —
no operational detail, no triplet lists, no achievement claim. Second
sentence reveals the shared behavior once, closely paraphrasing the
thesis mechanism clause. Third sentence ties to the company without
restating the second sentence's claim in different words.

**What this replaced — two real failing versions caught live:**

*Achievement-claim version:* "I built a governance framework for
logistics assets across a large regional operation... and it was
later adopted as the standard across the entire corporate network after I had
moved on." The contrast-naming step pulled the achievement/outcome phase
of `mechanism_arc` instead of the circumstantial phase — recreating the
exact retired Style C failure inside a different style, because the
input data (written for proof paragraphs, in achievement-narrative
shape) biased the model toward the most salient, quotable chunk.

*Over-explained version:* "A large organization with readiness
tracking, stakeholder integration, and operational coordination running
through no unified governance structure, and a franchise business
where seasonal demand swings created turnover burden, maintenance
exposure, and management time the original model never accounted for,
don't share an industry..." Triplet-listing operational detail in both
halves (Trap 4, §9) instead of naming one clean identifying fact each.

### Active: Style D (Direct Explanation) — the default

Opens on 2-3 specific, concrete responsibilities quoted or closely
paraphrased from the actual JD text, states plainly that this range is
what appeals (enthusiasm paired tightly to the named specifics, not
generic self-assessment), then bridges the two career contexts as direct
explanation, closing with an explicit pivot declaration. See
`prompts/opening_builder_style_d.md` for exact construction rules.

**Not in the original three types at all** — found through direct
testing of Joe's own rough draft instinct (leading with current,
researched, concrete context before any claim about himself), refined
into a repeatable construction.

**Known limitation, tested directly (2026-06-27):** Style D does not
reliably distinguish a genuinely concrete JD responsibility from a
buzzword phrased like one. Tested against a deliberately generic,
buzzword-only JD ("drive cross-functional alignment," "thrives in
ambiguity," nothing else concrete) — it still returned `feasible: true`
and cited the buzzwords themselves as anchors, including a close variant
of "cross-functional leadership," one of the prompt's own named bad
examples. The citation is technically truthful (the words are in the
JD), so deterministic anchor-verification correctly says nothing was
fabricated — but the underlying content is generic, not specific, and
that's a quality judgment a presence/absence check cannot make. This is
why Style D's `feasible: false` self-report is not treated as a reliable
trigger for automatic fallback to Style B — it essentially never fires
for lack of material. The real signal is Joe noticing a thin-reading
output, which is a human judgment call, not something to automate around
with more deterministic logic.

**Annotated example (a target company, 2026-06-27):**

> "Managing the goal-setting process, monitoring deviations from OKRs in
> real time, and building content that keeps an entire company aligned
> is the specific combination that drew me to this role, because it's the
> kind of work where operational rigor and strategic clarity have to
> function together rather than separately. Across two unrelated careers,
> logistics and franchise ownership, what kept showing up was the same underlying
> requirement: enter a fragmented environment and build systems
> structured enough to hold without my continued presence. That pattern
> is what I find most worth doing, and operations roles are where it
> belongs."

Three sentences. First cites real, specific JD content (goal-setting,
OKRs, all-hands content) and pairs the appeal directly to those
specifics. Second states the bridge once. Third explicitly declares the
pivot — the function the bridge sentence alone doesn't fully accomplish.

**What this replaced — caught live:** an earlier version ended the bridge
sentence with two additional sentences detailing each context's specific
achievement ("The governance framework I built in Logistics was adopted
organization-wide. The operating stack running my franchise
business was built from scratch with no institutional support
behind it.") — previewing proof-paragraph-specific evidence the letter
then proves a second time later. The fix: the bridge sentence may be
followed by an explicit pivot-declaration sentence (a new addition, not
a restatement), but never by achievement-preview sentences.

### Hard rules carried forward, applying to both active styles

- **No template-shaped construction.** If a hook can be described as
  "[blank]. [fixed connective phrase] [blank]," it's a template, not a
  hook — vary sentence architecture even when content is correct.
- **No audience-observation opener**, including the softer version:
  opening on a general reflection about *having had* an experience ("The
  nice thing about having had two careers is...") rather than dropping
  into the experience itself.
- **Concrete-first opening sentence.** The first sentence must contain a
  concrete, externally-verifiable specific before any abstract
  self-characterization. Live comparison test (2026-06-27): of ten
  generated openers, the two judged best both led with a concrete anchor;
  the rest led with abstract self-summary and were judged flat.
- **No intentionality meta-commentary.** Banned: "on purpose," "not an
  accident," "a choice, not an assignment." The act of naming a specific,
  repeated behavior already implies intentionality — labeling it on top
  reads as protesting too much.
- **Assert the pivot once, don't re-prove it.** A restated claim in
  different words is redundancy, not reinforcement.
- **Franchise Ops framed by context, never by characterizing the business
  as flawed.** Solo-run, no institutional backing — these are
  circumstances, not judgments on Joe's management of something he ran
  alone. That framing is safe inside a proof paragraph (immediately
  resolved with a specific fix); in an opening with no proof yet, it
  just reads as a knock on his own competence.

---

## §6. Letter Length

**Target content length:** 325-400 words
**Preferred range:** 350-375 words
**Provisional hard ceiling:** 425 words

These targets are calibrated against the Meridian fixture (2026-06-16): validated opening + one proof paragraph + gap bridge + close measured at ~279 words; a complete two-proof letter at the same density projects to ~350-365 words.

**Render-calibration dependency:** The provisional ceiling is not final. Once the Presentation Spec exists and is tested against actual DOCX renders, the system derives a render-calibrated word budget based on the approved design (font, size, margins, spacing, header height, bullet footprint). The calibrated ceiling replaces the provisional one. The schematic records the provisional target; the implementation plan tracks the calibration process.

**Gap-bridging visual footprint:** The gap-bridging section's bullet format creates greater vertical height than its word count implies. The Presentation Spec must account for this when defining one-page fit — three bullets at ~48 words occupy roughly the vertical space of 70-75 words of prose.

**One-page fit is a rendering constraint, not a word count constraint.** The rendered cover letter must fit one page using the same font/size/design family as the resume. If the rendered DOCX exceeds one page, trigger a compression pass or manual review.

**Function budgets (guides, not rigid minimums):**

| Function | Soft range |
|---|---|
| Opening | 95-120 words |
| Proof 1 | 70-90 words |
| Proof 2 | 70-90 words |
| Gap bridge | 45-65 words |
| Close | 40-55 words |

**One-story and word count interaction:** If a proof paragraph tells one story with a focused mechanism arc in fewer than 70 words, that is acceptable. The one-story rule takes precedence over the word count floor.

---

## §7. Section Construction Protocol (Stage 3)

The letter performs five functions in sequence. No visible section headings. No bullets outside Function 4.

### Function 1: Opening — provided, not generated here

**Restructured 2026-06-27.** The opening paragraph is no longer generated
inline by Stage 3. It's produced by a dedicated multi-variant builder
(`pipeline/opening_builder.py`, see §5b for the construction logic and
why this changed) before Stage 3 runs, and Joe selects one candidate.
Stage 3 receives that selection as fixed input (`{approved_opening}`) and
must not regenerate, paraphrase, shorten, extend, or revise it in any
way — not in Draft 1, and not during Stage 5 revision. If Joe's review
feedback seems to be about the opening, the correct path is back through
the opening builder for a new selection and a fresh Draft 1, not a
rewrite inside Stage 3 or Stage 5.

The approved opening already accomplishes all four opening functions
(hook, pivot, alignment, value claim) per the construction rules in §5b
— that work is complete before Stage 3 ever runs.

**What Stage 3 still owns:** `cover_letter_draft` must begin with
`{approved_opening}` copied verbatim, followed immediately by proof_1
onward as one continuous piece of prose. Proof_1 must read as a natural
continuation of the approved opening's register and sentence rhythm, not
a fresh restart — match what it already established rather than
reintroducing a fact or phrase it already stated as if for the first
time.

---

### Functions 2 and 3: Proof Paragraphs

Same protocol for both. Execute against the `proof_plan` entry for this slot.

**Three required elements per paragraph — all three required, any one missing is a failure:**

1. **Verified fact** — a metric or named system from `master_inventory.yaml`. A metric is not a narrative anchor.
2. **Narrative anchor** — a lived detail: decision point, constraint, artifact, friction, tradeoff, or specific operating moment. Makes the paragraph feel written by someone who was actually there.
3. **Mechanism arc** — broken → noticed → built/changed → resulted. Stating only the end state is a resume rehash.

**Construction sequence:**
1. Retrieve `mechanism_arc` from `proof_plan`
2. Broken state — ≤2 sentences. Gap, constraint, or failure mode. Not Joe's solution.
3. Decision moment — one sentence
4. Mechanism — 1-2 sentences
5. Outcome — traceable to the mechanism
6. Thesis echo check — does the paragraph demonstrate the assigned component? Traceable, not necessarily explicit. Add one light connective sentence only if the connection is genuinely not obvious from the outcome sentence alone.

**Cut test for the connective sentence:** Before adding a thesis-echo sentence, check whether removing it would lose any information the reader doesn't already have from the outcome sentence. If the outcome sentence already makes the point (e.g., "adopted without me in the room" already proves durability), a follow-up sentence that restates that point in different words is redundant, not clarifying. Cut it. The connective sentence exists for cases where the link is genuinely implicit — not as a default closing move for every proof paragraph.

7. Swap test — could this have been written by another similar candidate? If yes, add a lived detail or generate a `specificity_prompt`.

**One-story rule:** If the paragraph references more than one `source_block_id`, stop. Remove the second story.

**One-movement sentence rule:** One movement of thought per sentence. Clause-tacking is banned as enforcement of this rule. The punctuation ban (em dash, semicolon, rhetorical contrast pivot) is surface enforcement.

**FO attribution rule:** Efficiency or capacity gains in the Franchise Ops proof must be attributed to business analysis and strategic decision-making, not automation alone.

**Transition rule (Function 3 only):** Use `proof_plan.transition_connector` when the Logistics ↔ FO move would feel abrupt. If the thesis echo makes the connection clear, no connector needed.

---

### Function 4: Gap-Bridging

Three simultaneous functions: addresses obvious gaps, signals active development, demonstrates high-slope learner behavior.

1. Lead sentence — baseline wording: "I've also been actively building toward the technical requirements of this role in [N] areas:" — adapt the area count to match the bullets. The word "also" is required; it signals continuation, not a gear shift. Do not replace with "Additionally" or "In addition."
2. 2-3 bullets — developing_skills only; no proof material. Each bullet needs a verified fact behind it.
3. **Bullet format — name-dense, not narrative:** `[Category]: [name], [name], [name]`. Comma-separated tool/framework/method names. No explanatory sentence connecting the bullet to a proof paragraph — if a safe_claim overlaps with proof content, swap in a different non-overlapping name from the same skill's safe_claim list rather than writing a sentence explaining the relationship.
4. **Level qualifiers ("fundamentals," etc.) are not used in gap-bridging bullets.** This section's context already signals developing-tier — restating the level inside the bullet is redundant. Level qualifiers are required only when the same tool/skill is claimed in a proof paragraph or the resume, where the qualifier is what keeps the claim inside `safe_claim` boundaries.
5. Deduplication check — confirm each bullet does not duplicate proof_1 or proof_2. Log removals in `deduplication_notes`.

---

### Function 5: Close

Two moves. Both required. 1-2 sentences total.

**Move 1 — Company signal lead:** Connect to what the company is specifically working on, drawn from `company_inputs.company_signal_text`. This is not generic enthusiasm and not a JD paraphrase. Two beats in one or two sentences:
- Beat A: "I know what you're working on" — reference the specific signal by name or substance
- Beat B: "Here's why my unconventional background is useful for that specifically" — the connection back to Joe's arc

**Specificity test:** Can this close lead be used for a different company without changing a word? If yes, it fails. Rewrite from `company_signal_text`.

**When `company_signal_text` is absent:** Do not default to a JD paraphrase. Generate a `specificity_prompt` for the close with `desired_detail_type: "company_signal"` and `prompt_to_user` asking for one specific thing they know about this company. Leave Move 1 as a placeholder marked `[NEEDS COMPANY SIGNAL]`.

**Move 2:** Name the subject of the conversation being invited. Not "I look forward to discussing my background."

A close ending on assertion alone is incomplete. A close only inviting without reconnecting to value is also incomplete.

---

## §8. Voice and Style Rules

**Tone:** High-agency. Operator-focused. Direct. Confident. Low-ego. Human. Restrained. Execution-oriented.

**Opening sentence:** Drop straight into action. Make a claim or name a problem. Banned: "I am writing to express my interest." Any variant of "I think my background aligns."

**Enthusiasm pairing rule:** Enthusiasm or interest statement acceptable only when paired with a specific, named reason in the same or next sentence. Generic filler with no possible specific pairing remains a hard block: "proven track record," "results-driven," "transferable skills," "diverse background," "military discipline," "passion for," "led operations," "managed stakeholders," "supported planning," "improved processes," "collaborated cross-functionally."

**Defensive language ban:** No "despite not having," "non-traditional candidate," "transitioning veteran," "while I do not have direct experience."

**Soft style flags:** "Stakeholder alignment," "cross-functional alignment," "process improvement," "operational efficiency" allowed only with specific evidence — named workflow, cadence, stakeholder group, metric, decision forum, or output.

**Enterprise translations:** Use the translation dictionary in `master_inventory.yaml` section 8. Do not over-translate to the point of stripping specificity.

**Punctuation ban and root rule:** Em dash, semicolon, and rhetorical contrast pivots banned as surface enforcement of the one-movement sentence rule. Colons used as em dash substitutes also fail.

**Voice register:** Preserve Joe's clarity — directness, diagnostic structure, plain sequencing, controlled precision, blunt conclusions. Convert to professional register. Do not copy chat grammar, lowercase-first style, thinking-out-loud hedges, or sentence fragments.

**Structural AI-smell:** LLMs default toward symmetric paragraph-length patterns. Each paragraph's length should be whatever its function requires.

**Algorithmic screening:** Prioritize the human reader. The resume clears automated requirement-matching. The cover letter wins the human read.

**Bullets:** Permitted only in Function 4. Plain prose everywhere else.

---

## §9. The Five AI Writing Traps

Full definitions live here. Prompt files implement compressed versions derived from these definitions and declare which schematic version they implement.

**Trap 1 — Tautology:** Explains the basic value of the profession to the hiring manager who wrote the JD. Detection: does the sentence tell the reader something they already know?

**Trap 2 — Rhetorical Pivot:** Manufactures authority through rhythmic contrast syntax (`[Fact]; [punchline]`, `Not A, but B`, `The hardest part isn't X — it's Y`) that sounds insightful but adds no new information.

**Trap 3 — Concept-Cramming:** Stuffs departments, metrics, and role keywords into one long sentence to prove the JD was read. Detection: more than two role-specific keywords chained together?

**Trap 4 — Triplet List:** Summarizes real work through three stacked parallel clauses instead of a sequential narrative. Signature: "This required [verbing A], [verbing B], and [verbing C]."

**Trap 5 — Clinical Objectivity:** Strips self-promoting language so aggressively that no one is in the sentence. Detection: could this sentence appear in the job description itself?

---

## §10. Bounded Elaboration and Confirmation Workflow

The writer may add connective texture beyond what's literally in `source_facts` only when directly implied by a verified fact already in the brief.

**Allowed:** describing the plausible state implied by a verified fact.
**Not allowed:** inventing a new fact, metric, date, named party, specific dialogue, or event not implied by something already verified.

Every narrative anchor beyond a literal restatement of a verified fact must be logged as an `elaboration_flag`. Draft 1 may contain bounded elaboration if flagged. Final output may not contain unresolved high-risk elaboration.

**Candidate inventory updates:** If Joe provides a reusable lived detail during review, flag it as a candidate inventory update. Do not write to `master_inventory.yaml` automatically. Joe must explicitly approve before it becomes source material.

---

## §11. Draft Output Schema (strict JSON)

```json
{
  "cover_letter_draft": "full prose string",
  "draft_metadata": {
    "revision_round": 1,
    "current_version_under_review": "draft_v1",
    "schematic_version": "4.3",
    "prompt_file_used": "prompts/cover_letter_writer.md",
    "model": "claude-sonnet-4-6",
    "plan_artifact_path": "path/to/cover_letter_plan.json",
    "word_count": 0
  },
  "proof_plan": {},
  "specificity_prompts": [
    {
      "item_id": "sp_001",
      "sentence": "the sentence that triggered this prompt",
      "target_section": "opening | proof_1 | proof_2 | gap_bridge | close",
      "source_block_id": "the source_facts block this sentence draws from",
      "why_generic": "what makes it swappable to another candidate",
      "desired_detail_type": "named artifact | friction point | decision moment | tool | operating constraint | tradeoff | before-state | stakeholder group | output",
      "prompt_to_user": "specific question asking for that detail type"
    }
  ],
  "elaboration_flags": [
    {
      "item_id": "ef_001",
      "phrase": "the elaborated phrase in the draft",
      "added_claim": "what was added beyond verified facts",
      "based_on_verified_fact": "the inventory fact this elaboration derives from",
      "source_block_id": "source_facts block referenced",
      "risk_level": "low | medium | high",
      "confirmation_needed": true,
      "question_for_user": "direct yes/no question to confirm, correct, or remove"
    }
  ],
  "deduplication_notes": "what was removed from gap-bridging and why",
  "programmatic_validation": {
    "json_parses": true,
    "required_fields_present": true,
    "proof_block_ids_distinct": true,
    "no_em_dash_detected": true,
    "no_semicolon_detected": true,
    "source_facts_count_sufficient": true,
    "thesis_mechanism_clause_present": true,
    "word_count_within_ceiling": true,
    "notes": ""
  },
  "model_self_audit": {
    "hook_derives_from_verified_pattern": true,
    "hook_not_jd_language_retrofitted": true,
    "bridge_thesis_separated": true,
    "pivot_declaration_explicit": true,
    "thesis_single_movement": true,
    "thesis_embeds_mechanism_clause": true,
    "thesis_not_swappable_to_another_company": true,
    "proof_1_single_source_block": true,
    "proof_1_has_verified_fact": true,
    "proof_1_has_narrative_anchor": true,
    "proof_1_has_mechanism_arc": true,
    "proof_1_demonstrates_assigned_component": true,
    "thesis_echo_traceable_proof_1": true,
    "proof_2_single_source_block": true,
    "proof_2_has_verified_fact": true,
    "proof_2_has_narrative_anchor": true,
    "proof_2_has_mechanism_arc": true,
    "proof_2_demonstrates_assigned_component": true,
    "thesis_echo_traceable_proof_2": true,
    "no_rhetorical_contrast_pivot": true,
    "no_tautology": true,
    "no_concept_cramming": true,
    "no_triplet_list": true,
    "no_clinical_objectivity": true,
    "no_clause_tacking": true,
    "no_symmetric_paragraph_lengths": true,
    "no_defensive_language": true,
    "gap_bridge_deduped": true,
    "gap_bridge_developing_skills_only": true,
    "close_move_1_company_specific": true,
    "close_move_2_names_conversation_subject": true,
    "re_gains_not_attributed_to_automation_alone": true,
    "no_forbidden_claims": true,
    "unconfirmed_elaboration_flags_count": 0,
    "high_risk_unresolved_flags_count": 0,
    "notes": ""
  },
  "human_review_status": {
    "elaboration_confirmed": false,
    "specificity_accepted": false,
    "human_quality_judgment": {
      "status": "pending | would_send | needs_another_pass | fundamental_problem",
      "judged_version": null,
      "notes": ""
    },
    "final_approved": false,
    "final_approval_blocked_by_unresolved_flags": true,
    "final_candidate_version": null,
    "final_approved_version": null
  },
  "revision_questions": []
}
```

**`cover_letter_final_candidate` requires `human_quality_judgment.status == "would_send"`.**

**Validation note:** Programmatic validation fields are code-verified. Model self-audit fields are model-reported — the pipeline must not treat a model returning `true` as proof the condition is objectively satisfied. Human review status fields require Joe's action.

---

## §12. Human Review and Revision Loop (Stages 4–5)

Draft 1 is a review draft. Unresolved high-risk `elaboration_flags` block final approval. `human_quality_judgment.status == "would_send"` is required before `cover_letter_final_candidate`.

### Review Response Schema

```json
{
  "review_responses": [
    {
      "item_id": "sp_001 | ef_001 | rq_001",
      "item_type": "specificity_prompt | elaboration_flag | revision_question | general_note",
      "target_section": "opening | proof_1 | proof_2 | gap_bridge | close",
      "target_sentence": "the sentence being responded to",
      "user_action": "confirm | correct | remove | provide_detail | suppress | accept_as_is",
      "user_response": "Joe's input",
      "resolution_status": "resolved | deferred | blocked"
    }
  ],
  "general_notes": "any freeform revision direction from Joe"
}
```

### Resolution Rules

| Flag type | Joe's action | Reviser behavior |
|---|---|---|
| specificity_prompt | provide_detail | Incorporate the lived detail |
| specificity_prompt | accept_as_is | Leave sentence unchanged |
| specificity_prompt | suppress | Do not prompt for this detail again in this application |
| elaboration_flag | confirm | Keep phrase as written |
| elaboration_flag | correct | Use Joe's corrected version |
| elaboration_flag | remove | Delete or neutralize |
| High-risk elaboration_flag | unresolved | Block final approval |

### Revision Node (Stage 5) — `revise_cover_letter_draft`

**Receives:** approved `proof_plan`, original draft, `source_facts`, JD/company context, claim boundaries, `review_responses`, `general_notes`

**Receives full construction-protocol parity with Draft 1 (added 2026-06-26):**
the reviser prompt must embed the same §0/§6-§10 sections and validated
quality example as the writer prompt, verbatim — not a compressed
restatement. Each model call only has access to what's actually in its own
prompt; an instruction like "follow the writer's rules" does not give the
revision model access to what those rules are. Confirmed in practice: a
revision pass produced a hook that violated the Hook Type 2 rule because
the reviser prompt's old compressed summary had drifted out of sync with
the schematic and did not carry that rule. The fix is structural — the
reviser prompt is not a separate rule set, it is the same schematic plus
the revision-specific behavior below.

**Default behavior:** preserve the approved `proof_plan`. Incorporate Joe's details. Remove or correct risky elaborations. Tighten prose. Do not introduce new unverified claims. If the reviser notices a schematic violation Joe did not flag, fix it and log it in `change_log` — Joe reviewing one issue does not restrict the reviser to only that issue.

**Hard boundary on that latitude:** the reviser MAY fix prose, structure, schematic violations (including an unverified company diagnosis in the hook), and resolve elaboration_flags, even unflagged. It MAY NOT change the proof_plan, swap a proof's assigned source_block_id, alter the thesis_mechanism_clause, change proof order, or introduce a new claim — regardless of whether doing so would improve the letter. Any fix that requires one of those is not a revision; it returns `replan_suggestion`.

**Replan escape hatch:** If Joe's review input materially changes the mechanism arc — lived detail belongs to a different source block, or the paragraph was proving the wrong component — return a `replan_suggestion` rather than forcing the detail into the existing plan. Minor wording improvements stay in revision. Structural story changes return to Stage 1.

### Replan Cycle Control

When Stage 1 reruns due to a `replan_suggestion`, it receives the original inputs plus:

```json
{
  "replan_packet": {
    "original_proof_plan": {},
    "draft_version_being_revised": "draft_v1",
    "user_review_responses": [],
    "replan_suggestion": {
      "affected_section": "proof_1 | proof_2",
      "specific_detail_that_changed_mechanism": "Joe's input that exposed the issue",
      "reason_current_plan_no_longer_fits": "explanation",
      "recommended_action": "reassign source_block | change proof_assignment | both"
    },
    "replan_attempt_count": 1
  }
}
```

If the replanned plan still fails validation or produces the same conflict, return `cover_letter_replan_failed`. Surface all artifacts to Joe. Do not loop between planner and reviser.

### Revision Node Returns

```json
{
  "cover_letter_draft": "revised prose",
  "draft_metadata": { "revision_round": 2, "current_version_under_review": "draft_v2" },
  "change_log": "what changed from previous draft and why",
  "candidate_inventory_updates": [],
  "unresolved_items": [],
  "new_flags": [],
  "replan_suggestion": { "required": false },
  "model_self_audit": {},
  "human_review_status": {}
}
```

---

## §13. Cover Letter Status Lifecycle

```
cover_letter_brief_ready
cover_letter_plan_generated
cover_letter_plan_validated
cover_letter_chapter_coverage_warning    ← chapter coverage gap flagged
cover_letter_plan_needs_review           ← calibration mode pause point
cover_letter_plan_failed
cover_letter_draft_v1_generated
cover_letter_needs_specificity_input
cover_letter_needs_elaboration_review
cover_letter_revision_ready
cover_letter_draft_v2_generated
cover_letter_replan_failed               ← replan attempt limit reached
cover_letter_max_revisions_reached       ← revision round limit reached
cover_letter_final_candidate             ← requires human_quality_judgment == "would_send"
cover_letter_final_approved
```

### Revision Round Tracking

```
revision_round                 — integer, increments each reviser node run
max_revision_rounds            — configurable (default: 3 for MVP)
current_version_under_review   — "draft_v1" | "draft_v2" | etc.
final_candidate_version        — version Joe designates as final candidate
final_approved_version         — version Joe marks as final
```

When `max_revision_rounds` reached without final approval: surface `cover_letter_max_revisions_reached` with all artifacts and unresolved item summary. Do not auto-close or auto-approve.

---

## §14. Artifact Versioning

```
cover_letter_plan.json               — always saved regardless of mode
cover_letter_plan_validation.json
cover_letter_draft_v1.json
cover_letter_draft_v1.md
cover_letter_review_feedback_v1.json
cover_letter_draft_v2.json
cover_letter_draft_v2.md
cover_letter_final.md
cover_letter_final.docx
```

Log per artifact: model, prompt file, schematic version, status, error type, artifact paths.

---

## §15. Dashboard Integration

The schematic defines the data contract. Dashboard UI layout belongs in a separate dashboard spec.

**Required data exposed at each lifecycle stage:**
- Which artifacts exist and their versions
- Current status and what is blocking forward movement
- Which items require Joe's response
- Which model action is currently enabled
- Which version is under review
- Whether the current draft is review-only or final-approved
- `human_quality_judgment` status prominently — this is the primary quality gate
- Distinction between programmatic validation (code-verified), model self-audit (model-reported), and human review status (requires Joe's action)

**Calibration vs. auto-advance:** In calibration mode, `proof_plan` and `thesis_candidates_evaluated` are exposed with approve/reject controls before Stage 3. In auto-advance mode, both are viewable post-facto. `thesis_candidates_evaluated` is always surfaced for diagnostic visibility.

---

## §16. Cover Letter Presentation / Design Spec (Placeholder)

**Writer node controls:** content structure and prose-level format constraints — no visible section headings in the letter body, bullets only in Function 4, no bold text in prose.

**Render node controls:** document presentation — header format, contact block, date/company address block, paragraph spacing, font, margins, signature, bullet styling, DOCX rendering, PDF export, file naming.

Prose-level format constraints travel with the content. Document presentation rules apply downstream at rendering.

The render-calibrated word budget (replacing the provisional 425-word ceiling) is derived here once the design is fixed and tested against actual DOCX outputs.

---

## §17. Pipeline Implementation and Migration Plan

### Document Boundary

This schematic defines **methodology and data contracts**: what the system should do, what data flows between stages, what constitutes valid output, and what failure conditions exist.

The **implementation plan** (separate document, produced next) defines **pipeline mechanics**: which files to change, which schemas to add in code, how nodes are wired, how prompts are loaded, how artifacts are stored, migration steps, and regression test setup. The coding chat works from the implementation plan — not directly from the schematic.

**Prompt files** are executable derivatives of the schematic: sequenced operational instructions sufficient for a fresh model call to execute cold. Prompt files implement; they do not originate rules.

### Source-of-Truth Hierarchy

| Authority | Governs |
|---|---|
| `master_inventory.yaml` | Facts, verified claims, safe phrasing, claim boundaries |
| `cover_letter_construction_schematic.md` | Methodology and data contracts — this document |
| `cover_letter_brief` / `ApplicationPacket` | Job-specific input payload |
| `proof_plan.json` | Application-specific construction plan |
| `cover_letter_draft_vN.json/md/docx` | Generated artifacts |

### Required Pre-Implementation Artifact

Before any prompt file is modified or node added, produce a migration conflict audit listing every file with legacy references, every conflict found, and the decision for each: removed / migrated / archived / left as reference.

### Deprecation

On completion of migration conflict audit: `docs/cover_letter_master_guide.md` becomes archive/reference only. Remove from active prompt loading. Grep for: `3-3-3-2`, `cover letter master`, old file paths, global bullet bans, `proof_slots`/`selected_stories` as construction instructions, strict sentence-count rules.

### Prompt Files

```
prompts/cover_letter_planner.md    — Stage 1: proof_plan + thesis_candidates_evaluated
prompts/cover_letter_writer.md     — Stage 3: consumes proof_plan, produces Draft 1
prompts/cover_letter_reviser.md    — Stage 5: consumes review_responses, produces Draft 2
```

Each must declare the schematic version it implements. Each receives the `thesis_angle_reference` as a payload field when needed — not hardcoded into the prompt file.

### Node Sequence

```
generate_cover_letter_brief    ← existing; extended to build source_facts candidate pool
plan_cover_letter              ← new: Stage 1
validate_cover_letter_plan     ← new: Stage 2
write_cover_letter_draft       ← new: Stage 3
collect_review_feedback        ← dashboard / human: Stage 4
revise_cover_letter_draft      ← new: Stage 5
approve_cover_letter_final     ← dashboard / human: Stage 6
```

Stage failures are non-destructive.

### MVP Scope

The MVP must include the full review-and-revise loop. Draft 1 is intentionally a review draft — if there is no revision node, the review artifacts have nowhere to go.

MVP includes Stages 1-5, artifact saving for draft_v1 and draft_v2, and exposure of specificity_prompts and elaboration_flags through at minimum a structured review artifact, even if the dashboard UX is rough.

### Governance

- One active cover letter methodology document: this schematic
- Future changes increment the version and include a changelog note
- Prompt files declare the schematic version they implement
- Output schema changes → check dashboard rendering and artifact validation
- Construction rule changes → rerun regression fixtures

---

## §18. Failure Conditions

| Condition | Return |
|---|---|
| `source_facts` < 2 distinct mechanism arcs | `missing_input: "Insufficient source material"` |
| Fewer than 2 blocks from one chapter | `chapter_coverage_warning: true` — continue, flag, recommend calibration |
| Both proof slots select same `source_block_id` | `conflict: "Proof paragraphs cannot share a source story"` |
| All thesis candidates rejected in Pass A | `missing_input: "No viable thesis candidate — insufficient source block coverage"` |
| `thesis_candidate` absent and not derivable | `missing_input: "No thesis candidate"` |
| JD pain absent, thesis derived from source_facts only | `jd_pain_absent: true` — continue with revision question |
| `company_inputs` missing, Close Move 1 cannot be written | `missing_input: "Company context required for close"` |
| `forbidden_claims` violation required | `claim_violation: "Reassign proof or flag"` |
| JSON output fails to parse | Reject. Retry once. Return structured failure. |
| `proof_block_ids_distinct` fails programmatic check | Reject draft. Return to Stage 1. |
| High-risk `elaboration_flag` unresolved at final approval | Block final approval. |
| `human_quality_judgment.status != "would_send"` at final candidate | Block `cover_letter_final_candidate`. |
| Replan produces same conflict (attempt 2) | `cover_letter_replan_failed` — surface all artifacts, require Joe action. |
| `max_revision_rounds` reached | `cover_letter_max_revisions_reached` — surface all artifacts. Do not auto-approve. |

---

## Appendix A: Thesis Angle Reference (Provisional — Planner Use Only)

**Authority:** This reference is owned by the schematic. It is passed to the planner as the `thesis_angle_reference` payload field. It must not be hardcoded into prompt files — embedding creates synchronization risk when the reference is updated. Prompt files receive it as input; they do not own a copy.

**Usage rules:**
- Planner may use for thesis derivation (Pass A) and angle comparison
- Writer and reviser must not treat it as a construction rule
- Must never override `thesis_mechanism_clause`, `proof_plan`, or source-fact selection
- Provisional — has not been validated across a full range of JD types

| Thesis angle | Core emphasis | Best-fit proof types |
|---|---|---|
| `ambiguity_to_systems` | Enters unstructured environments and builds operating structure | Logistics governance framework, overseas-hub execution model, FO infrastructure without institutional support |
| `ownership_to_repeatable_operations` | Converts high-ownership problems into durable repeatable motion | FO ownership/operating stack, Logistics corporate-HQ adoption, Regional Coordination throughput |
| `scattered_inputs_to_decisions` | Consolidates fragmented data into decision-ready visibility | Logistics readiness reporting architecture, demand-signal framework, FO dashboard/scenario analysis |
| `field_reality_to_operating_improvement` | Operates from ground truth to improve how work runs | FO lead funnel/workflow design, Regional Coordination execution model redesign, franchise operating strategy shift |
| `hybrid_default` | Blends multiple emphasis areas | Prioritize 2-3 stories matching JD's stated challenges |
