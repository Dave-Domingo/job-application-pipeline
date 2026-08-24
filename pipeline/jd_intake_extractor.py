# pipeline/jd_intake_extractor.py
# Pre-intake field extraction — bootstraps intake form fields (company
# name, job title, employment type, cover letter requirement, salary)
# from raw JD text via one model call, BEFORE an application record
# exists. Distinct from jd_parser.py, which runs AFTER intake for deep
# requirements/role-family analysis used in fit scoring — different job,
# different inputs (this runs on text alone, no application context yet).
#
# Every field stays editable and nothing here ever auto-submits — this
# bootstraps a starting point for the intake form, the same way the JD
# file upload pre-fills the JD text box.

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pipeline.model_caller import call_model, ModelCallError
from pipeline.jd_parser import analyze_location
from pipeline.config_loader import get_role_family_names

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "jd_intake_extractor.md"


@dataclass
class ExtractedField:
    value: Optional[object]
    confidence: str
    source_text_snippet: Optional[str]


@dataclass
class SalaryField:
    salary_min: Optional[float]
    salary_max: Optional[float]
    salary_source: str  # posted | estimated | unknown
    confidence: str
    source_text_snippet: Optional[str]
    estimate_basis: Optional[str] = None


@dataclass
class JDIntakeExtraction:
    company_name: ExtractedField
    job_title: ExtractedField
    role_family: ExtractedField
    employment_type: ExtractedField
    cover_letter_required: ExtractedField
    salary: SalaryField
    location_analysis: dict
    status: str  # success | error
    error_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "company_name": vars(self.company_name),
            "job_title": vars(self.job_title),
            "role_family": vars(self.role_family),
            "employment_type": vars(self.employment_type),
            "cover_letter_required": vars(self.cover_letter_required),
            "salary": vars(self.salary),
            "location_analysis": self.location_analysis,
            "status": self.status,
            "error_type": self.error_type,
        }


def _empty_field(reason: str = "Extraction failed — field left blank for manual entry.") -> ExtractedField:
    return ExtractedField(value=None, confidence="low", source_text_snippet=None)


# "other" is the universal fallback value, not itself a defined family —
# every real family name comes from this user's own role_families.yaml
# (see get_role_family_names), not a hardcoded set that only ever matched
# Joe's own families (and was already missing several of his — this
# never covered growth_operations/chief_of_staff/program_operations/
# defense_tech/health_tech).
_FALLBACK_ROLE_FAMILY = "other"

# Regex fallbacks for mandatory-find fields. These run when the LLM returns
# null for company or title despite a successful model call — common on
# non-standard JD formats where the field is present but not labeled clearly.
_TITLE_PATTERNS = [
    re.compile(r"(?i)^([A-Z][^\n]{3,80})$", re.MULTILINE),       # first prominent line
]
_COMPANY_PATTERNS = [
    re.compile(r"(?i)about\s+([A-Z][A-Za-z0-9 &,.\-]{1,60})"),
    re.compile(r"(?i)join\s+([A-Z][A-Za-z0-9 &,.\-]{1,60})\b"),
    re.compile(r"(?i)at\s+([A-Z][A-Za-z0-9 &,.\-]{1,60})\s+(?:we|our|you)"),
    re.compile(r"(?i)(?:we are|we're)\s+([A-Z][A-Za-z0-9 &,.\-]{1,60})\b"),
]

def _parse_filename_company(filename: str) -> Optional[str]:
    """Extract company name from 'Company - Title.pdf' filename patterns."""
    name = re.sub(r"\.[^.]+$", "", filename).strip()
    for sep in (" - ", " – ", "_-_", "__"):
        if sep in name:
            return name.split(sep)[0].strip() or None
    return None


def _regex_fallback_title(text: str) -> Optional[str]:
    for line in text.splitlines():
        line = line.strip()
        if 4 <= len(line) <= 80 and not line.startswith(("http", "#", "-", "•")):
            return line
    return None

