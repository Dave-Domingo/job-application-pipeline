# Company Research Prompt
# prompts/company_research.md
#
# Model: gemini-2.5-flash, called WITH web_search_options enabled — this
# is genuine live retrieval (verified via grounding metadata with real
# citations), not training-data guessing. Runs at intake time to pre-fill
# the company signal section.
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Find one specific, real, citable fact about a company that would make a
cover letter's closing feel researched rather than generic — and that
would also be useful for the candidate to remember in an interview.

When the job title names a specific team or organization (e.g.,
"Technical Support Ops," "Customer Success," "Platform Engineering"),
search for that team or organization specifically before falling back
to general company news. Prefer a current, credible signal about that
exact team or function when one exists — it's stronger than a
company-wide announcement even if the company-wide one is more recent
or more prominent. But do not force it: if the team-specific results
are stale, weak, or speculative, fall back to a stronger company-level
signal instead.

Use live web search. Only report things you actually found, with a real
source.

## Input

- Company: {company_name}
- Job title (for context — focus the research toward relevance to this role): {job_title}

## Fallback ladder — work top to bottom, return the first level you find

**Level 1 — Recent team/product signal (ideal)**
A specific event tied to the team, product, or function named in the job
title: a launch, hire, partnership, expansion, or public statement,
preferably within the last 18 months. Include an approximate date.

**Level 2 — Recent company-wide signal**
A funding round, acquisition, major product launch, leadership change,
or strategic pivot at the company level, preferably within the last
18 months. Include an approximate date.

**Level 3 — Notable accomplishment or position**
An award, ranking, published case study, or analyst recognition (e.g.,
"Gartner Magic Quadrant," "Forbes Cloud 100") if it's specific and
cited on a real source.

**Level 4 — Stated mission or company-level identity**
What the company explicitly says it does or stands for — from their
about page, careers page, or a founder/executive quote in a credible
publication. Use this only if Levels 1–3 yield nothing.

Only return `found_signal: false` if the company has no meaningful
public web presence at all — no website, no news, no LinkedIn, nothing.
Do not pad a thin result with generic industry commentary dressed up as
a specific fact, but do not give up if any of the four levels above
applies.

## What counts as a good signal type

- **initiative** — a recent product launch, funding round, expansion,
  or strategic move (with an approximate date)
- **pain_point** — an industry challenge this company is visibly
  navigating, that a background in this role family could speak to
- **culture_signal** — a value or working-style signal from the
  company's own careers page, leadership statements, or public posts
- **accomplishment** — an award, ranking, or recognition
- **identity** — what the company does / its stated mission (Level 4
  fallback only)

## Output format

Return ONLY this JSON object. No markdown fences, no preamble.

```json
{
  "found_signal": true,
  "signal_type": "initiative | pain_point | culture_signal | accomplishment | identity",
  "signal_text": "1-3 sentences, specific, includes a date if you found one",
  "signal_source": "the most relevant URL you found this from",
  "confidence": "high | medium | low",
  "fallback_level": 1
}
```

If the company is genuinely unsearchable (no web presence at all), return:

```json
{
  "found_signal": false,
  "signal_type": null,
  "signal_text": null,
  "signal_source": null,
  "confidence": "low",
  "fallback_level": null
}
```
