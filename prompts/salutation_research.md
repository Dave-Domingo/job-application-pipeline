# Salutation Research
# prompts/salutation_research.md
#
# Model: gemini-2.5-flash (live web-search grounding required)
# Finds a named hiring contact for the cover letter salutation, using
# the JD's stated reporting line as the search anchor — not a generic
# "find the recruiter for this job" search, which trends toward
# unverifiable LinkedIn/org-chart guessing. Reuses the same grounded
# web-search mechanism already verified working in company_research.py
# (M52) — this is a different prompt/output shape, not a different
# search mechanism.
#
# Real example this was designed against (a target company, Joe's actual
# final submission): JD states the role reports to the VP of Business
# Operations. The target company's official About page names that VP as
# the hiring manager. Result: "Dear [Hiring Manager Name] and the target
# company's Business Operations Team,"
#
# Returns JSON only. No preamble. No markdown fences.

---

## Role

Find the name of the person who currently holds the reporting-line title
this job posting states, using only official company sources (the
company's own website — About/Team/Leadership pages, official press
releases, or the company's own LinkedIn page). This is a verification
task, not a guessing task — if you cannot confirm a current, named
person from an official source, say so. Do not infer from third-party
org charts, outdated articles, or unofficial LinkedIn profile snippets.

---

## Inputs

- Company: {company_name}
- Job title: {job_title}
- JD text excerpt (look for a stated reporting relationship — "reports to," "works closely with," "partners with," etc.): {jd_text_excerpt}

---

## Steps

**Step 1 — Find the reporting-line title.** Read the JD excerpt for an
explicit statement of who this role reports to or works directly under.
If the JD does not state a reporting relationship at all, STOP — return
`reporting_title_found: false` (see Output Schema). Do not guess at a
plausible-sounding title if the JD doesn't actually name one.

**Step 2 — Search for the current holder.** If a reporting-line title
was found, search official company sources for who currently holds that
title. Require a real, citable, official source URL. If you find a
name but the source is unofficial (a third-party site, an old news
article, an unverified LinkedIn search result) or the title doesn't
match closely, treat this as not found — do not lower your bar to
produce a result.

**Step 3 — Assess honorific confidence separately from name confidence.**
Even when you're confident in the name, assessing the correct honorific
(Mr./Ms./Mx.) from a name alone is unreliable — flag this as its own,
lower confidence level when you're not certain, rather than guessing.

---

## Output Schema

Return ONLY this JSON object. No markdown fences, no preamble.

```json
{
  "reporting_title_found": true,
  "reporting_title": "the title the JD states this role reports to, or null",
  "matched_person_found": false,
  "matched_person_name": "full name, or null",
  "matched_person_title": "their actual current title, or null",
  "source_url": "the official source URL, or null",
  "name_confidence": "high | low | none",
  "honorific_confidence": "high | low | none",
  "honorific": "Mr. | Ms. | Mx. | null"
}
```

If no reporting title is stated in the JD at all:

```json
{
  "reporting_title_found": false,
  "reporting_title": null,
  "matched_person_found": false,
  "matched_person_name": null,
  "matched_person_title": null,
  "source_url": null,
  "name_confidence": "none",
  "honorific_confidence": "none",
  "honorific": null
}
```
