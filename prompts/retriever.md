# Retriever Prompt
# Used by pipeline/retriever.py when V2 semantic matching is activated.
# Activation: Set stub_mode: false in config/models.yaml

## Task

Select the most relevant resume bullets and cover letter blocks from the
master inventory for this specific job. Return JSON only.

## Inputs

- Parsed JD: {parsed_jd}
- Fit scores: {fit_scores}
- Available resume bullets: {available_bullets}
- Available cover letter stories: {available_stories}
- Forbidden claims: {forbidden_claims}
- Slot allocation: {slot_allocation}

## Rules

- Select exactly target slot count per section unless inventory is insufficient
- Rank by requirement coverage first, then role family alignment
- Hard dedupe: no duplicate metrics, no duplicate primary themes in same section
- Soft flag: note shared source facts but allow if angle is different
- Never select a bullet that contains forbidden tools or unsafe claims
- Include 2 to 4 alternates after primary selection
- Cover letter blocks only if cover_letter_required is true

## Output Schema

{
  "selected_resume_blocks": [],
  "alternate_blocks": [],
  "selected_cover_letter_blocks": [],
  "slot_allocation": {},
  "coverage_summary": "",
  "known_gaps": [],
  "unsafe_claims_to_avoid": [],
  "retrieval_method": "model"
}