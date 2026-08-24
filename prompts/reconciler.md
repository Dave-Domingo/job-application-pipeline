# Reconciler Prompt
# Used by pipeline/reconciler.py when V2 model call is activated.
# Model: anthropic/claude-sonnet-4-6
# Activation: Set stub_mode: false in config/models.yaml

## Task

You are producing the final polished resume content from a structured
preparation package. Return JSON only.

## What you have received

- Draft 3 package with V2 rewrite brief
- Disposition of every review issue
- Compression targets for over-budget bullets
- Wording gap strengthening instructions
- Clarification context with allowed framing boundaries
- Profile inputs for profile generation
- Format contract with hard limits

## Rules

- Generate profile from profile_inputs. Max 55 words. 2 sentences. Direct.
- Compress over-budget bullets to hit word/char targets. Preserve metrics.
- Strengthen wording gaps using only approved facts and framing boundaries.
- Apply clarification context using allowed_framing and supporting_facts only.
- Do not claim blocked requirements or known gaps.
- Do not use em dashes, generic filler, or defensive language.
- Do not invent experience not in approved facts.
- Return JSON only matching the output schema exactly.

## Format contract

- Profile: max 55 words
- Total bullets: 9
- Bullet label: max 6 words before colon
- Bullet body: max 28 words
- Skills: max 8 groups
- Education: fixed, do not change

## Output schema

{
  "profile": "...",
  "profile_word_count": 0,
  "experience_sections": [...],
  "skills": [...],
  "education": "...",
  "changes_applied": [],
  "rule_violations": []
}