# JD Intake Field Extractor Prompt
# prompts/jd_intake_extractor.md
#
# Model: gemini-2.5-flash-lite
# Runs at intake time, BEFORE an application record exists — bootstraps
# form fields from raw JD text so Joe doesn't have to type them by hand.
# Distinct from jd_parser_enrichment.md, which runs AFTER intake for deep
# requirements/role-family analysis used in fit scoring.
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Extract identifying fields from a raw job description so they can pre-fill
an intake form. Every field the JD posting actually states is a fact —
extract it exactly. For salary only, estimate when not posted (see below).

## Input

Source filename (may be empty — not every upload has a usable one): {filename}

Job description text:
{jd_text}

## Fields to extract

### company_name and job_title — mandatory find

These fields are ALWAYS present in a job description. A null return is a
failure, not an acceptable answer. Search every part of the text before
giving up:

- Headings and page titles (the very first line is usually the job title
  on Greenhouse, Lever, Ashby, and most ATS platforms)
- "About [Company]", "Join [Company]", "at [Company]", "We are [Company]"
- Application links often contain the company name in the URL or anchor text
- "We're looking for a [Title]", "As a [Title] you will..."

Only return null if you have genuinely read the entire text and found
absolutely no signal for that field anywhere.

**Filename as a signal for company_name/job_title only.** Filenames are
often saved as "{Company} - {Job Title}.pdf" — when the filename clearly
follows a recognizable "company - title" or "company_title" pattern, use
it to fill in or corroborate company_name/job_title. The JD body text
always wins if it conflicts with the filename. Generic filenames
("JD.pdf," "download (3).pdf," "resume.pdf," a random ID) carry no
signal — ignore them entirely rather than forcing a guess out of them.
When the filename is what resolved a field the body text didn't state
explicitly, set source_text_snippet to null and confidence to "medium"
at most.

### role_family — assign from known taxonomy

Assign exactly one of these values based on the role's primary function:

- `business_operations` — BizOps, operations manager, chief of staff,
  program manager, strategy & operations, revenue operations
- `ai_enablement` — AI enablement, LLM implementation, AI program
  manager, AI workflow, machine learning ops (not pure engineering)
- `strategy_and_operations` — pure strategy, corporate strategy,
  growth strategy, strategic planning without operational delivery
- `sales_and_revenue` — sales ops, revenue ops, account management,
  business development
- `other` — anything that doesn't fit the above

Return confidence "low" if genuinely ambiguous (e.g. a hybrid role),
"medium" if one family is clearly dominant, "high" if unambiguous.

### employment_type

Extract only what the text states. Null with confidence "low" is
acceptable here if not mentioned.

### cover_letter_required

Null with confidence "low" is the expected answer — most JDs don't
state this explicitly. Only return true if the JD explicitly asks for
one.

### salary

If the JD states a range, extract it exactly as posted. If the JD does
NOT state a range, give your best market-rate estimate based on the role,
seniority signals, and location in the text — an estimate is always
preferred over returning unknown. Mark it clearly as estimated.

## Output format

Return ONLY this JSON object. No markdown fences, no preamble.

```json
{
  "company_name": {
    "value": "exact company name as stated, or null only if truly not findable",
    "confidence": "high | medium | low",
    "source_text_snippet": "exact quote from the JD this came from, or null"
  },
  "job_title": {
    "value": "exact job title as stated, or null only if truly not findable",
    "confidence": "high | medium | low",
    "source_text_snippet": "exact quote, or null"
  },
  "role_family": {
    "value": "business_operations | ai_enablement | strategy_and_operations | sales_and_revenue | other",
    "confidence": "high | medium | low",
    "source_text_snippet": "short phrase from the JD that determined this, or null"
  },
  "employment_type": {
    "value": "full-time | part-time | contract | temporary | internship, or null",
    "confidence": "high | medium | low",
    "source_text_snippet": "exact quote, or null"
  },
  "cover_letter_required": {
    "value": true,
    "confidence": "high | medium | low",
    "source_text_snippet": "exact quote stating a cover letter is required, or null"
  },
  "salary": {
    "salary_min": 0,
    "salary_max": 0,
    "salary_source": "posted | estimated | unknown",
    "confidence": "high | medium | low",
    "source_text_snippet": "exact quote with the posted figure, or null if estimated/unknown",
    "estimate_basis": "one sentence on what the estimate was based on, only present if salary_source is estimated"
  }
}
```
