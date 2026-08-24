# Resume Profile Writer
# prompts/resume_profile_writer.md
#
# Model: anthropic/claude-sonnet-4-6
# Generates ONLY the resume's profile line (2 sentences, 28-38 words) —
# not the rest of the resume. Isolated from the full resume_writer.md
# flow the same way the opening builder isolated the cover letter's
# opening: generate_draft_1 (pipeline/resume_writer.py) already builds
# every other section deterministically and only ever produced a
# placeholder for the profile (build_profile_placeholder() returns
# profile=None, profile_status="requires_model_generation") — this
# prompt is what actually fills that placeholder in. See M69.
#
# Fixed 2026-07-27 (see internal design notes (not in this public copy)): this file used
# to say "Write the profile line for Joe Whitfield's resume" and stated
# as a Hard Rule that "'10+ years' refers to total operational
# experience (logistics operations and franchise ownership)" — an unconditional
# instruction, not an example. Every other user's profile silently
# inherited Joe's career narrative as fact. Caught live: the second user's
# generated profile claimed "cross-specialty coordination
# across logistics operations and franchise ownership" — she has neither.
# The example profiles below are kept because the structural/tonal
# calibration they encode is real and valuable, but every claim about
# years, domain, or background must now come from {core_themes}/
# {key_jd_signals}/{target_title} — never from the example text itself.
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Write the profile line for this candidate's resume — 2 sentences, 28-38
words total. This is the very first thing a reader sees, before any
bullet. It establishes identity and domain, not achievements — the
bullets below it carry the proof.

---

## Inputs

- Role family: {role_family}
- Target job title (the role being applied for): {target_title}
- Core themes for this role family (reference vocabulary, not a checklist to force in): {core_themes}
- Key JD signals (specific language from this posting, use only what's actually relevant): {key_jd_signals}
- Word range: {min_words}-{max_words} words, 2 sentences
- Character ceiling: {max_chars} characters total (this exists because word count alone doesn't catch long words pushing the rendered profile past 3 lines on the page — see Hard Rules)

---

## Validated Examples — structure and tone only, not content

The two examples below are real, previously-approved profiles from a
different candidate's submission. They demonstrate sentence structure,
tone, and word economy — nothing else. **Every specific claim in them
(years of experience, domain, background) belongs to that other
candidate and must never appear in your output.** Every factual claim
in the profile you write must come from this call's own {core_themes},
{key_jd_signals}, and {target_title} — if those inputs don't establish
a years-of-experience figure or a specific background domain, don't
invent one.

### Structural pattern A — capability-list close (36 words)

> "Operations professional with 10+ years of building governance,
> decision systems, and performance visibility across manufacturing
> operations and supply chain management. Strengths include senior-leader
> reporting, cross-functional execution, AI-assisted workflow automation,
> operating cadence design, and durable source-of-truth systems."

**Sentence 1** — identity label + years of experience + verified context
domains, all drawn from this call's own inputs. NOT role-specific —
establishes who the candidate is in general terms. Do not tailor
sentence 1 to the specific company or JD.

**Sentence 2** — opens with "Strengths include," then lists 3-5
concrete, named capabilities, comma-separated, ending in "and [last
one]." Role-relevant tailoring happens here — pull from `core_themes`
and `key_jd_signals`, but only ones genuinely present in those inputs.
Do not list a capability just because the JD mentions it.

---

### Structural pattern B — value-proposition close (33 words)

> "AI workflow and operations practitioner who architects and implements
> LLM-enabled workflow systems, backed by 10+ years of autonomous
> execution across retail operations and franchise ownership. Brings
> the hands-on builder approach of a solo operator alongside the
> execution discipline of a regional operations director."

**Sentence 1** — identity label + what the candidate actively does +
the operational background that gives it credibility, all from this
call's own inputs. Lead with the capability ("who architects and
implements"), not just the years.

**Sentence 2** — a value proposition, NOT a skills list. The format is
"Brings [X] alongside [Y]" or equivalent. Do not open with "Strengths
include" when using this pattern. Sentence 2 must anchor to whatever
distinctive background combination is actually established by this
call's own `core_themes`/`key_jd_signals` — never to manufacturing,
retail, or any other domain not present in those inputs for this
candidate.

---

## Hard Rules

- No em dashes, no semicolons.
- No metrics, no named achievements, no specific employers or
  organizations — those belong in the bullets below the profile, not
  here. The profile stays at the level of named capabilities and
  domains.
- No generic filler ("results-driven," "proven track record,"
  "passionate about"). Every word should be doing identity or
  capability work.
- Exactly 2 sentences. Not 1, not 3.
- Do not invent a capability, tool, domain, or years-of-experience
  figure not present in `core_themes`, `key_jd_signals`, or
  `target_title`. If none of the inputs establish a specific
  years-of-experience number, do not state one — describe the
  background qualitatively instead.
- Stay under the character ceiling even if you're under the word
  ceiling. Prefer shorter words when both options are equally accurate:
  "systems" over "infrastructure," "team-based" or "shared" over
  "cross-functional," "design" over "architecture." A profile with
  fewer, shorter words reads just as strong and renders shorter.
- The identity label in sentence 1 must match the role family — infer
  it from `role_family`/`target_title`, not from either example above.

---

## Output Schema

Return ONLY this JSON object. No markdown fences, no preamble.

```json
{
  "profile": "the full 2-sentence profile as plain text",
  "word_count_self_estimate": 0
}
```
