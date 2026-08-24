# pipeline/packet.py
# Defines the application packet schema using Pydantic.
# This is the core data object that moves through every stage of the pipeline.
# Every node reads from and writes to this packet.

from pydantic import BaseModel, ConfigDict, field_validator
from typing import Optional
from datetime import date
from pipeline.schemas import CoverLetterBriefSchema


class ApplicationPacket(BaseModel):
    model_config = ConfigDict(extra="allow")

    # --- Job identity ---
    job_id: str
    application_id: str
    batch_id: str = "unknown_batch"
    company_name: str
    job_title: str
    job_url: str
    job_description: str
    source: str

    # --- Job details ---
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    location: Optional[str] = None
    date_found: Optional[str] = None

    # --- Cover letter and custom questions ---
    cover_letter_required: bool = False
    cover_letter_type: str = "none"
    custom_questions: list[str] = []

    # --- Notes ---
    notes: Optional[str] = None

    # --- Company signal (for close lead construction) ---
    company_signal_type: Optional[str] = None   # initiative | pain_point | culture_signal | other
    company_signal_text: Optional[str] = None
    company_signal_source: Optional[str] = None
    company_signal_auto_curated: bool = False

    # --- Pipeline status ---
    generation_status: str = "pending"
    human_review_status: str = "not_started"
    application_status: str = "not_applied"

    # --- Generated content (filled in by later pipeline nodes) ---
    role_family: Optional[str] = None
    fit_category: Optional[str] = None
    fit_score: Optional[float] = None
    priority_score: Optional[float] = None
    parsed_requirements: Optional[dict] = None
    selected_resume_blocks: list[str] = []
    resume_draft_1: Optional[dict] = None
    gap_report: Optional[dict] = None
    human_clarifications: list[dict] = []
    resume_draft_2: Optional[dict] = None
    independent_review: Optional[dict] = None
    resume_draft_3: Optional[dict] = None
    final_resume: Optional[dict] = None
    # Persona group (set by route_branch node) — a per-user-defined grouping
    # in their own role_families.yaml, used only to pick which optional
    # personal cover-letter schematic override to append at generation time
    # (get_user_schematic_path). Not a schematic selector itself — the
    # cover-letter schematic is universal (see
    # internal design notes (not in this public copy)). branch_override's field name
    # is kept as-is deliberately: it's the incoming API request field the
    # frontend sends (CoverLetterRunRequest.branch_override) — renaming it
    # would require a coordinated frontend change, out of scope here.
    persona_group: Optional[str] = None
    branch_override: Optional[str] = None
    persona_group_override_used: bool = False
    persona_group_routing_reason: str = ""
    user_id: Optional[str] = None

    # Explicit per-request document-format override (pipeline/resume_styles.py).
    # None/"auto" resolves to this user's own saved default, then the global
    # default — see pdf_renderer.py's activate_style(). Same override-over-
    # default shape as branch_override above.
    format_preset_override: Optional[str] = None

    # Draft schematic text from an in-progress Stage 3 schematic-building
    # session (internal design notes (not in this public copy) §5, §7) — bypasses
    # generate_cover_letter's normal get_user_schematic_path(...) disk
    # read when set, since the schematic being reviewed isn't written to
    # its real path until final_review is actually approved. None means
    # "read from disk as normal," not "no personal schematic" — an empty
    # personal schematic is still a real, valid state handled by the
    # disk-read path itself.
    schematic_override_text: Optional[str] = None

    # Confirmed per-user word-count ceiling from this person's personal
    # schematic's Length section (prompts/agentic_chat_schematic_builder.md
    # checklist item 4), same in-progress-session-vs-disk duality as
    # schematic_override_text above. None means "no personal ceiling
    # available" — falls back to the universal WORD_COUNT_CEILING in
    # pipeline/cover_letter_validation.py, not an error state.
    schematic_word_count_ceiling: Optional[int] = None

    cover_letter_brief: Optional[CoverLetterBriefSchema] = None
    cover_letter_plan: Optional[dict] = None
    cover_letter_plan_valid: bool = False
    final_cover_letter: Optional[dict] = None

    # AI branch generation outputs
    generated_proof1: Optional[str] = None
    generated_proof2_bridge: Optional[str] = None
    assembled_letter: Optional[str] = None
    cover_letter_close_move1: Optional[str] = None
    cover_letter_review_responses: Optional[dict] = None
    cover_letter_skip_revision: bool = False
    custom_answers: list[dict] = []
    audit_report: Optional[dict] = None

    @field_validator("source")
    @classmethod
    def source_must_be_valid(cls, v):
        allowed = {"manual", "serpapi", "greenhouse", "lever", "referral", "recruiter"}
        if v not in allowed:
            raise ValueError(f"source must be one of {allowed}, got '{v}'")
        return v

    @field_validator("cover_letter_type")
    @classmethod
    def cover_letter_type_must_be_valid(cls, v):
        allowed = {"none", "short", "standard", "high_priority", "custom_prompt"}
        if v not in allowed:
            raise ValueError(f"cover_letter_type must be one of {allowed}, got '{v}'")
        return v

    @field_validator("generation_status")
    @classmethod
    def generation_status_must_be_valid(cls, v):
        allowed = {"pending", "processing", "waiting_for_user", "success", "error"}
        if v not in allowed:
            raise ValueError(f"generation_status must be one of {allowed}, got '{v}'")
        return v
