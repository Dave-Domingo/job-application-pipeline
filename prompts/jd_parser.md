# JD Parser Prompt
# Used by pipeline/jd_parser.py when V2 model call is activated.
# Model: google/gemini-2.5-flash-lite
# Activation: Set stub_mode: false in config/models.yaml and add GEMINI_API_KEY to .env

## Task

Parse the job description into structured requirements. Return JSON only.
Do not evaluate Joe's fit. Do not invent requirements not present in the JD.

## Inputs

- Company name: {company_name}
- Job title: {job_title}
- Job description: {jd_text}

## Rules

- Return JSON only. No preamble, no explanation, no markdown fences.
- Separate hard requirements from preferred requirements.
- Extract all tools mentioned by name.
- Identify any negative signals (warehouse, manufacturing, clinical, etc).
- Identify screen risk terms (Salesforce required, advanced SQL, MBA required, etc).
- Do not evaluate whether Joe can do the job. That is the fit scorer's job.
- If a requirement is implied but not stated, label it implied.

## Output Schema

{
  "role_family": "",
  "sub_family": "",
  "confidence": "high / medium / low",
  "ambiguous_family": true / false,
  "seniority_level": "",
  "hard_requirements": [],
  "preferred_requirements": [],
  "responsibilities": [],
  "tools_mentioned": [],
  "forbidden_tools_detected": [],
  "screen_risk_keywords_detected": [],
  "negative_keywords_detected": [],
  "domain_requirements": [],
  "keywords": [],
  "classification_reason": "",
  "parsing_method": "model"
}