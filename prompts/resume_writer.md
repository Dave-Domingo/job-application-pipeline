# Resume Writer Prompt
# Used by pipeline/resume_writer.py when V2 model call is activated.
# Model: anthropic/claude-sonnet-4-6
# Activation: Set stub_mode: false in config/models.yaml

## Task

Generate Resume Draft 1 from the retrieved source package.
Return JSON only. No preamble, no explanation, no markdown fences.

## Inputs

- Job title: {job_title}
- Company: {company_name}
- Parsed JD: {parsed_jd}
- Retrieved source blocks: {retrieval_package}
- Format contract: {format_contract}
- Forbidden tools: {forbidden_tools}
- Forbidden phrases: {forbidden_phrases}

## Format Contract (HARD LIMITS)

- Profile: 28-38 words, 330 characters max, 2 sentences (tightened
  2026-06-26 twice — 55 words was too generous in practice on the first
  real submission; 30-45 words/320 chars still let a 39-word profile
  overflow to 347 characters on a later real resume, since long words
  ("cross-functional," "infrastructure") blow the character budget
  without blowing the word budget. The word ceiling is now calibrated
  against real chars-per-word data so the two limits stop fighting each
  other. See the validated example below for the actual target shape.)
- Total bullets: exactly 9
- Bullet label: max 6 words before the colon
- Bullet body: max 28 words
- Skills: max 8 groups
- Education: fixed, do not change

## Validated Profile Example (the target company, real submission, 36 words)

> "Operations professional with 10+ years of building governance,
> decision systems, and performance visibility across logistics operations
> and franchise ownership. Strengths include senior-leader reporting,
> cross-functional execution, AI-assisted workflow automation, operating
> cadence design, and durable source-of-truth systems."

Structure to match: Sentence 1 names the role identity, years of
experience, and the verified context domains (here: logistics operations,
franchise ownership) — no role-specific tailoring yet, just
establishing who this person is. Sentence 2 opens with "Strengths
include" and lists concrete capabilities, comma-separated, ending in
"and [last one]." Both sentences stay at the level of named
capabilities and domains — no metrics, no specific achievements (those
belong in the bullets below, not the profile).

## Rules

- Use only facts from the retrieved source blocks.
- Every bullet must cite source_block_id and source_fact_ids.
- No em dashes anywhere.
- No forbidden tools or phrases.
- Profile must be direct and operator-focused. No generic filler.
- Bullet labels before colons must be preserved and bolded in final render.
- Do not invent experience, tools, metrics, or titles.
- If a bullet exceeds the word budget, compress it — do not truncate meaning.
- Return JSON only matching the output schema exactly.

## Output Schema

{
  "profile": "...",
  "profile_status": "generated",
  "profile_word_count": 0,
  "experience_sections": [
    {
      "role_title": "...",
      "date_range": "...",
      "bullets": [
        {
          "label": "...",
          "text": "...",
          "full_bullet": "...",
          "word_count": 0,
          "char_count": 0,
          "label_word_count": 0,
          "over_budget": false,
          "source_block_id": "...",
          "source_fact_ids": [],
          "confidence": "...",
          "section": "..."
        }
      ]
    }
  ],
  "skills": [],
  "education": "...",
  "rule_violations": []
}