# pipeline/nodes.py
# Stub functions for every pipeline node.
# Each function accepts an ApplicationPacket, attaches placeholder output,
# and returns the updated packet.
# Real logic replaces each stub in later milestones.

from pipeline.packet import ApplicationPacket


def _get_latest_sql_draft(db_session, application_id: str, draft_type: str) -> dict | None:
    """
    SQLAlchemy equivalent of pipeline.db.get_latest_draft(), matching its
    return shape ({..., "draft": parsed_json}) so call sites didn't need
    to change their own unpacking logic.

    Fixed 2026-07-27: cover-letter nodes (plan_cover_letter,
    collect_cover_letter_review_feedback) used to call the legacy
    pipeline.db functions, which read/write data/job_pipeline.sqlite —
    the pre-Phase-0 database. Nothing has synced an `applications` row
    into that database since the SQLAlchemy migration (it has zero rows),
    so those calls either raised a foreign-key error (save_draft, a hard
    crash — caught while running the second user's real pipes test) or silently
    always returned None (get_latest_draft, a no-op that made the
    human-review gate never trigger for any real application). This and
    _save_sql_draft() below read/write the real api.models.Draft table
    instead, matching the pattern the resume flow already uses correctly.
    """
    if db_session is None:
        return None
    from api.models import Draft
    row = (
        db_session.query(Draft)
        .filter(Draft.application_id == int(application_id), Draft.draft_type == draft_type)
        .order_by(Draft.created_at.desc())
        .first()
    )
    if not row:
        return None
    import json as _json
    return {
        "draft_id": row.id,
        "draft_version": row.draft_version,
        "created_at": row.created_at,
        "file_path": row.file_path,
        "draft": _json.loads(row.draft_json) if row.draft_json else {},
    }


def _save_sql_draft(db_session, application_id: str, draft_type: str, draft_dict: dict, draft_version: int = 1) -> None:
    """SQLAlchemy equivalent of pipeline.db.save_draft() — see _get_latest_sql_draft() above."""
    if db_session is None:
        return
    from api.models import Draft
    import json as _json
    existing = (
        db_session.query(Draft)
        .filter(
            Draft.application_id == int(application_id),
            Draft.draft_type == draft_type,
            Draft.draft_version == draft_version,
        )
        .first()
    )
    if existing:
        existing.draft_json = _json.dumps(draft_dict)
    else:
        db_session.add(Draft(
            application_id=int(application_id),
            draft_type=draft_type,
            draft_version=draft_version,
            draft_json=_json.dumps(draft_dict),
        ))
    db_session.commit()


def _resolve_salutation(approved_opening_draft: dict, company_name: str, job_title: str) -> str:
    """
    Never falls through to pdf_renderer.py's generic "Dear Hiring
    Manager," — Joe's explicit instruction (2026-06-26) is that the
    absolute floor, even with zero research, is the department/team
    fallback ("Dear [Company] [Team] Team,"). If Joe skipped the
    salutation step in Opening Builder entirely (no salutation key saved
    on the approved opening), compute that deterministic fallback right
    here rather than leaving it blank and letting the old generic line
    win by default.
    """
    salutation = (approved_opening_draft or {}).get("salutation")
    if salutation:
        return salutation
    from pipeline.company_research import derive_team_label
    team_label = derive_team_label(job_title)
    if team_label:
        return f"Dear {company_name} {team_label} Team,"
    return f"Dear {company_name} Hiring Team,"


def _format_general_notes_numbered(general_notes) -> str:
    """
    Renders Joe's general revision notes as a numbered list for the
    reviser prompt, flagging any note marked as an explicit edit to the
    locked approved-opening text (M85, 2026-06-29).

    Real bug this replaced: general_notes used to be one freeform string
    with several distinct asks bundled together (e.g. "remove this
    clause, merge these sentences, and also move that clause elsewhere")
    and there was no way to verify each ask actually landed - one of
    three was silently dropped with zero record anywhere that it had
    been skipped. Numbering them gives the model (via
    general_notes_compliance in its output) a one-to-one slot to account
    for every note, and gives the locked-opening exception something
    concrete to attach to instead of relying on inference from a prose
    blob.

    Accepts the legacy plain-string format too (pre-M85 stored review
    responses) and wraps it as a single unnumbered note with no override.
    """
    if not general_notes:
        return "(none)"
    if isinstance(general_notes, str):
        return f"1. {general_notes}" if general_notes.strip() else "(none)"

    lines = []
    for i, note in enumerate(general_notes, start=1):
        text = note.get("text", "").strip()
        if not text:
            continue
        flag = " [targets_locked_opening: true — Joe is explicitly asking to edit the approved opening text itself]" if note.get("targets_locked_opening") else ""
        lines.append(f"{i}. {text}{flag}")
    return "\n".join(lines) if lines else "(none)"


