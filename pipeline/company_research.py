# pipeline/company_research.py
# Auto-curated company signal research via live grounded web search
# (Gemini's web_search_options, verified working — real citations in
# the response, not training-data guessing). Runs at intake time to
# pre-fill the company signal section the same way jd_intake_extractor
# pre-fills company/title/salary/location.
#
# Separate module from jd_intake_extractor.py on purpose: that one works
# purely off JD text already in hand, no network call beyond the model
# itself. This one depends on live retrieval, source quality, and
# citations — a meaningfully different risk profile that deserves its
# own module rather than being bundled in.

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pipeline.model_caller import call_model, ModelCallError

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "company_research.md"
_SALUTATION_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "salutation_research.md"

# Job titles end in a seniority/role noun the team label shouldn't carry
# ("Business Operations Associate" -> "Business Operations"). Ordered
# longest-phrase-first so "Senior Manager" matches before "Manager" alone.
_SENIORITY_SUFFIXES = [
    "senior manager", "senior associate", "senior analyst", "senior specialist",
    "associate director", "deputy director",
    "manager", "associate", "analyst", "specialist", "director", "lead",
    "coordinator", "officer", "administrator", "representative", "assistant",
]


def derive_team_label(job_title: str) -> str:
    """
    Deterministic, no model call needed — strips the trailing seniority/
    role noun from the job title to get a department/function label
    ("Business Operations Associate" -> "Business Operations"). Confirmed
    against Joe's real target-company submission, which used exactly this
    derivation ("[Title] Associate" -> "[Title]
    Team"). Falls back to the full job title if no known
    suffix matches, rather than guessing at a truncation.
    """
    title_lower = job_title.strip().lower()
    for suffix in _SENIORITY_SUFFIXES:
        if title_lower.endswith(" " + suffix):
            return job_title.strip()[: -(len(suffix) + 1)].strip()
    return job_title.strip()


@dataclass
class CompanyResearchResult:
    found_signal: bool
    signal_type: Optional[str]
    signal_text: Optional[str]
    signal_source: Optional[str]
    confidence: str
    grounding_sources: list
    status: str  # success | error
    error_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "found_signal": self.found_signal,
            "signal_type": self.signal_type,
            "signal_text": self.signal_text,
            "signal_source": self.signal_source,
            "confidence": self.confidence,
            "grounding_sources": self.grounding_sources,
            "status": self.status,
            "error_type": self.error_type,
        }


def _error_result(error_type: str) -> CompanyResearchResult:
    return CompanyResearchResult(
        found_signal=False,
        signal_type=None,
        signal_text=None,
        signal_source=None,
        confidence="low",
        grounding_sources=[],
        status="error",
        error_type=error_type,
    )


def research_company(company_name: str, job_title: str, application_id: str = "intake") -> CompanyResearchResult:
    """
    One grounded model call — finds a specific, current, citable fact
    about the company and condenses it into the same signal_type/
    signal_text/signal_source shape the intake form already uses for
    manual entry. Returns found_signal=False (not an error) when the
    model genuinely couldn't find anything specific — that's an honest
    result, not a failure, and should not be papered over with a vague
    or fabricated-sounding signal.
    """
    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = (
        prompt_template
        .replace("{company_name}", company_name)
        .replace("{job_title}", job_title)
    )

    try:
        response = call_model(
            node_name="company_research",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_PROMPT_PATH),
            web_search_options={"search_context_size": "low"},
        )
    except ModelCallError as e:
        return _error_result(e.error_type)

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except Exception:
        return _error_result("invalid_response")

    return CompanyResearchResult(
        found_signal=bool(parsed.get("found_signal")),
        signal_type=parsed.get("signal_type"),
        signal_text=parsed.get("signal_text"),
        signal_source=parsed.get("signal_source"),
        confidence=parsed.get("confidence", "low"),
        grounding_sources=response.grounding_sources or [],
        status="success",
    )


# ==============================================================================
# SALUTATION RESEARCH — named hiring contact via reporting-line lookup
# See prompts/salutation_research.md for the search strategy and why a
# reporting-line title is the search anchor, not a generic recruiter search.
# ==============================================================================