def _regex_fallback_company(text: str) -> Optional[str]:
    for pat in _COMPANY_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1).strip()
    return None


def _error_result(error_type: str) -> JDIntakeExtraction:
    return JDIntakeExtraction(
        company_name=_empty_field(),
        job_title=_empty_field(),
        role_family=_empty_field(),
        employment_type=_empty_field(),
        cover_letter_required=_empty_field(),
        salary=SalaryField(salary_min=None, salary_max=None, salary_source="unknown",
                            confidence="low", source_text_snippet=None),
        location_analysis={},
        status="error",
        error_type=error_type,
    )


def extract_jd_intake_fields(jd_text: str, application_id: str = "intake",
                              filename: str = None, *,
                              user_id: str | None = None) -> JDIntakeExtraction:
    """
    One model call returns company_name, job_title, employment_type,
    cover_letter_required, and salary (posted-or-estimated, clearly
    flagged either way). Location is computed separately via the
    existing analyze_location() — no model call needed for that piece,
    it's already deterministic-first with its own enrichment path.

    filename, if provided, is passed to the model as an additional
    signal for company_name/job_title only (Joe, 2026-06-27 — PDFs are
    often saved as "{Company} - {Job Title}.pdf"). The JD body text
    always wins if it conflicts; a generic filename carries no signal
    and the model is instructed to ignore it rather than guess from it.

    user_id: whose role_families.yaml to validate the extracted
    role_family value against — required for that validation to mean
    anything (a value valid for one user may not exist for another).

    Returns an error-state result (all fields null, status="error") on
    any model-call or parsing failure — caller shows a clear message and
    falls back to fully manual entry, never silently submits guessed data.
    """
    location_analysis = analyze_location(jd_text)

    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = (
        prompt_template
        .replace("{filename}", filename or "")
        .replace("{jd_text}", jd_text[:6000])
    )

    try:
        response = call_model(
            node_name="jd_intake_extractor",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_PROMPT_PATH),
        )
    except ModelCallError as e:
        result = _error_result(e.error_type)
        result.location_analysis = location_analysis
        return result

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except Exception:
        result = _error_result("invalid_response")
        result.location_analysis = location_analysis
        return result

    def _field(key: str) -> ExtractedField:
        d = parsed.get(key) or {}
        return ExtractedField(
            value=d.get("value"),
            confidence=d.get("confidence", "low"),
            source_text_snippet=d.get("source_text_snippet"),
        )

    salary_d = parsed.get("salary") or {}
    salary = SalaryField(
        salary_min=salary_d.get("salary_min"),
        salary_max=salary_d.get("salary_max"),
        salary_source=salary_d.get("salary_source", "unknown"),
        confidence=salary_d.get("confidence", "low"),
        source_text_snippet=salary_d.get("source_text_snippet"),
        estimate_basis=salary_d.get("estimate_basis"),
    )

    company = _field("company_name")
    title   = _field("job_title")

    # Regex fallback for mandatory-find fields the LLM still missed.
    if not company.value:
        fallback = _regex_fallback_company(jd_text) or (
            _parse_filename_company(filename) if filename else None
        )
        if fallback:
            company = ExtractedField(value=fallback, confidence="low",
                                     source_text_snippet=None)
    if not title.value:
        fallback = _regex_fallback_title(jd_text)
        if fallback:
            title = ExtractedField(value=fallback, confidence="low",
                                   source_text_snippet=None)

    role_family = _field("role_family")
    known_families = get_role_family_names(user_id=user_id)
    if role_family.value not in known_families and role_family.value != _FALLBACK_ROLE_FAMILY:
        role_family = ExtractedField(value=_FALLBACK_ROLE_FAMILY, confidence="low",
                                     source_text_snippet=None)

    return JDIntakeExtraction(
        company_name=company,
        job_title=title,
        role_family=role_family,
        employment_type=_field("employment_type"),
        cover_letter_required=_field("cover_letter_required"),
        salary=salary,
        location_analysis=location_analysis,
        status="success",
    )