def parse_jd(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic keyword matching against role_families.yaml.
    V2 (M24b): Gemini Flash-Lite enriches low-confidence classifications and
        extracts paragraph-form requirements missed by regex.
    """
    from pipeline.jd_parser import parse_jd as run_parser, enrich_parsed_jd

    parsed = run_parser(
        job_title=packet.job_title,
        company_name=packet.company_name,
        jd_text=packet.job_description,
        application_id=packet.application_id,
        user_id=packet.user_id,
    )
    parsed = enrich_parsed_jd(
        result=parsed,
        job_title=packet.job_title,
        company_name=packet.company_name,
        jd_text=packet.job_description,
        application_id=packet.application_id,
        user_id=packet.user_id,
    )
    packet.parsed_requirements = parsed.to_dict()
    packet.role_family = parsed.role_family
    return packet


def score_fit(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic scoring with role-family-aware boost and
        five-label requirement coverage matching.
    V2 (M24b): Gemini Flash-Lite generates a human-readable score rationale.
        Numeric scores remain deterministic.
    """
    from pipeline.fit_scorer import score_fit as run_scorer

    if not packet.parsed_requirements:
        return packet

    parsed_jd = {
        **packet.parsed_requirements,
        "job_title": getattr(packet, "job_title", ""),
        "company_name": getattr(packet, "company_name", ""),
    }

    scores = run_scorer(
        parsed_jd=parsed_jd,
        salary_min=packet.salary_min,
        salary_max=packet.salary_max,
        cover_letter_required=packet.cover_letter_required,
        custom_questions=packet.custom_questions,
        application_id=packet.application_id,
    )

    packet.fit_score = scores.fit_score
    packet.fit_category = scores.fit_category
    packet.priority_score = scores.priority_score

    if packet.parsed_requirements is None:
        packet.parsed_requirements = {}
    packet.parsed_requirements["scores"] = scores.to_dict()

    return packet


def retrieve_source_blocks(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic scoring with weighted ranking, hard/soft deduplication,
        and target/min/max slot allocation.
    V2: Will add embedding-based semantic matching via prompts/retriever.md.
    """
    from pipeline.retriever import retrieve_source_blocks as run_retriever

    if not packet.parsed_requirements:
        return packet

    fit_scores = packet.parsed_requirements.get("scores", {})

    retrieval = run_retriever(
        parsed_jd=packet.parsed_requirements,
        fit_scores=fit_scores,
        cover_letter_required=packet.cover_letter_required,
        custom_questions=packet.custom_questions,
        user_id=getattr(packet, "user_id", None),
    )

    packet.selected_resume_blocks = [
        b["block_id"] for b in retrieval.to_dict()["selected_resume_blocks"]
    ]
    if packet.parsed_requirements is None:
        packet.parsed_requirements = {}
    packet.parsed_requirements["retrieval"] = retrieval.to_dict()

    return packet


def generate_draft_1(packet: ApplicationPacket) -> ApplicationPacket:
    """
    Deterministic assembly from retrieved source blocks (bullets, skills,
    education) — unchanged. Profile is now actually generated via a
    small, isolated model call (pipeline/profile_generator.py) instead of
    staying a placeholder forever (M69) — same "isolate one piece" pattern
    as the cover letter opening builder, not a rewrite of this function's
    deterministic flow.
    """
    from pipeline.resume_writer import generate_draft_1 as run_writer
    from pipeline.profile_generator import generate_profile

    if not packet.parsed_requirements:
        return packet

    retrieval = packet.parsed_requirements.get("retrieval", {})
    if not retrieval:
        return packet

    draft = run_writer(
        parsed_jd=packet.parsed_requirements,
        retrieval_package=retrieval,
        job_title=packet.job_title,
        company_name=packet.company_name,
        salary_min=packet.salary_min,
        salary_max=packet.salary_max,
        user_id=packet.user_id,
    )

    draft_dict = draft.to_dict()
    profile_result = generate_profile(draft_dict.get("profile_inputs", {}), application_id=packet.application_id)
    draft_dict["profile"] = profile_result["profile"]
    draft_dict["profile_status"] = profile_result["profile_status"]
    draft_dict["profile_word_count"] = profile_result["profile_word_count"]
    draft_dict["profile_over_budget"] = profile_result["profile_over_budget"]
    if profile_result["profile_status"] == "generation_failed":
        print(f"\n    PROFILE GENERATION FAILED: {profile_result.get('error_type')}. "
              f"Profile left as placeholder.")

    packet.resume_draft_1 = draft_dict
    return packet


def analyze_gaps(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic comparison of Draft 1 bullets against JD requirements.
        Produces structured gap report with covered, weak, and missing reqs.
    V2: Will call Gemini Flash to read Draft 1 and JD together for nuanced
        gap assessment using prompt in prompts/gap_analyzer.md.
    """
    from pipeline.gap_analyzer import analyze_gaps as run_analyzer

    if not packet.parsed_requirements or not packet.resume_draft_1:
        return packet

    fit_scores = packet.parsed_requirements.get("scores", {})

    gap_report = run_analyzer(
        parsed_jd=packet.parsed_requirements,
        draft_dict=packet.resume_draft_1,
        fit_scores=fit_scores,
    )

    packet.gap_report = gap_report.to_dict()

    if packet.parsed_requirements is None:
        packet.parsed_requirements = {}
    packet.parsed_requirements["gap_report"] = gap_report.to_dict()

    return packet


def human_clarification_gate(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Checks gap report for questions requiring Joe's input.
        Writes questions to database with deduplication.
        Pauses this application if input is needed.
        Other batch applications continue unaffected.
    V2: Same gate logic — model calls happen in gap_analyzer.
    """
    from pipeline.clarification_gate import run_clarification_gate

    if not packet.gap_report:
        return packet

    gap_report = packet.gap_report
    if not gap_report.get("needs_user_input", False):
        return packet

    batch_id = getattr(packet, "batch_id", "unknown_batch")

    gate_result = run_clarification_gate(
        gap_report=gap_report,
        application_id=packet.application_id,
        job_id=packet.job_id,
        batch_id=batch_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
    )

    if gate_result["gate_status"] == "paused":
        packet.generation_status = "waiting_for_user"

    return packet


def generate_draft_2(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic reconciliation layer.
        Applies clarification answers, records revision intent,
        flags gaps and violations. Prepares clean context for V2.
        Does NOT rewrite prose or generate new language.
    V2: Claude Sonnet uses the Draft 2 package to produce polished
        final resume language within the format contract.
        Uses prompt in prompts/draft2_generator.md.
    """
    from pipeline.draft2_generator import generate_draft_2 as run_generator

    if not packet.resume_draft_1 or not packet.gap_report:
        return packet

    parsed_jd = {
        k: v for k, v in (packet.parsed_requirements or {}).items()
        if k != "scores" and k != "retrieval" and k != "gap_report"
    }

    draft2 = run_generator(
        draft1_dict=packet.resume_draft_1,
        gap_report_dict=packet.gap_report,
        application_id=packet.application_id,
        job_title=packet.job_title,
        company_name=packet.company_name,
        parsed_jd=parsed_jd,
        user_id=packet.user_id,
    )

    packet.resume_draft_2 = draft2.to_dict()
    return packet


def independent_review(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic structural reviewer and risk scanner.
        Checks format, traceability, coverage, forbidden phrases,
        soft style flags, and internal consistency.
        Does NOT assess voice, persuasion, or hiring-manager impact.
        Review method: deterministic_structural_with_flag_scan
    V2: Gemini Flash reads the actual draft and JD for genuine
        fresh-eyes hiring-manager critique.
        Uses prompt in prompts/independent_reviewer.md.
    """
    from pipeline.independent_reviewer import run_independent_review

    if not packet.resume_draft_2:
        return packet

    parsed_jd = {
        k: v for k, v in (packet.parsed_requirements or {}).items()
        if k not in ("scores", "retrieval", "gap_report")
    }
    gap_report = packet.gap_report or {}

    review = run_independent_review(
        draft2_dict=packet.resume_draft_2,
        parsed_jd=parsed_jd,
        gap_report=gap_report,
        application_id=packet.application_id,
        user_id=packet.user_id,
    )

    packet.independent_review = review.to_dict()
    return packet


def reconcile_draft_3(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic reconciler. Assigns dispositions to all review findings,
        builds V2 rewrite brief, writes blocking report if open_blocking
        issues exist. Does NOT generate prose.
    V2: Claude Sonnet reads Draft 3 package and produces polished
        final language. Uses prompt in prompts/reconciler.md.
    """
    from pipeline.reconciler import reconcile_draft_3 as run_reconciler
    from pathlib import Path

    if not packet.resume_draft_2 or not packet.independent_review:
        return packet

    parsed_jd = {
        k: v for k, v in (packet.parsed_requirements or {}).items()
        if k not in ("scores", "retrieval", "gap_report")
    }
    gap_report = packet.gap_report or {}
    output_base = Path(__file__).parent.parent / "outputs"

    draft3 = run_reconciler(
        draft2_dict=packet.resume_draft_2,
        independent_review_dict=packet.independent_review,
        parsed_jd=parsed_jd,
        gap_report=gap_report,
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
        output_base_path=output_base,
        user_id=packet.user_id,
    )

    packet.resume_draft_3 = draft3.to_dict()

    # If blocking issues exist, pause the pipeline
    if draft3.blocking_issues:
        packet.generation_status = "waiting_for_user"
        print(f"\n    BLOCKED: {len(draft3.blocking_issues)} blocking issue(s).")
        if draft3.blocking_report_path:
            print(f"    Report  : {draft3.blocking_report_path}")
            print(f"    Fix the issues, then resume the application from the React app.")

    return packet


def audit_resume(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Deterministic audit gate. Scans candidate-facing resume fields for
        em dashes, forbidden tools/phrases, internal leakage, structural
        integrity, and open blocking issues. Read-only — does not modify drafts.
    V2: GPT-4o-mini will audit claim traceability and overstatement.
        Uses prompt in prompts/audit_resume.md (not yet built).
    """
    from pipeline.audit_resume import run_audit_resume

    if not packet.resume_draft_3:
        return packet

    report = run_audit_resume(
        draft3_dict=packet.resume_draft_3,
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
    )

    packet.audit_report = report.to_dict()

    if not report.audit_passed:
        packet.generation_status = "waiting_for_user"
        print(f"\n    AUDIT FAILED: {report.fail_count} fail(s), "
              f"{report.warning_count} warning(s).")
        print(f"    {report.blocking_reason}")
        print(f"    Run: python scripts/check_audit.py")
        print(f"    Fix the issues, then resume the application from the React app.")

    return packet


def generate_custom_answer_briefs(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Classifies each custom question by type, selects proof stories,
        builds structured answer briefs with strategy, key points, source
        traceability, risk controls, and readiness gating. Prompt-first —
        the career bridge is used only when the question calls for it.
        Does NOT generate prose. Output is structured briefs for V2.
    V2: Claude Sonnet reads each brief and writes the actual answer.
        Uses prompt in prompts/custom_answer_writer.md (not yet built).
    """
    if not packet.custom_questions:
        return packet

    from pipeline.custom_question_writer import generate_custom_answer_briefs as run_writer

    briefs = run_writer(
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
        custom_questions=packet.custom_questions,
        role_family=packet.role_family,
        has_company_input=False,
        user_id=packet.user_id,
    )

    packet.custom_answers = [b.to_dict() for b in briefs]

    manual_count = sum(1 for b in briefs if b.manual_review_required)
    blocked_count = sum(1 for b in briefs if not b.ready_for_v2_write)

    if blocked_count:
        print(f"\n    CUSTOM Q: {blocked_count} brief(s) not ready for V2 write.")
    if manual_count:
        print(f"    CUSTOM Q: {manual_count} brief(s) require manual review.")
    if briefs:
        print(f"    CUSTOM Q: {len(briefs)} brief(s) generated. "
              f"Run: python scripts/check_custom_answers.py")

    return packet


def write_custom_answers(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V2: Writes prose for each ready custom answer brief via
    prompts/custom_answer_writer.md. Output is dashboard-editable text for
    copy/paste into employer application forms — not a rendered document,
    since these questions are typically free-text boxes on the application
    webpage itself. Joe reviews and shapes every answer before submission;
    this node's job is a strong first draft per question.

    Briefs not ready_for_v2_write (blocked on missing company input, etc.)
    are skipped — written prose from an incomplete brief would just be a
    confident-sounding guess. Each brief dict is updated in place with the
    written answer under "final_answer".
    """
    if not packet.custom_answers:
        return packet

    import json as _json
    from pathlib import Path as _Path

    _PROMPT_PATH = _Path(__file__).parent.parent / "prompts" / "custom_answer_writer.md"
    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")

    from pipeline.custom_answer_validation import (
        run_with_regeneration_gate,
        attach_validation_metadata,
    )

    written_count = 0
    skipped_count = 0

    for brief in packet.custom_answers:
        if not brief.get("ready_for_v2_write"):
            skipped_count += 1
            continue

        length_constraints = brief.get("length_constraints", {})

        prompt_body = (
            prompt_template
            .replace("{company_name}", packet.company_name or "")
            .replace("{job_title}", packet.job_title or "")
            .replace("{question_text}", brief.get("question_text", ""))
            .replace("{question_type}", brief.get("question_type", ""))
            .replace("{answer_strategy}", brief.get("answer_strategy", ""))
            .replace("{use_career_bridge}", str(brief.get("use_career_bridge", False)))
            .replace("{key_points}", _json.dumps(brief.get("key_points", [])))
            .replace("{approved_claims}", _json.dumps(brief.get("approved_claims", [])))
            .replace("{claims_to_avoid}", _json.dumps(brief.get("claims_to_avoid", [])))
            .replace("{risk_controls}", _json.dumps(brief.get("risk_controls", [])))
            .replace("{length_constraints}", _json.dumps(length_constraints))
            .replace("{readiness_blockers}", _json.dumps(brief.get("readiness_blockers", [])))
        )

        result, checks, attempt = run_with_regeneration_gate(
            application_id=packet.application_id,
            prompt_path=str(_PROMPT_PATH),
            initial_prompt_body=prompt_body,
            length_constraints=length_constraints,
            log_prefix=f"Custom answer Q{brief.get('question_index', '?') + 1}",
        )

        if result is None:
            continue

        result = attach_validation_metadata(result, checks, attempt)
        brief["final_answer"] = result
        written_count += 1

        if not checks["punctuation_passes"]:
            print(f"    [Q{brief.get('question_index', '?') + 1} PUNCTUATION VIOLATION — UNRESOLVED] "
                  f"em_dash={checks['em_dash_count']} semicolon={checks['semicolon_count']}")
        if not checks["length_passes"]:
            print(f"    [Q{brief.get('question_index', '?') + 1} LENGTH — UNRESOLVED] "
                  f"{checks['word_count']} words / {checks['char_count']} chars exceeds constraint.")

    print(f"\n    CUSTOM Q WRITE: {written_count} answer(s) written, "
          f"{skipped_count} skipped (not ready_for_v2_write).")

    return packet


def render_resume_pdf(packet: ApplicationPacket) -> ApplicationPacket:
    """
    Renders the resume PDF from Draft 3 directly (pipeline/pdf_renderer.py,
    HTML/CSS -> WeasyPrint — no DOCX intermediate step, see 2026-08-06
    cloud migration), then applies a trim loop if the resume overflows:

      1-line overflow  → drop 2 lowest-scored skills (8→6). Skills list in
                         draft1_content is already sorted score-descending by
                         build_skills_section(), so skills[:6] is correct.
      2+ line overflow → drop lowest adjusted_score bullet overall (looked up
                         from retrieval DB by source_block_id). Repeat until
                         1 page or bullet floor is hit.

    Bullet floor: min_if_included per section from resume_config.yaml.
    Skills floor: 6 (never trimmed below 6 via automated path).
    If floor is hit and still overflowing: layout_warnings flag set;
    pipeline does not fail — human sees it in the review package.
    """
    import copy
    import json as _json
    from pipeline.pdf_renderer import render_resume_pdf as run_renderer
    from pipeline.pdf_renderer import check_page_overflow
    from pipeline.pdf_renderer import select_content_source
    from pipeline.config_loader import load_all_configs
    from pathlib import Path

    if not packet.resume_draft_3:
        return packet

    _format_preset_override = getattr(packet, "format_preset_override", None)

    output_base = Path(__file__).parent.parent / "outputs"

    # --- Load retrieval scores keyed by block_id for bullet ranking ---
    # Scores are always passed directly on the packet from the API router.
    retrieval_scores: dict[str, float] = getattr(packet, "cached_retrieval_scores", None) or {}

    # --- Load section floors from resume_config ---
    section_floors: dict[str, int] = {}
    try:
        configs = load_all_configs(user_id=packet.user_id)
        role_family = getattr(packet, "role_family", None) or "default"
        chapter_cfg = configs.get("resume_config", {}).get("chapter_multipliers", {})
        family_cfg  = chapter_cfg.get(role_family) or chapter_cfg.get("default", {})
        for sec_id, sec_cfg in family_cfg.items():
            section_floors[sec_id] = sec_cfg.get("min_if_included", 1)
    except Exception:
        pass

    SKILLS_FLOOR    = 6
    MAX_TRIM_PASSES = 8  # safety ceiling

    # Accumulate trim stats across re-renders (meta resets on each run_renderer call)
    _skills_trimmed  = 0
    _bullets_trimmed = 0
    _trim_applied    = False
    _trim_hit_floor  = False

    # Work on a deep copy so packet.resume_draft_3 stays unmodified
    working_draft = copy.deepcopy(packet.resume_draft_3)

    # Pin the final versioned output path before any rendering so the trim loop
    # can write to a fixed temp file on every iteration without creating multiple
    # versioned files.  The temp file is renamed to the final path once done.
    #
    # Folder keyed by user + company + title (pipeline/paths.py), not bare
    # packet.application_id — found 2026-07-28 that this internal trim-render
    # step and the on-demand export endpoints (api/routers/pipeline.py) wrote
    # the same application's output to two different, unscoped folders. This
    # is the one every real pipeline run hits, not just exports.
    from pipeline.paths import get_output_folder_name
    _out_dir = output_base / get_output_folder_name(packet.user_id, packet.company_name, packet.job_title)
    _out_dir.mkdir(parents=True, exist_ok=True)
    import re as _re
    _existing = [
        int(m.group(1))
        for f in _out_dir.glob("resume_draft_v*.pdf")
        if (m := _re.match(r"resume_draft_v(\d+)\.pdf$", f.name))
    ]
    _final_path = _out_dir / f"resume_draft_v{max(_existing, default=0) + 1}.pdf"
    _temp_path  = _out_dir / "resume_draft_trim_temp.pdf"

    meta = run_renderer(
        draft3_dict=working_draft,
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
        output_base_path=output_base,
        output_path=_temp_path,
        user_id=packet.user_id,
        style_preset=_format_preset_override,
    )

    # Per-user page-target (the resume format spec (removed from this public copy)) —
    # resolved the same way run_renderer resolved its own active style
    # (explicit override > user's saved default > global default), so this
    # reads the real target for whatever style actually rendered above,
    # not always the global default of 1.
    from pipeline.pdf_renderer import resolve_effective_style_name
    from pipeline.resume_styles import resolve_style_preset
    _style = resolve_style_preset(resolve_effective_style_name(packet.user_id, _format_preset_override))
    _page_target = _style.page_target

    # --- Page-fit check and trim loop ---
    for _pass in range(MAX_TRIM_PASSES):
        page_count, overflow_pts = check_page_overflow(meta.file_path)
        meta.page_count = page_count
        if page_count <= _page_target:
            break

        content, _ = select_content_source(working_draft)

        # Overflow severity threshold uses THIS render's actually-resolved
        # style (meta.font_size_body_pt), not a static default — a
        # different format preset can have a different body font size,
        # and importing a fixed value here would silently misclassify
        # overflow severity for it. See pdf_renderer.py's
        # get_body_line_height_pt docstring.
        if overflow_pts <= meta.font_size_body_pt:
            # 1-line overflow → trim 2 skills (sorted desc by score; last 2 = lowest)
            skills = content.get("skills", [])
            if len(skills) > SKILLS_FLOOR:
                content["skills"] = skills[:SKILLS_FLOOR]
                _skills_trimmed += len(skills) - SKILLS_FLOOR
                _trim_applied = True
            else:
                _trim_hit_floor = True
                meta.layout_warnings.append(
                    f"Skills already at floor ({SKILLS_FLOOR}); cannot trim further. "
                    "Resume may still be 2 pages — manual review required."
                )
                break
        else:
            # 2+ line overflow → drop lowest-scored bullet overall
            all_bullets = []
            for sec in content.get("experience_sections", []):
                sec_id  = sec.get("section_id") or _infer_section_id(sec)
                floor   = section_floors.get(sec_id, 1)
                current = len(sec.get("bullets", []))
                if current > floor:
                    for b in sec["bullets"]:
                        score = retrieval_scores.get(b.get("source_block_id", ""), 0.0)
                        all_bullets.append((score, sec, b))

            if not all_bullets:
                _trim_hit_floor = True
                meta.layout_warnings.append(
                    "All sections at min_if_included floor; cannot trim bullets further. "
                    "Resume may still be 2 pages — manual review required."
                )
                break

            # Drop the bullet with the lowest adjusted score
            all_bullets.sort(key=lambda x: x[0])
            _, target_sec, target_bullet = all_bullets[0]
            target_sec["bullets"].remove(target_bullet)
            _bullets_trimmed += 1
            _trim_applied = True

        # Re-render with trimmed content and re-check (overwrites same temp file)
        meta = run_renderer(
            draft3_dict=working_draft,
            application_id=packet.application_id,
            company_name=packet.company_name,
            job_title=packet.job_title,
            output_base_path=output_base,
            output_path=_temp_path,
            user_id=packet.user_id,
            style_preset=_format_preset_override,
        )

    # Final pass: once genuinely committed to a 2+ page document (not a
    # 1-page-target user who merely hit the trim floor), give Education
    # its own page with the banner repeated, instead of leaving Skills
    # orphaned alone at the top of page 2 with no header and no margin
    # (Joe, 2026-08-10). Only fires when page_target actually allows more
    # than 1 page — never forces a 1-page-target resume to grow a page
    # just for this.
    if meta.page_count > 1 and _page_target > 1:
        meta = run_renderer(
            draft3_dict=working_draft,
            application_id=packet.application_id,
            company_name=packet.company_name,
            job_title=packet.job_title,
            output_base_path=output_base,
            output_path=_temp_path,
            user_id=packet.user_id,
            style_preset=_format_preset_override,
            force_education_page_break=True,
        )
        page_count, _ = check_page_overflow(meta.file_path)
        meta.page_count = page_count

    # Rename temp → final versioned file (one file regardless of trim iterations)
    _temp_path.replace(_final_path)
    meta.file_path = str(_final_path)

    meta.trim_applied    = _trim_applied
    meta.skills_trimmed  = _skills_trimmed
    meta.bullets_trimmed = _bullets_trimmed
    meta.trim_hit_floor  = _trim_hit_floor
    packet.final_resume = meta.to_dict()
    packet.resume_draft_3 = working_draft  # write back trimmed content so callers can persist it

    print(f"\n    PDF written  : {meta.file_path}")
    print(f"    Pages        : {meta.page_count}")
    if _trim_applied:
        parts = []
        if _skills_trimmed:
            parts.append(f"{_skills_trimmed} skill(s) dropped")
        if _bullets_trimmed:
            parts.append(f"{_bullets_trimmed} bullet(s) dropped")
        print(f"    Trim applied : {', '.join(parts)}")
    if _trim_hit_floor:
        print(f"    [trim floor] : See layout_warnings — manual review needed.")
    if meta.layout_warnings:
        for w in meta.layout_warnings:
            print(f"    [layout warn]: {w}")

    return packet


def _infer_section_id(sec: dict) -> str:
    """
    Fallback for section_id on older cached drafts generated before
    resume_writer.py started setting it directly on ExperienceSection.
    No longer guesses from role_title text (that only ever worked for
    Joe's own chapter names) — floor lookups just use the default floor
    (1) via section_floors.get(sec_id, 1) when this returns "".
    """
    return ""


def research_company_signal(packet: ApplicationPacket) -> ApplicationPacket:
    """
    Automatic company-signal research (M78, Joe 2026-06-27) — until now
    this only ever ran via a manual "Auto-research company signal"
    button at intake (batch_intake.py); nothing in the actual pipeline
    ever called it. Caught live on a real application: the
    button was never clicked during a 3-JD batch upload, so
    generate_cover_letter_brief built a brief with company_signal_text
    permanently null, and the writer correctly inserted a
    "[NEEDS COMPANY SIGNAL]" placeholder in the close per schematic
    instructions — a real, working safeguard, but one that shouldn't
    have had anything to safeguard against if research had run
    automatically in the first place.

    Skips if a signal already exists (manual intake entry takes
    priority, never silently overwritten) or if this application
    doesn't need a cover letter at all (no consumer for the signal).
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet
    if packet.company_signal_text:
        return packet

    from pipeline.company_research import research_company
    result = research_company(packet.company_name, packet.job_title, application_id=packet.application_id)
    if result.status != "success":
        packet.company_signal_warning = (
            f"Company signal research failed (error_type={result.error_type}). "
            f"The closing paragraph will be generic until this is resolved."
        )
        print(f"\n    COMPANY RESEARCH ERROR: {packet.company_signal_warning}")
        return packet
    if not result.found_signal:
        packet.company_signal_warning = (
            f"Company research ran but found no public signal for '{packet.company_name}' "
            f"(no web presence detected). The closing paragraph will be generic."
        )
        print(f"\n    COMPANY RESEARCH: {packet.company_signal_warning}")
        return packet

    packet.company_signal_type = result.signal_type
    packet.company_signal_text = result.signal_text
    packet.company_signal_source = result.signal_source
    packet.company_signal_auto_curated = True

    # Signal is written to the new DB by the API router after this node returns.
    # The old-DB write was removed in Phase 3 — terminal scripts are retired
    # and no remaining caller reads from job_pipeline.sqlite for signal data.

    print(f"\n    COMPANY RESEARCH: found signal ({result.signal_type}, confidence={result.confidence}).")
    return packet


def route_branch(packet: ApplicationPacket) -> ApplicationPacket:
    """
    Determines this application's persona group and sets it on the packet.
    Persona group is a per-user-defined label (role_families.yaml's
    persona_group field) used only to pick which optional personal
    cover-letter schematic override to append at generation time — the
    cover-letter schematic itself is universal (see
    internal design notes (not in this public copy) §1.1), so this no longer
    selects a different prompt file the way "branch" used to. Kept
    coarser than role_family deliberately: a user whose narrative spans
    several adjacent role families writes one override file per persona
    group, not one per family, avoiding the kind of duplicated-content
    drift risk the writer/reviser prompt split already got burned by once.
    Supports manual override via packet.branch_override (field name kept
    as-is — it's the incoming API request field the frontend sends;
    renaming it needs a coordinated frontend change, out of scope here).
    """
    import logging
    from pipeline.paths import PIPELINE_DEFAULT_USER

    override = getattr(packet, "branch_override", None)
    role_family = getattr(packet, "role_family", None)
    user_id = getattr(packet, "user_id", None)

    if not user_id:
        user_id = PIPELINE_DEFAULT_USER
        logging.warning(
            "[route_branch] user_id not set on packet — defaulting to "
            f"'{PIPELINE_DEFAULT_USER}'. Set explicitly before multi-user go-live."
        )

    if override and override != "auto":
        persona_group = override
        override_used = True
        routing_reason = f"Manual override -> {override}"
    else:
        # Config-driven routing: each family in the current user's own
        # role_families.yaml declares its own "persona_group" field.
        #
        # Fixed 2026-07-27: unrecognized or missing role_family, or a
        # family with no persona_group field, used to default to
        # "ai_enablement" — one of Joe's own persona groups, hardcoded
        # here as the "safe" fallback (preserving the old M131 patch's
        # behavior: an unrecognized value shouldn't silently block
        # generation the way the target company case did). Caught live running
        # the second user's Phase 5 pipes test with role_family unset: routed her to
        # "ai_enablement" too. The practical damage was contained only by
        # coincidence — get_user_schematic_path() is per-user-directory-
        # scoped, so it looked for users/second_user/schematics/
        # ai_enablement_schematic.md, which doesn't exist, so no override
        # loaded rather than actually pulling Joe's file — but the
        # fallback value itself was still wrong for every non-Joe user.
        # Empty string preserves the exact same "don't block generation"
        # behavior (no schematic file will match it, generation proceeds
        # with the universal schematic only) without hardcoding any
        # specific user's persona group as the generic default.
        from pipeline.config_loader import get_role_family, get_unique_persona_group
        family_config = None
        if role_family:
            try:
                family_config = get_role_family(role_family, user_id=user_id)
            except KeyError:
                family_config = None
        persona_group = (family_config or {}).get("persona_group", "")
        override_used = False
        if persona_group:
            routing_reason = f"Classifier: {role_family} -> {persona_group}"
        else:
            # Classification missed, or landed on a family with no
            # persona_group configured. Added 2026-08-08: if this user's
            # real role families all agree on a single persona_group
            # anyway, there's no ambiguity being preserved by leaving this
            # empty — every family they've actually set up would load the
            # same personal schematic regardless of which one the JD
            # matched. Only a genuinely multi-persona-group user still
            # falls through to no override here.
            fallback = get_unique_persona_group(user_id)
            if fallback:
                persona_group = fallback
                routing_reason = (
                    f"Classifier: {role_family or '(unclassified)'} -> no direct match, "
                    f"but this user has only one configured persona group -> {fallback}"
                )
            else:
                routing_reason = f"Classifier: {role_family} -> {persona_group or '(none — no schematic override)'}"

    packet.persona_group = persona_group
    packet.user_id = user_id
    packet.persona_group_override_used = override_used
    packet.persona_group_routing_reason = routing_reason

    print(f"\n    PERSONA GROUP ROUTING: {routing_reason}")
    return packet


def generate_cover_letter_brief(packet: ApplicationPacket, db_session=None) -> ApplicationPacket:
    """
    Brief assembly node. One universal path for every branch — the old
    ai_enablement-specific fork (AIEnablementBranch's fixed_sections +
    proof1_inventory pre-authored-content model, via AIBriefSchema) is
    retired. That mechanism required hand-authoring full letter paragraphs
    per user in YAML ahead of time; it doesn't generalize to other users
    and is being superseded by the universal template system (see
    internal design notes (not in this public copy) §1.1). The code it depended on
    (pipeline/cover_letter_branch.py's AIEnablementBranch,
    pipeline/jd_parser.py's extract_ai_subproblems) is left in place, not
    deleted — divested from the live path, not destroyed — in case any of
    it becomes a personal branch-extension override later.
    Output consumed by plan_cover_letter.
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet

    from pipeline.cover_letter_writer import generate_cover_letter_brief as run_brief

    # Retrieval manifest: read from new DB resume draft blob when session available.
    _retrieval_manifest = None
    if db_session is not None:
        from api.models import Draft as _NewDraft
        _resume_draft = (
            db_session.query(_NewDraft)
            .filter_by(application_id=int(packet.application_id), draft_type="resume")
            .order_by(_NewDraft.created_at.desc())
            .first()
        )
        if _resume_draft and _resume_draft.draft_json:
            import json as _json_brief
            _payload = _json_brief.loads(_resume_draft.draft_json)
            _retrieval_manifest = _payload.get("retrieval_manifest")
    else:
        from pipeline.db import get_latest_draft as _get_latest_draft
        _manifest_draft = _get_latest_draft(packet.application_id, "retrieval_manifest")
        _retrieval_manifest = _manifest_draft.get("draft_dict") if _manifest_draft else None

    brief = run_brief(
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
        cover_letter_type=packet.cover_letter_type,
        role_family=packet.role_family,
        parsed_jd_requirements=packet.parsed_requirements or {},
        company_signal_type=packet.company_signal_type,
        company_signal_text=packet.company_signal_text,
        company_signal_source=packet.company_signal_source,
        jd_text=packet.job_description or "",
        retrieval_manifest=_retrieval_manifest,
        user_id=packet.user_id,
    )

    packet.cover_letter_brief = brief

    if not brief.ready_for_draft:
        print(f"\n    COVER LETTER: manual input required before planning.")
        for b in brief.readiness_blockers:
            print(f"    {b}")
    if brief.chapter_coverage_warning:
        print(f"\n    [CL coverage warn]: {brief.chapter_coverage_notes}")
        print(f"    Calibration mode recommended — inspect proof_plan before Stage 3.")
    if brief.coverage_warnings:
        for w in brief.coverage_warnings:
            print(f"    [coverage warn]: {w}")

    return packet


def plan_cover_letter(packet: ApplicationPacket, db_session=None) -> ApplicationPacket:
    """
    Universal Template A-D selection (internal design notes (not in this public copy)
    §10, §10.1, §10.2). Runs after retrieval, before generation. Supersedes
    the old bizops spine/proof-plan planner and the ai_enablement
    AIPlanSchema path for every branch — see the subspec's §1.1 for why.

    Computed once per application and reused verbatim across Draft 1 and
    every revision (subspec §10.2) — never recomputed just because
    generation is being re-entered, only if no plan exists yet or its
    plan_schema_version doesn't match current.
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet
    if not packet.cover_letter_brief:
        return packet

    from pipeline.cover_letter_planning import (
        PLAN_SCHEMA_VERSION,
        compute_deterministic_signals,
        classify_transition_shape,
        assemble_cover_letter_plan,
    )

    existing = _get_latest_sql_draft(db_session, packet.application_id, "cover_letter_plan")
    if existing and existing["draft"].get("plan_schema_version") == PLAN_SCHEMA_VERSION:
        packet.cover_letter_plan = existing["draft"]
        packet.cover_letter_plan_valid = not existing["draft"].get("manual_input_required", False)
        print(f"\n    CL PLAN: reusing existing plan "
              f"(template={existing['draft'].get('template_selected')}).")
        return packet

    retrieval = (packet.parsed_requirements or {}).get("retrieval", {})
    if not retrieval:
        print(f"\n    CL PLAN SKIPPED: no retrieval package available yet.")
        return packet

    signals = compute_deterministic_signals(retrieval, packet, arc_blocks=retrieval.get("arc_blocks", []))
    classification = classify_transition_shape(packet, retrieval, signals, packet.cover_letter_brief)
    plan = assemble_cover_letter_plan(signals, classification)

    packet.cover_letter_plan = plan
    packet.cover_letter_plan_valid = not plan.get("manual_input_required", False)

    _save_sql_draft(db_session, packet.application_id, "cover_letter_plan", plan)

    print(f"\n    CL PLAN: template={plan['template_selected']} "
          f"family={plan['template_family']} confidence={plan['selection_confidence']} "
          f"manual_input_required={plan['manual_input_required']}")
    if plan["manual_input_required"]:
        print(f"    {plan['manual_input_reason']}")
    for reason in plan.get("selection_reason", []):
        print(f"    - {reason}")

    return packet


def validate_cover_letter_plan(packet: ApplicationPacket) -> ApplicationPacket:
    """
    Programmatic validation of cover_letter_plan (internal design notes (not in this public copy)
    §10, §10.2). Does not call a model — most of the real validation already
    happened inside plan_cover_letter (manual_input_required is set there
    when the classifier can't produce a usable template). This just
    confirms the plan is structurally usable before generation proceeds.
    """
    if not packet.cover_letter_required or not getattr(packet, "cover_letter_plan", None):
        return packet

    plan = packet.cover_letter_plan
    errors = []

    if plan.get("manual_input_required"):
        errors.append(f"manual_input_required: {plan.get('manual_input_reason', '')}")
    if not plan.get("template_selected"):
        errors.append("plan is missing template_selected")
    if not plan.get("required_sentence_functions"):
        errors.append("plan is missing required_sentence_functions")

    if errors:
        packet.cover_letter_plan_valid = False
        print(f"\n    CL PLAN VALIDATION FAILED:")
        for e in errors:
            print(f"    {e}")
    else:
        packet.cover_letter_plan_valid = True
        print(f"\n    CL plan: validation passed.")

    return packet


_UNIVERSAL_SEMANTIC_RULES = """\
Judgment attribution: proof paragraphs must show what the candidate noticed,
diagnosed, prioritized, translated, coordinated, or decided - not just what
they did with a generic result attached afterward. Task-listing without the
preceding situation/constraint is not sufficient.

Confident and inviting close: every letter should read as confident and
inviting, not transactional or apologetic.

No tautological explanation of a job function back to the employer.
No empty admiration of the company ("I admire your mission...").
No vague personality adjectives used as standalone proof ("I am organized,"
"I am a strong communicator").
No overpolished consultant-speak that obscures the actual claim.
No sentence that sounds plausible but adds no new information.
"""


def generate_cover_letter(packet: ApplicationPacket, db_session=None) -> ApplicationPacket:
    """
    Universal cover letter generation (internal design notes (not in this public copy)).
    One path for every branch — the old bizops/ai_enablement fork and the
    approved-opening dependency are both retired (subspec §1.1: that gate
    only ever had a UI in the retired Streamlit dashboard, which is why
    bizops-branch generation produced empty letters). Appends this user's
    schematic override, if one exists, after the universal schematic
    (Layer 2 + Layer 3 append model).
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet
    if not packet.cover_letter_brief:
        return packet
    if not getattr(packet, "cover_letter_plan", None):
        return packet
    if not getattr(packet, "cover_letter_plan_valid", False):
        print(f"\n    CL DRAFT SKIPPED: plan validation failed. Review cover_letter_plan before proceeding.")
        return packet

    import json as _json
    from pathlib import Path as _Path
    import yaml as _yaml
    from pipeline.paths import get_user_schematic_path, get_user_schematic_config_path

    _PROMPT_PATH = _Path(__file__).parent.parent / "prompts" / "cover_letter_writer.md"
    prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")

    user_id = getattr(packet, "user_id", None)
    # "" default, not a specific persona group name — matches
    # route_branch()'s own fix (2026-07-27): get_user_schematic_path()
    # with an empty persona_group just won't match any file, safely
    # loading no override, without hardcoding any one user's group name
    # as the generic fallback. Technically unreachable in practice
    # (ApplicationPacket is a pydantic model, so the field always exists
    # once route_branch has run — this getattr default only fires if it
    # somehow never did), but still not a value that should ever have
    # named a specific user.
    persona_group = getattr(packet, "persona_group", "") or ""
    # Stage 3 override (internal design notes (not in this public copy) §5, §7): a
    # final_review sample generation needs to reflect the schematic
    # currently being reviewed, which isn't written to
    # get_user_schematic_path(...) until approval. When set, this takes
    # priority over the disk read entirely — the override already
    # represents this session's full compiled personal schematic, not an
    # addition to whatever's on disk.
    user_schematic_text = getattr(packet, "schematic_override_text", None) or ""
    if not user_schematic_text and user_id:
        schematic_path = get_user_schematic_path(user_id, persona_group)
        if schematic_path.exists():
            user_schematic_text = schematic_path.read_text(encoding="utf-8")
    if user_schematic_text:
        prompt_template = (
            prompt_template
            + "\n\n---\n\n## This User's Personal Schematic (appended override)\n\n"
            + user_schematic_text
        )

    # Same override-then-disk duality as schematic_override_text above: an
    # in-progress Stage 3 session's confirmed Length section isn't written
    # to get_user_schematic_config_path(...) until promotion, so a sample
    # generation during final_review needs the in-progress value passed
    # directly. None (from either source) means "no personal ceiling" —
    # run_with_regeneration_gate falls back to the universal
    # WORD_COUNT_CEILING, not an error state.
    word_count_ceiling = getattr(packet, "schematic_word_count_ceiling", None)
    if word_count_ceiling is None and user_id:
        config_path = get_user_schematic_config_path(user_id, persona_group)
        if config_path.exists():
            try:
                config_data = _yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
                word_count_ceiling = config_data.get("word_count_ceiling")
            except Exception:
                word_count_ceiling = None

    brief = packet.cover_letter_brief.model_dump()
    plan = packet.cover_letter_plan
    # Fixed 2026-07-27: was reading inv.get("unsafe_claims", ...) directly —
    # the same stale, pre-Phase-2 master_inventory.yaml section fixed
    # elsewhere in pipeline/inventory.py (get_unsafe_claims() etc.), but
    # this call site duplicated the same broken lookup inline instead of
    # calling that accessor, so the earlier fix never reached it. the second user's
    # cover letters were generating with zero forbidden-claims/forbidden-
    # phrases enforcement as a result — not a degraded-quality issue, a
    # disabled safety mechanism. See internal design notes (not in this public copy).
    from pipeline.config_loader import get_forbidden_claims, get_forbidden_phrases
    forbidden = get_forbidden_claims(user_id)
    forbidden_phrases_by_category = get_forbidden_phrases(user_id)
    forbidden_phrases = [p for phrases in forbidden_phrases_by_category.values() for p in phrases]

    prompt_body = (
        prompt_template
        .replace("{company_name}", packet.company_name or "")
        .replace("{job_title}", packet.job_title or "")
        .replace("{role_family}", str(brief.get("role_family", "") or packet.role_family or ""))
        .replace("{cover_letter_plan}", _json.dumps(plan))
        .replace("{source_facts}", _json.dumps(brief.get("source_facts", [])))
        .replace("{jd_problem_statement}", str(brief.get("jd_problem_statement", "")))
        .replace("{parsed_jd_requirements}", _json.dumps(brief.get("parsed_jd_requirements", {})))
        .replace("{company_inputs}", _json.dumps(brief.get("company_inputs", {})))
        .replace("{developing_skills}", _json.dumps(brief.get("developing_skills", [])))
        .replace("{gap_bridging_canonical_block}", _json.dumps(brief.get("gap_bridging_canonical_block", {})))
        .replace("{forbidden_claims}", _json.dumps(forbidden))
        .replace("{claim_boundaries}", _json.dumps(forbidden_phrases))
    )

    from pipeline.cover_letter_validation import (
        run_with_regeneration_gate,
        attach_validation_metadata,
    )

    gap_block = brief.get("gap_bridging_canonical_block", {}) or {}
    semantic_rules = _UNIVERSAL_SEMANTIC_RULES
    if user_schematic_text:
        semantic_rules = semantic_rules + "\n\n" + user_schematic_text

    result, checks, attempt = run_with_regeneration_gate(
        node_name="cover_letter_writer",
        prompt_path=str(_PROMPT_PATH),
        application_id=packet.application_id,
        initial_prompt_body=prompt_body,
        gap_bridging_canonical_block=gap_block,
        log_prefix="CL draft",
        forbidden_phrases=forbidden_phrases,
        semantic_rules=semantic_rules,
        word_count_ceiling=word_count_ceiling,
    )

    if result is None:
        return packet

    result = attach_validation_metadata(result, checks, attempt)
    result["salutation"] = _resolve_salutation(None, packet.company_name, packet.job_title)
    packet.final_cover_letter = result

    print(f"    CL draft final: {checks['word_count']} words (deterministic count), "
          f"template={plan.get('template_selected')}, {attempt} attempt(s) used.")

    if not checks["punctuation_passes"]:
        print(f"    [PUNCTUATION VIOLATION — UNRESOLVED] em_dash={checks['em_dash_count']} "
              f"semicolon={checks['semicolon_count']} rhetorical_pivot={len(checks['rhetorical_pivot_hits'])}")

    if not checks["word_count_passes"]:
        print(f"    [WORD COUNT — UNRESOLVED] {checks['word_count']} exceeds ceiling.")

    if not checks["gap_block_passes"]:
        print(f"    [GAP BLOCK MISMATCH — UNRESOLVED] lead_present={checks['gap_lead_present']} "
              f"bullet_mismatches={len(checks['gap_bullet_mismatches'])}")

    return packet


def collect_cover_letter_review_feedback(packet: ApplicationPacket, db_session=None) -> ApplicationPacket:
    """
    Stage 4 (schematic v4.3 §12): human review gate for the cover letter draft.
    Mirrors human_clarification_gate's pause/resume pattern — pauses the
    pipeline until Joe submits review_responses via the dashboard for THIS
    exact draft. Tied to draft_id, not draft_type, so a newly regenerated
    draft can never be silently approved by stale responses meant for an
    older version.

    Fixed 2026-07-27 (partial — see internal design notes (not in this public copy)): was
    reading the legacy pipeline.db database (get_latest_draft), which has
    zero rows for any real application, so this always silently fell
    through to "no draft found" — the gate never actually triggered for
    any real application. It also looked up draft_type="cover_letter_draft",
    but api/routers/pipeline.py actually saves the generated letter as
    draft_type="cover_letter" — a second, independent bug that would have
    stayed hidden even after fixing the database. Both fixed here. Still
    NOT fixed, and out of scope for a database-backend fix: nothing in the
    current React+FastAPI system ever saves a "cover_letter_review_responses"
    draft — that submission flow only ever existed in a retired earlier
    dashboard and hasn't been rebuilt. So this correctly finds the current draft now, but will
    always land on "waiting on Joe" until that submission endpoint exists.
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet
    if not packet.final_cover_letter:
        return packet

    latest_draft = _get_latest_sql_draft(db_session, packet.application_id, "cover_letter")
    if not latest_draft:
        return packet
    current_draft_id = latest_draft["draft_id"]

    review = _get_latest_sql_draft(db_session, packet.application_id, "cover_letter_review_responses")

    if review and review["draft"].get("responds_to_draft_id") == current_draft_id:
        # Joe already submitted responses for this exact draft — proceed.
        packet.cover_letter_review_responses = review["draft"]
        judgment = review["draft"].get("human_quality_judgment", {}).get("status")
        packet.cover_letter_skip_revision = (judgment == "would_send")
        print(f"\n    CL review: responses found for draft {current_draft_id} "
              f"(judgment={judgment}).")
        return packet

    # No responses yet for this draft — pause and wait for the dashboard.
    packet.generation_status = "waiting_for_user"
    if db_session is not None:
        from api.models import Application
        app_row = db_session.query(Application).filter(Application.id == int(packet.application_id)).first()
        if app_row:
            app_row.status = "cover_letter_review_pending"
            db_session.commit()
    print(f"\n    CL review: waiting on Joe for draft {current_draft_id}.")
    return packet


def revise_cover_letter_draft(packet: ApplicationPacket, db_session=None) -> ApplicationPacket:
    """
    Stage 5 (schematic v4.3 §12): produces Draft 2 from Joe's review
    responses. No-op if Joe's judgment was "would_send" (nothing to revise).
    If the reviser returns replan_suggestion.required, this does NOT produce
    a Draft 2 — it halts and surfaces the issue, since forcing Joe's lived
    detail into a plan that no longer fits would silently corrupt the letter.
    Full Stage 1 replan loop is not implemented yet (MVP scope) — this is the
    stop-and-surface half of that behavior.
    """
    if not packet.cover_letter_required or packet.cover_letter_type == "none":
        return packet
    if not packet.final_cover_letter or not packet.cover_letter_review_responses:
        return packet
    if packet.cover_letter_skip_revision:
        print(f"\n    CL revise: skipped — Joe's judgment was 'would_send'.")
        return packet

    import json as _json
    from pathlib import Path as _Path
    from pipeline.paths import get_user_schematic_path
    from pipeline.cover_letter_validation import (
        run_with_regeneration_gate,
        attach_validation_metadata,
    )

    # The universal schematic (sentence functions, templates, judgment
    # attribution, semantic boundaries) is not duplicated in
    # cover_letter_reviser.md — it's read from cover_letter_writer.md and
    # prepended here at runtime, so there's exactly one source of the
    # shared rules instead of two manually-synced copies (see
    # cover_letter_reviser.md's header for why that duplication was
    # already a proven bug source).
    _WRITER_PROMPT_PATH = _Path(__file__).parent.parent / "prompts" / "cover_letter_writer.md"
    _PROMPT_PATH = _Path(__file__).parent.parent / "prompts" / "cover_letter_reviser.md"
    prompt_template = (
        _WRITER_PROMPT_PATH.read_text(encoding="utf-8")
        + "\n\n---\n\n# Revision-Specific Instructions\n\n"
        + _PROMPT_PATH.read_text(encoding="utf-8")
    )

    user_id = getattr(packet, "user_id", None)
    # "" default, not a specific persona group name — matches
    # route_branch()'s own fix (2026-07-27): get_user_schematic_path()
    # with an empty persona_group just won't match any file, safely
    # loading no override, without hardcoding any one user's group name
    # as the generic fallback. Technically unreachable in practice
    # (ApplicationPacket is a pydantic model, so the field always exists
    # once route_branch has run — this getattr default only fires if it
    # somehow never did), but still not a value that should ever have
    # named a specific user.
    persona_group = getattr(packet, "persona_group", "") or ""
    user_schematic_text = ""
    if user_id:
        schematic_path = get_user_schematic_path(user_id, persona_group)
        if schematic_path.exists():
            user_schematic_text = schematic_path.read_text(encoding="utf-8")
    if user_schematic_text:
        prompt_template = (
            prompt_template
            + "\n\n---\n\n## This User's Personal Schematic (appended override)\n\n"
            + user_schematic_text
        )

    brief = packet.cover_letter_brief.model_dump()
    plan = packet.cover_letter_plan
    review = packet.cover_letter_review_responses
    # Same fix as generate_cover_letter() above — see its comment.
    from pipeline.config_loader import get_forbidden_claims, get_forbidden_phrases
    forbidden = get_forbidden_claims(user_id)
    forbidden_phrases_by_category = get_forbidden_phrases(user_id)
    forbidden_phrases = [p for phrases in forbidden_phrases_by_category.values() for p in phrases]
    gap_block = brief.get("gap_bridging_canonical_block", {}) or {}

    prompt_body = (
        prompt_template
        .replace("{company_name}", packet.company_name or "")
        .replace("{job_title}", packet.job_title or "")
        .replace("{role_family}", str(brief.get("role_family", "") or packet.role_family or ""))
        .replace("{cover_letter_plan}", _json.dumps(plan))
        .replace("{proof_plan}", _json.dumps(plan))
        .replace("{source_facts}", _json.dumps(brief.get("source_facts", [])))
        .replace("{draft_v1}", _json.dumps(packet.final_cover_letter))
        .replace("{review_responses}", _json.dumps(review.get("review_responses", [])))
        .replace("{general_notes}", _format_general_notes_numbered(review.get("general_notes", [])))
        .replace("{jd_problem_statement}", str(brief.get("jd_problem_statement", "")))
        .replace("{company_inputs}", _json.dumps(brief.get("company_inputs", {})))
        .replace("{developing_skills}", _json.dumps(brief.get("developing_skills", [])))
        .replace("{gap_bridging_canonical_block}", _json.dumps(gap_block))
        .replace("{forbidden_claims}", _json.dumps(forbidden))
        .replace("{claim_boundaries}", _json.dumps(forbidden_phrases))
    )

    semantic_rules = _UNIVERSAL_SEMANTIC_RULES
    if user_schematic_text:
        semantic_rules = semantic_rules + "\n\n" + user_schematic_text

    result, checks, attempt = run_with_regeneration_gate(
        node_name="cover_letter_reviser",
        prompt_path=str(_PROMPT_PATH),
        application_id=packet.application_id,
        initial_prompt_body=prompt_body,
        gap_bridging_canonical_block=gap_block,
        log_prefix="CL revise",
        require_change_log=True,
        forbidden_phrases=forbidden_phrases,
        semantic_rules=semantic_rules,
    )

    if result is None:
        return packet

    replan = result.get("replan_suggestion", {}) or {}
    if replan.get("required"):
        print(f"\n    CL revise: replan required — {replan.get('reason_current_plan_no_longer_fits')}")
        print(f"    Stopping. Draft 2 NOT produced — forcing this into the existing plan "
              f"would corrupt the letter. Full replan loop is not yet implemented.")
        packet.generation_status = "waiting_for_user"
        update_application_status(
            application_id=packet.application_id,
            status="cover_letter_replan_required",
        )
        return packet

    result = attach_validation_metadata(result, checks, attempt)
    result["salutation"] = (packet.final_cover_letter or {}).get("salutation") or _resolve_salutation(None, packet.company_name, packet.job_title)

    # Surface (not just log) any general note the model marked as not
    # applied - this is the visible record that the M77-era silent-drop
    # bug (see _format_general_notes_numbered docstring) can no longer
    # happen unnoticed. Doesn't block the draft - a legitimate "this
    # conflicts with a schematic rule" is a valid applied=false reason,
    # but it must show up here either way, not disappear.
    compliance = result.get("general_notes_compliance") or []
    for item in compliance:
        if not item.get("applied", True):
            print(f"\n    CL revise: general note #{item.get('note_number')} NOT applied — "
                  f"{item.get('reason', 'no reason given')}")

    # Override the model's self-reported revision_round — it has no
    # reliable way to know what round it's actually on (no input field
    # tells it), and a stale/repeated value here is what was making
    # Cover Letter Review display fresh revisions mislabeled as "draft v1"
    # (M62). Count existing drafts + 1 instead of trusting self-report,
    # same philosophy as word_count/punctuation/anchor checks elsewhere.
    from pipeline.db import count_drafts as _count_drafts
    result["draft_metadata"]["revision_round"] = _count_drafts(packet.application_id, "cover_letter_draft") + 1
    packet.final_cover_letter = result

    elab_count = len(result.get("new_flags", []))
    print(f"    CL revise final: {checks['word_count']} words (deterministic count), "
          f"{elab_count} new flag(s), {attempt} attempt(s) used.")

    if not checks["punctuation_passes"]:
        print(f"    [PUNCTUATION VIOLATION — UNRESOLVED] em_dash={checks['em_dash_count']} "
              f"semicolon={checks['semicolon_count']} rhetorical_pivot={len(checks['rhetorical_pivot_hits'])}")
    if not checks["word_count_passes"]:
        print(f"    [WORD COUNT — UNRESOLVED] {checks['word_count']} exceeds provisional ceiling of 425.")
    if not checks["gap_block_passes"]:
        print(f"    [GAP BLOCK MISMATCH — UNRESOLVED] lead_present={checks['gap_lead_present']} "
              f"bullet_mismatches={len(checks['gap_bullet_mismatches'])}")
    if not checks["change_log_passes"]:
        print(f"    [CHANGE LOG MISSING — UNRESOLVED] change_log was empty despite "
              f"processing review_responses.")

    return packet


# render_cover_letter_docx (this ApplicationPacket node) was removed
# 2026-08-06 during the cloud migration's rendering-engine swap
# (docx_renderer.py -> pdf_renderer.py). It was already dead code before
# the swap — confirmed by tracing the real cover-letter call path
# (api/routers/pipeline.py's export endpoints call
# render_cover_letter_prose_docx directly; the live "Run Pipeline"/export
# flow never invoked this full-packet-graph node or its brief-DOCX
# fallback). Kept the module import removal, not the dead code, rather
# than leave a broken import to a module that no longer exists.


def assemble_review_package(packet: ApplicationPacket) -> ApplicationPacket:
    """
    V1: Aggregates all pipeline artifacts into a human-readable review_package.md
        and a machine-readable review_package_metadata.json. Reads existing
        sidecar files and packet state — does not copy, move, or modify artifacts.
        Writes custom_answer_briefs_v1.json if custom questions exist.
        Sets final_output_path in DB to the review_package.md path.
        Does not set submission readiness — always false for V1 artifacts.
    V2: Will include model-written prose artifacts in the readiness checks.
    """
    from pipeline.review_assembler import assemble_review_package as run_assembler
    from pipeline.db import update_final_output_path
    from pathlib import Path

    output_base = Path(__file__).parent.parent / "outputs"

    pkg = run_assembler(
        application_id=packet.application_id,
        company_name=packet.company_name,
        job_title=packet.job_title,
        cover_letter_required=packet.cover_letter_required,
        audit_report=packet.audit_report,
        custom_answers=packet.custom_answers,
        output_base_path=output_base,
        batch_id=packet.batch_id,
        independent_review=packet.independent_review,
    )

    update_final_output_path(
        application_id=packet.application_id,
        path=pkg["review_package_path"],
    )

    overall = pkg.get("overall", {})
    print(f"\n    Review package  : {pkg['review_package_path']}")
    print(f"    Model write ready: {'YES' if overall.get('model_write_ready') else 'NO'}")
    if overall.get("needs_manual_input"):
        print(f"    Manual input needed — see review_package.md for details")
    if overall.get("blockers"):
        print(f"    Blockers: {len(overall['blockers'])}")
    print(f"    Run: python scripts/check_review_package.py --app {packet.application_id}")

    return packet