@dataclass
class HiringContactResult:
    reporting_title_found: bool
    reporting_title: Optional[str]
    matched_person_found: bool
    matched_person_name: Optional[str]
    matched_person_title: Optional[str]
    source_url: Optional[str]
    name_confidence: str
    honorific_confidence: str
    honorific: Optional[str]
    status: str  # success | error
    error_type: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "reporting_title_found": self.reporting_title_found,
            "reporting_title": self.reporting_title,
            "matched_person_found": self.matched_person_found,
            "matched_person_name": self.matched_person_name,
            "matched_person_title": self.matched_person_title,
            "source_url": self.source_url,
            "name_confidence": self.name_confidence,
            "honorific_confidence": self.honorific_confidence,
            "honorific": self.honorific,
            "status": self.status,
            "error_type": self.error_type,
        }


def _error_contact_result(error_type: str) -> HiringContactResult:
    return HiringContactResult(
        reporting_title_found=False, reporting_title=None,
        matched_person_found=False, matched_person_name=None,
        matched_person_title=None, source_url=None,
        name_confidence="none", honorific_confidence="none", honorific=None,
        status="error", error_type=error_type,
    )


def research_hiring_contact(company_name: str, job_title: str, jd_text: str,
                             application_id: str = "intake") -> HiringContactResult:
    """
    Looks for a named hiring contact using the JD's stated reporting line
    as the search anchor (see prompts/salutation_research.md). Returns
    reporting_title_found=False (not an error) when the JD simply doesn't
    state a reporting relationship — that's an honest, common result, not
    a failure, and the caller should route straight to the department/
    team fallback rather than treating it as something gone wrong.
    """
    prompt_template = _SALUTATION_PROMPT_PATH.read_text(encoding="utf-8")
    prompt_body = (
        prompt_template
        .replace("{company_name}", company_name)
        .replace("{job_title}", job_title)
        .replace("{jd_text_excerpt}", (jd_text or "")[:3000])
    )

    try:
        response = call_model(
            node_name="salutation_research",
            messages=[{"role": "user", "content": prompt_body}],
            application_id=application_id,
            prompt_path=str(_SALUTATION_PROMPT_PATH),
            web_search_options={"search_context_size": "low"},
        )
    except ModelCallError as e:
        return _error_contact_result(e.error_type)

    raw = response.content.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except Exception:
        return _error_contact_result("invalid_response")

    return HiringContactResult(
        reporting_title_found=bool(parsed.get("reporting_title_found")),
        reporting_title=parsed.get("reporting_title"),
        matched_person_found=bool(parsed.get("matched_person_found")),
        matched_person_name=parsed.get("matched_person_name"),
        matched_person_title=parsed.get("matched_person_title"),
        source_url=parsed.get("source_url"),
        name_confidence=parsed.get("name_confidence", "none"),
        honorific_confidence=parsed.get("honorific_confidence", "none"),
        honorific=parsed.get("honorific"),
        status="success",
    )


def build_salutation(contact: HiringContactResult, company_name: str, team_label: str) -> dict:
    """
    Assembles the actual salutation string from the research result and
    the deterministic team label, following the fallback chain confirmed
    against Joe's real target-company submission ("Dear [Title]
    Team,") — hybrid person+team, not
    person-only, when a name is found.

    Returns {salutation, confidence, requires_review} — requires_review
    is True whenever anything below the top-confidence case was used, so
    the dashboard can flag it for a look before the letter goes out.
    """
    team_phrase = f"{company_name} {team_label} Team" if team_label else f"{company_name} Hiring Team"

    if (contact.status == "success" and contact.matched_person_found
            and contact.name_confidence == "high"):
        if contact.honorific_confidence == "high" and contact.honorific:
            last_name = contact.matched_person_name.split()[-1] if contact.matched_person_name else ""
            return {
                "salutation": f"Dear {contact.honorific} {last_name} and {team_phrase},",
                "confidence": "high",
                "requires_review": False,
            }
        return {
            "salutation": f"Dear {contact.matched_person_name} and {team_phrase},",
            "confidence": "medium",
            "requires_review": True,
        }

    if team_label:
        return {
            "salutation": f"Dear {team_phrase},",
            "confidence": "low" if contact.status == "success" else "none",
            "requires_review": True,
        }

    return {
        "salutation": "Dear Hiring Team,",
        "confidence": "none",
        "requires_review": True,
    }
