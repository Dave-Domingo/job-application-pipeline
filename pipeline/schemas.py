# pipeline/schemas.py
# Shared Pydantic schema definitions for typed pipeline sub-objects.
# Imported by packet.py (for field types) and by the modules that produce these objects.
# Adding a schema here: define it once, import it in both places — no duplicate definitions.

from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, List


class CoverLetterBriefSchema(BaseModel):
    """
    Output of generate_cover_letter_brief (brief assembly node).
    Carries enriched source_facts candidate pool and application-specific context
    to the planner node (plan_cover_letter). Does not pre-build bridge or thesis.
    Schematic reference: docs/cover_letter_construction_schematic.md §2, §2a, §17
    """
    model_config = ConfigDict(extra="allow")

    # Cover letter identity
    cover_letter_required: bool
    cover_letter_type: str
    strategy_version: str
    career_transition_required: bool

    # Primary construction material — enriched source blocks (§2a)
    source_facts: list = Field(default_factory=list)

    # JD and company context (§2)
    jd_problem_statement: str = ""
    parsed_jd_requirements: dict = Field(default_factory=dict)
    company_inputs: dict = Field(default_factory=dict)
    role_family: Optional[str] = None
    role_family_overlay: dict = Field(default_factory=dict)

    # Skill tier separation (§2)
    developing_skills: list = Field(default_factory=list)
    verified_skills: list = Field(default_factory=list)

    # Claim boundaries (§2)
    risk_controls: list = Field(default_factory=list)
    readiness_blockers: list = Field(default_factory=list)

    # Coverage assessment (§4)
    chapter_coverage_warning: bool = False
    chapter_coverage_notes: Optional[str] = None

    # Operational metadata
    tone_rules: list = Field(default_factory=list)
    audit_requirements: dict = Field(default_factory=dict)
    coverage_status: str = "adequate"
    coverage_warnings: list = Field(default_factory=list)
    manual_input_required: bool = False
    company_specificity_status: str = "thin"
    ready_for_draft: bool = True

    # Resume chapter context (from approved retrieval manifest, if available)
    resume_chapter_summary: Optional[dict] = None
    ai_chapter_prominent: bool = False

    # Artifact tracking
    artifact_label: str = "cover_letter_brief_v1"
    cover_letter_brief_path: Optional[str] = None


# AIBriefSchema removed — brief assembly is now one universal path for
# every branch (see pipeline/nodes.py::generate_cover_letter_brief). The
# old ai_enablement-specific fixed_sections/proof1_inventory model it
# backed (pipeline/cover_letter_branch.py's AIEnablementBranch) is
# divested, not deleted — left in place, unused by the live pipeline,
# in case any of it becomes a personal branch-extension override later.

# AIPlanSchema removed — plan_cover_letter now produces one universal plan
# shape for every branch (see pipeline/cover_letter_planning.py and
# internal design notes (not in this public copy) §10.2), not a per-branch schema.
