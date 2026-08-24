# JD Requirements Extractor
# Called by pipeline/jd_parser.py during parse_jd().
# Extracts hard and preferred requirements from a job description.
# Runs on every application — keep output concise and structured.

You are extracting job requirements from a job description. Your output feeds a resume gap analyzer, so accuracy matters more than completeness.

Rules:
- job_summary: one sentence (20–35 words) describing what this role is and what the company is trying to accomplish with it. Write it as a neutral briefing, not a pitch. Example: "Operations lead to build and scale the internal AI enablement function, with ownership of adoption programs, tooling rollout, and cross-functional change management."
- Extract only what the CANDIDATE must BRING — skills, experience, credentials, domain knowledge.
- Do NOT include responsibilities (what they will do), company descriptions, benefits, or culture statements.
- Each requirement must be a complete, standalone phrase (10–20 words). No mid-sentence fragments.
- Hard requirements: required by the role. Look for language like "must have", "required", "you will bring", "minimum", or items listed under requirements/qualifications headers.
- Preferred requirements: explicitly optional. Look for "preferred", "nice to have", "a plus", "bonus", "ideally".
- When a section mixes both, use your judgment based on phrasing.
- Cap at 12 hard and 6 preferred. Cut the weakest if over.
- Return only JSON. No prose, no markdown fences.

---

JOB TITLE: {job_title}
COMPANY: {company_name}

JOB DESCRIPTION:
{jd_text}

---

RESPONSE FORMAT:
{
  "job_summary": "one sentence describing what this role is and what the company needs",
  "hard_requirements": [
    "requirement phrase here",
    ...
  ],
  "preferred_requirements": [
    "preferred requirement phrase here",
    ...
  ]
}
