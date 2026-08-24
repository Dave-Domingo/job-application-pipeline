"""
Pipeline execution router.

Each application can have one active pipeline run at a time. Runs execute
in a background thread and report progress via GET /pipeline/{app_id}/status.
Completed draft JSON is stored in the Draft table; the status endpoint
returns it once the run finishes so the UI can render the preview inline.
"""

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import SessionLocal, get_db
from api.models import Application, Draft, User, OnboardingSession
from pipeline.paths import get_output_folder_name

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])

# In-memory run state: { app_id: { step, status, error, started_at } }
_runs: dict[int, dict] = {}
_runs_lock = threading.Lock()


def _require_onboarding_approved(user: User, db: Session) -> None:
    """
    Stage 4 enforcement (internal design notes (not in this public copy) §5): a
    user who went through self-serve onboarding (Stage 2/3) must be
    reviewed and approved before generating real, submittable documents.

    No OnboardingSession row at all means this account predates or never
    touched self-serve onboarding (confirmed live 2026-07-31: Joe's real
    account has none) — not gated. A row exists from the very first Stage 2
    chat turn (ensure_onboarding_session, called at session creation), so
    "no row" can't mean "started onboarding but not yet tracked."

    Applied only to the three endpoints that produce content a user could
    actually submit to a real employer (resume, cover letter, custom
    answers) — not application intake, not inventory edits.
    """
    session = db.query(OnboardingSession).filter(
        OnboardingSession.user_id == user.id
    ).first()
    if session is not None and session.status != "active":
        raise HTTPException(
            status_code=403,
            detail="Your profile is still pending review before you can generate documents.",
        )

RESUME_STEPS = [
    "parse_jd",
    "fit_score",
    "retrieval",
    "draft_1",
    "draft_2",
    "reconcile",
    "complete",
]


def _set_run(app_id: int, **kwargs):
    with _runs_lock:
        if app_id not in _runs:
            _runs[app_id] = {}
        _runs[app_id].update(kwargs)


def _run_resume_pipeline(app_id: int, application: dict):
    """Full resume pipeline — runs in a background thread."""
    from pipeline.jd_parser import parse_jd
    from pipeline.fit_scorer import score_fit
    from pipeline.retriever import retrieve_source_blocks
    from pipeline.resume_writer import generate_draft_1
    from pipeline.gap_analyzer import analyze_gaps
    from pipeline.draft2_generator import generate_draft_2
    from pipeline.independent_reviewer import run_independent_review
    from pipeline.reconciler import reconcile_draft_3

    app_id_str = str(app_id)
    job_title = application["job_title"]
    company_name = application["company_name"]
    jd_text = application["job_description"] or ""
    user_id = application.get("user_id")

    db = SessionLocal()
    try:
        # Step 1: Parse JD
        _set_run(app_id, step="parse_jd", status="running")
        parsed_jd = parse_jd(job_title, company_name, jd_text, application_id=app_id_str, user_id=user_id)
        parsed_jd_dict = parsed_jd.to_dict()

        # If the user has manually set a role_family override on the application row,
        # it takes precedence over the parser's classification. "other" is
        # excluded from this check (found 2026-08-08): it's not a genuine
        # user choice most of the time — jd_intake_extractor.py writes it as
        # its own low-confidence fallback onto this same column, and this
        # check couldn't tell that apart from a real override. The result:
        # once intake ever stored "other" here, the real classifier below
        # was permanently locked out for every future run of this
        # application, even though it might now classify correctly (e.g.
        # after anchor keywords are broadened). Treating "other" as "no
        # override" lets the classifier run instead — at worst it also
        # lands on "other", same as today; at best it finds a real family.
        role_family_override = application.get("role_family_override")
        if role_family_override and role_family_override != "other":
            parsed_jd_dict["role_family"] = role_family_override

        # Sync the resolved role_family back onto the Application row —
        # found 2026-08-08 this never happened anywhere, so the row stayed
        # frozen at whatever intake guessed, forever, regardless of what
        # this real classification run determined. Anything reading
        # app.role_family directly later (e.g. the cover-letter pipeline,
        # which doesn't re-classify) would otherwise never see the
        # corrected value.
        _app_row_for_role_family = db.query(Application).filter(Application.id == app_id).first()
        if _app_row_for_role_family:
            _app_row_for_role_family.role_family = parsed_jd_dict.get("role_family")
            db.commit()

        # Step 2: Fit score
        _set_run(app_id, step="fit_score", status="running")
        fit_scores = score_fit(
            {**parsed_jd_dict, "job_title": job_title, "company_name": company_name},
            salary_min=application.get("salary_min"),
            salary_max=application.get("salary_max"),
            cover_letter_required=application.get("cover_letter_required", False),
            application_id=app_id_str,
            user_id=user_id,
        ).to_dict()

        # Step 3: Retrieval
        _set_run(app_id, step="retrieval", status="running")
        cover_letter_required = application.get("cover_letter_required", False)
        retrieval_pkg = retrieve_source_blocks(
            parsed_jd_dict, fit_scores, cover_letter_required=cover_letter_required,
            user_id=user_id,
        )
        retrieval_dict = retrieval_pkg.to_dict()

        # Step 4: Draft 1
        _set_run(app_id, step="draft_1", status="running")
        draft1 = generate_draft_1(
            parsed_jd_dict,
            retrieval_dict,
            job_title,
            company_name,
            salary_min=application.get("salary_min"),
            salary_max=application.get("salary_max"),
            user_id=user_id,
        )
        draft1_dict = draft1.to_dict()

        # Generate profile (separate model call — same pattern as nodes.py)
        try:
            from pipeline.profile_generator import generate_profile
            profile_result = generate_profile(draft1_dict.get("profile_inputs", {}), application_id=app_id_str)
            draft1_dict["profile"] = profile_result["profile"]
            draft1_dict["profile_status"] = profile_result["profile_status"]
            draft1_dict["profile_word_count"] = profile_result["profile_word_count"]
            draft1_dict["profile_over_budget"] = profile_result["profile_over_budget"]
        except Exception as _pe:
            print(f"[pipeline] Profile generation failed: {_pe} — leaving placeholder.")

        # Step 5: Gap analysis + Draft 2
        _set_run(app_id, step="draft_2", status="running")
        from pipeline.gap_analyzer import analyze_gaps, compare_gap_reports

        # Regression protection (internal design notes (not in this public copy), Section 3A) —
        # fetch the previous resume draft's gap report, if one exists, *before*
        # this run's new Draft row is added below, so the comparison is against
        # what the user actually saw last time, not this run's own result.
        _prev_draft = _get_latest_draft(db, app_id, "resume")
        _prev_gap_dict = None
        if _prev_draft:
            try:
                _prev_gap_dict = json.loads(_prev_draft.draft_json).get("gap_report")
            except Exception:
                _prev_gap_dict = None

        gap_report = analyze_gaps(parsed_jd_dict, draft1_dict, fit_scores, user_id=user_id)
        gap_dict = gap_report.to_dict()
        regression_warnings = compare_gap_reports(_prev_gap_dict, gap_dict)

        draft2 = generate_draft_2(
            draft1_dict, gap_dict, app_id_str, job_title, company_name, parsed_jd_dict,
            db_session=db, user_id=user_id,
        )
        draft2_dict = draft2.to_dict()

        # Step 6: Independent review + Reconcile → Draft 3
        _set_run(app_id, step="reconcile", status="running")
        review = run_independent_review(draft2_dict, parsed_jd_dict, gap_dict, app_id_str, db_session=db, user_id=user_id)
        review_dict = review.to_dict()

        draft3 = reconcile_draft_3(
            draft2_dict, review_dict, parsed_jd_dict, gap_dict,
            app_id_str, company_name, job_title,
            user_id=user_id,
        )
        draft3_dict = draft3.to_dict()

        # Step 7: Trim render — page-fit loop so UI shows exactly what will be exported
        _set_run(app_id, step="complete", status="running")
        _pkt = None
        try:
            from pipeline.packet import ApplicationPacket as _Packet
            from pipeline.nodes import render_resume_pdf as _trim_render
            _pkt = _Packet(
                job_id=app_id_str, application_id=app_id_str,
                company_name=company_name, job_title=job_title,
                job_description="", job_url="", source="manual",
                role_family=application.get("role_family"),
                user_id=user_id,
                format_preset_override=application.get("format_preset_override"),
            )
            _pkt.resume_draft_3 = draft3_dict
            # Pass retrieval scores directly so the trim loop doesn't need the legacy DB
            _pkt.cached_retrieval_scores = {
                b["block_id"]: b.get("adjusted_score", 0.0) or 0.0
                for b in retrieval_dict.get("selected_resume_blocks", [])
            }
            _pkt = _trim_render(_pkt)
            draft3_dict = _pkt.resume_draft_3  # now contains trimmed bullets
        except Exception as _trim_err:
            print(f"[pipeline] Warning: trim render failed, storing untrimmed draft3: {_trim_err}")

        # Store result in DB — user-facing "Draft 1" = pipeline Draft 3.
        # Always a new versioned row, not an overwrite-in-place — found
        # 2026-07-28 that this used to upsert into a single draft_version=1
        # row regardless of how many times the pipeline re-ran, discarding
        # prior content even though the file layer (pdf_renderer.py)
        # already accumulates real numbered files on disk. See
        # internal design notes (not in this public copy).
        payload = {
            "draft3": draft3_dict,
            "parsed_jd": parsed_jd_dict,
            "fit_scores": fit_scores,
            "gap_report": gap_dict,
            # Regression protection (internal design notes (not in this public copy), Section 3A) —
            # requirements that were covered in the previous draft and aren't now.
            # Warn-but-allow: this never blocks the save, just gives the frontend
            # something to surface. [] if there was no previous draft or nothing
            # regressed.
            "regression_warnings": regression_warnings,
            # Carried forward so plan_cover_letter() (pipeline/nodes.py) can
            # actually find a retrieval package later — it reads
            # parsed_requirements["retrieval"], but nothing wrote that key
            # here before 2026-07-27, so any live multi-step run (resume
            # generated now, cover letter planned later) always hit
            # "no retrieval package available yet" downstream. See
            # internal design notes (not in this public copy).
            "retrieval": retrieval_dict,
        }

        db.add(Draft(
            application_id=app_id,
            draft_type="resume",
            draft_version=_next_draft_version(db, app_id, "resume"),
            draft_json=json.dumps(payload),
            # The trim-render step (pipeline/nodes.py) already wrote a
            # real, versioned docx to disk — correlate this DB row with
            # the exact file it corresponds to, instead of leaving
            # Draft.file_path unused (it was defined in the schema but
            # never actually populated anywhere).
            file_path=(getattr(_pkt, "final_resume", None) or {}).get("file_path"),
        ))
        db.commit()

        _set_run(app_id, step="complete", status="complete")

    except Exception as e:
        _set_run(app_id, step="error", status="error", error=str(e))
    finally:
        db.close()


@router.post("/{app_id}/run")
def start_pipeline(
    app_id: int,
    format_preset_override: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if not app.job_description:
        raise HTTPException(status_code=400, detail="No job description on this application")
    _require_onboarding_approved(user, db)

    with _runs_lock:
        run = _runs.get(app_id, {})
        if run.get("status") == "running":
            return {"status": "already_running", "step": run.get("step")}

    _set_run(app_id, step="parse_jd", status="running", error=None,
             started_at=datetime.now(timezone.utc).isoformat())

    application = {
        "job_title": app.job_title,
        "company_name": app.company_name,
        "job_description": app.job_description,
        "salary_min": app.salary_min,
        "salary_max": app.salary_max,
        "cover_letter_required": app.cover_letter_required,
        "role_family_override": app.role_family,
        "user_id": user.username,
        "format_preset_override": format_preset_override,
    }

    thread = threading.Thread(
        target=_run_resume_pipeline, args=(app_id, application), daemon=True
    )
    thread.start()

    return {"status": "started", "step": "parse_jd"}


@router.get("/{app_id}/status")
def get_status(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    with _runs_lock:
        run = dict(_runs.get(app_id, {}))

    # If no in-memory run, check DB — a draft means a previous run completed
    if not run:
        d = _get_latest_draft(db, app_id, "resume")
        if d:
            return {
                "step": "complete",
                "status": "complete",
                "error": None,
                "started_at": None,
                "draft": json.loads(d.draft_json),
            }
        return {"step": None, "status": "idle", "error": None, "started_at": None, "draft": None}

    draft = None
    if run.get("status") == "complete":
        d = _get_latest_draft(db, app_id, "resume")
        if d:
            draft = json.loads(d.draft_json)

    return {
        "step": run.get("step"),
        "status": run.get("status", "idle"),
        "error": run.get("error"),
        "started_at": run.get("started_at"),
        "draft": draft,
    }


@router.get("/{app_id}/draft")
def get_draft(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        raise HTTPException(status_code=404, detail="No draft yet")

    return json.loads(d.draft_json)


@router.get("/{app_id}/skills-scoring")
def get_skills_scoring(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Visibility panel (internal design notes (not in this public copy), Section 3H) —
    real per-JD skill scoring. Corrects a real gap in what M2 originally
    shipped: score_skill_relevance() (pipeline/resume_writer.py) is the
    actual mechanism deciding which skills make a given resume's top 8 —
    three signals (JD tag overlap, a gap-fill boost/penalty against what
    the bullets already cover, and a role-family baseline floor) — but
    the Skills tab only ever showed static evidence_level/active status,
    telling the user nothing about why a skill did or didn't make THIS
    specific draft. Same underlying question the bullets side of this
    panel already answers; this closes the equivalent gap for skills.

    Deterministic and free to recompute — score_skill_relevance() makes
    no model call — so this reconstructs fresh from the latest saved
    draft rather than needing a new persistence path, same reasoning
    that made the bullets side of H simpler than first assumed.
    """
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        return {"skills": []}

    draft = json.loads(d.draft_json)
    parsed_jd = draft.get("parsed_jd", {}) or {}
    draft1 = (
        draft.get("draft3", {}).get("draft2_content", {}).get("draft1_content", {})
    )
    selected_bullets_text = " ".join(
        b.get("full_bullet", "")
        for section in draft1.get("experience_sections", [])
        for b in section.get("bullets", [])
    )

    from pipeline.config_loader import load_all_configs
    from pipeline.resume_writer import score_skill_relevance, FORMAT_CONTRACT

    raw_pool = load_all_configs(user_id=user.username)["skills_pool"].get("skills", [])
    pool = [s for s in raw_pool if s.get("active", True) and s.get("resume_safe", True)]

    scored = [
        {
            "display_phrase": s.get("display_phrase", ""),
            "score": round(
                score_skill_relevance(
                    s,
                    parsed_jd.get("keywords", []),
                    parsed_jd.get("responsibilities", []),
                    selected_bullets_text,
                    parsed_jd.get("role_family"),
                ),
                3,
            ),
        }
        for s in pool
    ]
    # Stable sort — same reasoning as build_skills_section's own sort:
    # reproducible results across calls with identical inputs, not
    # whatever order an unstable sort happens to produce on ties.
    scored.sort(key=lambda item: item["score"], reverse=True)

    cutoff = FORMAT_CONTRACT["skills_max_groups"]
    for i, item in enumerate(scored):
        item["included"] = i < cutoff

    return {"skills": scored}


class BulletEdit(BaseModel):
    section_index: int
    bullet_index: int
    full_bullet: str


@router.patch("/{app_id}/draft/bullet")
def edit_bullet(
    app_id: int,
    body: BulletEdit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        raise HTTPException(status_code=404, detail="No draft yet")

    payload = json.loads(d.draft_json)
    draft1 = payload["draft3"]["draft2_content"]["draft1_content"]
    sections = draft1.get("experience_sections", [])

    if body.section_index >= len(sections):
        raise HTTPException(status_code=400, detail="Invalid section index")
    bullets = sections[body.section_index].get("bullets", [])
    if body.bullet_index >= len(bullets):
        raise HTTPException(status_code=400, detail="Invalid bullet index")

    bullets[body.bullet_index]["full_bullet"] = body.full_bullet
    d.draft_json = json.dumps(payload)
    db.commit()

    return {"ok": True}


class BulletSwap(BaseModel):
    section_index: int
    bullet_index: int
    source_block_id: str


@router.patch("/{app_id}/draft/bullet/swap")
def swap_bullet(
    app_id: int,
    body: BulletSwap,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Drag-and-drop bullet swap (internal design notes (not in this public copy),
    Section J follow-up, 2026-08-13). Applies immediately, same
    in-place-mutation pattern edit_bullet above already uses: this edits
    the *current* draft only, not the underlying scoring/bullet data, and
    is expected to be overwritten by a future Regenerate — exactly like a
    manual bullet-text edit already is today. No confirmation step
    (Joe, 2026-08-13): "apply immediately, they can always swap it back."

    Reuses build_bullet_draft() for the actual construction — correct
    word/char counts, label splitting, forbidden-tool/em-dash checks —
    rather than a hand-rolled copy of the source block's cached
    title/text, which would drift from what a real generation run
    produces.
    """
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        raise HTTPException(status_code=404, detail="No draft yet")

    payload = json.loads(d.draft_json)
    draft1 = payload["draft3"]["draft2_content"]["draft1_content"]
    sections = draft1.get("experience_sections", [])

    if body.section_index >= len(sections):
        raise HTTPException(status_code=400, detail="Invalid section index")
    bullets = sections[body.section_index].get("bullets", [])
    if body.bullet_index >= len(bullets):
        raise HTTPException(status_code=400, detail="Invalid bullet index")

    # Source must be a real candidate already scored for this application —
    # not an arbitrary bullet id — found in the saved retrieval package
    # (included, near-miss, or otherwise excluded; any of the three are
    # legitimate drag sources per the visibility panel).
    retrieval = payload.get("retrieval", {}) or {}
    all_blocks = (
        retrieval.get("selected_resume_blocks", [])
        + retrieval.get("alternate_blocks", [])
        + retrieval.get("near_misses", [])
    )
    source_block = next(
        (b for b in all_blocks if b.get("block_id") == body.source_block_id), None
    )
    if not source_block:
        raise HTTPException(
            status_code=400,
            detail="Source block not found in this application's scoring data",
        )

    from pipeline.config_loader import load_all_configs
    from pipeline.resume_writer import build_bullet_draft

    forbidden_config = load_all_configs(user_id=user.username)["forbidden_claims"]
    forbidden_tools = [e["tool"] for e in forbidden_config.get("forbidden_tools", [])]
    forbidden_phrases = forbidden_config.get("forbidden_phrases", {}).get("generic_filler", [])

    violations: list = []
    new_bullet = build_bullet_draft(
        source_block, forbidden_tools, forbidden_phrases, violations, user_id=user.username,
    )

    bullets[body.bullet_index] = new_bullet.to_dict()
    d.draft_json = json.dumps(payload)
    db.commit()

    return {"ok": True, "bullet": new_bullet.to_dict(), "violations": violations}


class SkillSwap(BaseModel):
    skill_index: int
    new_display_phrase: str


@router.patch("/{app_id}/draft/skill/swap")
def swap_skill(
    app_id: int,
    body: SkillSwap,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Drag-and-drop skill swap — same reasoning as swap_bullet above, simpler:
    skills are a flat list of display phrases on the draft (confirmed
    against ResumeDraft.skills: list[str] in resume_writer.py), not slot
    objects, so this is a direct list replacement.
    """
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        raise HTTPException(status_code=404, detail="No draft yet")

    payload = json.loads(d.draft_json)
    draft1 = payload["draft3"]["draft2_content"]["draft1_content"]
    skills = draft1.get("skills", [])

    if body.skill_index >= len(skills):
        raise HTTPException(status_code=400, detail="Invalid skill index")

    # Same ownership check as swap_bullet — the dragged phrase must be a
    # real, active/resume_safe skill in this user's own pool, not an
    # arbitrary string.
    from pipeline.config_loader import load_all_configs

    pool = load_all_configs(user_id=user.username)["skills_pool"].get("skills", [])
    valid_phrases = {
        s.get("display_phrase")
        for s in pool
        if s.get("active", True) and s.get("resume_safe", True)
    }
    if body.new_display_phrase not in valid_phrases:
        raise HTTPException(
            status_code=400, detail="Not a valid, resume-eligible skill for this user"
        )

    skills[body.skill_index] = body.new_display_phrase
    d.draft_json = json.dumps(payload)
    db.commit()

    return {"ok": True}


class GapDismiss(BaseModel):
    requirement: str


@router.post("/{app_id}/gaps/dismiss")
def dismiss_gap(
    app_id: int,
    body: GapDismiss,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Marks a gap 'not applicable' for this one application — display-only,
    no inventory write. The gap-response "add evidence" path itself now
    routes through the real 2A-gap-seeded flow (api/routers/profile.py's
    /facts, /skills, /bullets draft-and-accept endpoints), not a bare
    single-shot write here — this dismiss action stays separate and
    unchanged."""
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    dismissed = json.loads(app.dismissed_gap_requirements) if app.dismissed_gap_requirements else []
    if body.requirement not in dismissed:
        dismissed.append(body.requirement)
    app.dismissed_gap_requirements = json.dumps(dismissed)
    db.commit()

    return {"success": True, "dismissed_gap_requirements": dismissed}


_UNSAFE_CHARS = str.maketrans({c: "" for c in r'\/:*?"<>|'})


def _next_draft_version(db: Session, app_id: int, draft_type: str) -> int:
    """Next version number for this application's draft_type — 1 if none exist yet."""
    current_max = (
        db.query(Draft.draft_version)
        .filter(Draft.application_id == app_id, Draft.draft_type == draft_type)
        .order_by(Draft.draft_version.desc())
        .first()
    )
    return (current_max[0] + 1) if current_max else 1


def _get_latest_draft(db: Session, app_id: int, draft_type: str) -> Draft | None:
    """Most recent version of this application's draft_type, or None if none exist yet."""
    return (
        db.query(Draft)
        .filter(Draft.application_id == app_id, Draft.draft_type == draft_type)
        .order_by(Draft.draft_version.desc())
        .first()
    )


def _render_resume_pdf(draft3_dict: dict, app_id: int, db_app, user_id: str, style_preset: str | None = None) -> Path:
    """Render already-trimmed draft3 straight to PDF. Trim loop runs at
    pipeline time, not here. No DOCX intermediate step (2026-08-06 cloud
    migration — pipeline/pdf_renderer.py renders HTML/CSS -> PDF directly
    via WeasyPrint, no Word/docx2pdf dependency)."""
    from pipeline.pdf_renderer import render_resume_pdf
    from pipeline.pdf_renderer import resolve_effective_style_name
    from pipeline.resume_styles import resolve_style_preset

    folder = get_output_folder_name(user_id, db_app.company_name, db_app.job_title)
    meta = render_resume_pdf(draft3_dict, folder, db_app.company_name, db_app.job_title, user_id=user_id, style_preset=style_preset)

    # Same repeated-banner treatment the pipeline-run trim loop applies
    # (pipeline/nodes.py) — export re-renders already-trimmed content
    # independently, so without this an Export-PDF click could produce a
    # 2-page result inconsistent with what the original pipeline run made.
    resolved_style = resolve_style_preset(resolve_effective_style_name(user_id, style_preset))
    if meta.page_count > 1 and resolved_style.page_target > 1:
        meta = render_resume_pdf(
            draft3_dict, folder, db_app.company_name, db_app.job_title,
            user_id=user_id, style_preset=style_preset,
            force_education_page_break=True,
        )

    pdf_path = Path(meta.file_path)
    if not pdf_path.exists():
        raise HTTPException(status_code=500, detail="Render failed — file not found")
    return pdf_path


# Note: the old DOCX-only "/export" endpoint was removed 2026-08-06 — it
# was already dead code (confirmed: frontend/src/pages/Applications.tsx
# only ever calls /export/pdf, never this one) and DOCX as a format is
# dropped entirely by the rendering-engine migration.
@router.post("/{app_id}/export/pdf")
def export_resume_pdf(
    app_id: int,
    format_preset_override: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from fastapi.responses import FileResponse

    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "resume")
    if not d:
        raise HTTPException(status_code=404, detail="No draft yet — run the pipeline first")

    payload = json.loads(d.draft_json)
    pdf_path = _render_resume_pdf(payload["draft3"], app_id, app, user.username, style_preset=format_preset_override)

    if not app.output_folder:
        app.output_folder = str(pdf_path.parent)
    d.file_path = str(pdf_path)
    db.commit()

    filename = f"{app.company_name} - {app.job_title} - Resume.pdf".translate(_UNSAFE_CHARS)
    return FileResponse(path=str(pdf_path), media_type="application/pdf", filename=filename)


# ── Custom questions ─────────────────────────────────────────────────────────

class QuestionsUpdate(BaseModel):
    # Accepts either plain strings or {question, answer} dicts
    questions: list


@router.get("/{app_id}/questions")
def get_questions(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    raw = app.custom_questions
    questions = json.loads(raw) if raw else []
    return {"questions": questions}


@router.put("/{app_id}/questions")
def set_questions(
    app_id: int,
    body: QuestionsUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    app.custom_questions = json.dumps(body.questions)
    db.commit()
    return {"questions": body.questions}


_cq_runs: dict[int, dict] = {}
_cq_runs_lock = threading.Lock()


def _run_custom_answers(app_id: int, application: dict, questions: list[str], user_id: str):
    from pipeline.packet import ApplicationPacket
    from pipeline.nodes import generate_custom_answer_briefs, write_custom_answers

    db = SessionLocal()
    try:
        with _cq_runs_lock:
            _cq_runs[app_id] = {"status": "running", "error": None}

        packet = ApplicationPacket(
            job_id=str(app_id),
            application_id=str(app_id),
            company_name=application["company_name"],
            job_title=application["job_title"],
            job_description=application["job_description"] or "",
            job_url="",
            source="manual",
            role_family=application.get("role_family"),
            custom_questions=questions,
            user_id=user_id,
        )

        # Attach parsed JD if resume was already run
        resume_draft = _get_latest_draft(db, app_id, "resume")
        if resume_draft:
            payload = json.loads(resume_draft.draft_json)
            packet.parsed_requirements = payload.get("parsed_jd", {}).get("requirements")

        packet = generate_custom_answer_briefs(packet)
        packet = write_custom_answers(packet)

        # Merge answers back into the questions list as {question, answer} dicts
        answered = []
        for i, q in enumerate(questions):
            answer = ""
            if i < len(packet.custom_answers):
                brief = packet.custom_answers[i]
                answer = brief.get("final_answer") or brief.get("answer_draft") or ""
            answered.append({"question": q, "answer": answer})

        app_row = db.query(Application).filter(Application.id == app_id).first()
        if app_row:
            app_row.custom_questions = json.dumps(answered)
            db.commit()

        with _cq_runs_lock:
            _cq_runs[app_id] = {"status": "complete", "error": None, "answers": answered}

    except Exception as e:
        with _cq_runs_lock:
            _cq_runs[app_id] = {"status": "error", "error": str(e)}
    finally:
        db.close()


@router.post("/{app_id}/questions/generate")
def generate_answers(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    _require_onboarding_approved(user, db)

    raw = app.custom_questions
    if not raw:
        raise HTTPException(status_code=400, detail="No questions saved yet")

    items = json.loads(raw)
    # Accept both plain strings and {question, answer} dicts
    questions = [q if isinstance(q, str) else q.get("question", "") for q in items]
    questions = [q for q in questions if q.strip()]
    if not questions:
        raise HTTPException(status_code=400, detail="No questions to answer")

    with _cq_runs_lock:
        if _cq_runs.get(app_id, {}).get("status") == "running":
            return {"status": "already_running"}

    application = {
        "company_name": app.company_name,
        "job_title": app.job_title,
        "job_description": app.job_description,
        "role_family": app.role_family,
    }

    thread = threading.Thread(
        target=_run_custom_answers,
        args=(app_id, application, questions, user.username),
        daemon=True,
    )
    thread.start()
    return {"status": "started"}


@router.get("/{app_id}/questions/status")
def get_answers_status(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    with _cq_runs_lock:
        run = dict(_cq_runs.get(app_id, {}))

    # If complete, return current stored questions (may include answers)
    if run.get("status") == "complete" or not run:
        raw = app.custom_questions
        items = json.loads(raw) if raw else []
        return {"status": run.get("status", "idle"), "error": None, "items": items}

    return {"status": run.get("status", "idle"), "error": run.get("error"), "items": []}


# ── Cover letter ─────────────────────────────────────────────────────────────

# Separate run-state for cover letter so it doesn't clobber resume status
_cl_runs: dict[int, dict] = {}
_cl_runs_lock = threading.Lock()

CL_STEPS = ["research_signal", "route_branch", "build_brief", "plan", "generate", "complete"]
CL_STEP_LABELS = {
    "research_signal": "Researching company signal",
    "route_branch": "Routing branch",
    "build_brief": "Building brief",
    "plan": "Planning",
    "generate": "Writing letter",
    "complete": "Complete",
}


def _set_cl_run(app_id: int, **kwargs):
    with _cl_runs_lock:
        if app_id not in _cl_runs:
            _cl_runs[app_id] = {}
        _cl_runs[app_id].update(kwargs)


def _run_cover_letter_pipeline(app_id: int, application: dict, cl_inputs: dict):
    from pipeline.packet import ApplicationPacket
    from pipeline.paths import PIPELINE_DEFAULT_USER
    from pipeline.nodes import (
        route_branch,
        generate_cover_letter_brief,
        plan_cover_letter,
        validate_cover_letter_plan,
        generate_cover_letter,
        research_company_signal,
    )

    db = SessionLocal()
    try:
        packet = ApplicationPacket(
            job_id=str(app_id),
            application_id=str(app_id),
            company_name=application["company_name"],
            job_title=application["job_title"],
            job_description=application["job_description"] or "",
            job_url="",
            source="manual",
            cover_letter_required=True,
            cover_letter_type=cl_inputs.get("cover_letter_type", "standard"),
            branch_override=cl_inputs.get("branch_override", "auto"),
            role_family=application.get("role_family"),
            fit_score=application.get("fit_score"),
            fit_category=application.get("fit_category"),
            user_id=cl_inputs.get("user_id", PIPELINE_DEFAULT_USER),
            # Stage 3 sample-generation override (internal design notes (not in this public copy)
            # §5, §7) — an in-progress schematic-building session's draft
            # schematic text, not yet written to disk. None for every real
            # application run (the normal case); reads from disk as usual.
            schematic_override_text=cl_inputs.get("schematic_override_text"),
            # Same Stage 3 in-progress-session duality as schematic_override_text
            # above — None for every real (non-preview) application run, which
            # falls back to generate_cover_letter's own disk read of the
            # promoted schematic's companion config file.
            schematic_word_count_ceiling=cl_inputs.get("schematic_word_count_ceiling"),
        )

        # Pre-load existing signal from DB so research_company_signal skips the web search
        # if we already have a good signal, and so assemble_ai_letter can use it regardless
        packet.company_signal_type = application.get("company_signal_type")
        packet.company_signal_text = application.get("company_signal_text")
        packet.company_signal_source = application.get("company_signal_source")

        _set_cl_run(app_id, step="research_signal", status="running")
        try:
            packet = research_company_signal(packet)
            if getattr(packet, "company_signal_warning", None):
                _set_cl_run(app_id, warning=packet.company_signal_warning)
            if packet.company_signal_text:
                app_row = db.query(Application).filter(Application.id == app_id).first()
                if app_row and not app_row.company_signal_text:
                    app_row.company_signal_type = packet.company_signal_type
                    app_row.company_signal_text = packet.company_signal_text
                    app_row.company_signal_source = packet.company_signal_source
                    db.commit()
        except Exception as research_err:
            _set_cl_run(app_id, warning=f"Company signal research encountered an unexpected error: {research_err}")

        # Attach parsed JD and fit scores from resume draft if available
        resume_draft = _get_latest_draft(db, app_id, "resume")
        if resume_draft:
            payload = json.loads(resume_draft.draft_json)
            # Full parsed_jd dict, not just its "requirements" sub-key —
            # plan_cover_letter() (pipeline/nodes.py) reads
            # parsed_requirements["retrieval"], which the old narrower
            # assignment had no room for, so any live multi-step run
            # (resume generated now, cover letter planned later) always
            # hit "no retrieval package available yet." See
            # internal design notes (not in this public copy), 2026-07-27. Anything that
            # previously read packet.parsed_requirements["requirements"]
            # still works the same way against this fuller dict.
            packet.parsed_requirements = {
                **payload.get("parsed_jd", {}),
                "retrieval": payload.get("retrieval", {}),
            }
            packet.fit_score = payload.get("fit_scores", {}).get("fit_score")
            packet.fit_category = payload.get("fit_scores", {}).get("fit_category")
            packet.selected_resume_blocks = []

        _set_cl_run(app_id, step="route_branch", status="running")
        packet = route_branch(packet)

        _set_cl_run(app_id, step="build_brief", status="running")
        packet = generate_cover_letter_brief(packet, db_session=db)

        _set_cl_run(app_id, step="plan", status="running")
        packet = plan_cover_letter(packet, db_session=db)
        packet = validate_cover_letter_plan(packet)

        _set_cl_run(app_id, step="generate", status="running")
        packet = generate_cover_letter(packet, db_session=db)

        # Extract letter text
        letter_text = None
        if packet.final_cover_letter:
            # Found live (2026-07-31, the second user 2.0 real-content test): the
            # real key generate_cover_letter() actually writes is
            # "cover_letter_draft" (pipeline/cover_letter_validation.py's
            # run_with_regeneration_gate default required_result_key,
            # confirmed by reading it directly — also the exact key
            # render_resume_docx/other real callers already read, e.g.
            # nodes.py:1489). None of cover_letter_text/letter_text/text
            # was ever the real key — every self-serve cover-letter
            # generation through this endpoint silently saved
            # letter_text=None despite the pipeline succeeding
            # internally, confirmed by reading the real Draft row after a
            # real run that passed all deterministic checks. The other
            # three are kept as a defensive fallback only, not because
            # any real path is known to use them.
            letter_text = (
                packet.final_cover_letter.get("cover_letter_draft")
                or packet.final_cover_letter.get("cover_letter_text")
                or packet.final_cover_letter.get("letter_text")
                or packet.final_cover_letter.get("text")
            )
        if not letter_text and packet.assembled_letter:
            letter_text = packet.assembled_letter

        # Research salutation
        _app_for_sal = db.query(Application).filter(Application.id == app_id).first()
        from pipeline.company_research import derive_team_label as _derive_team_label
        _team_label_fallback = _derive_team_label(_app_for_sal.job_title) if _app_for_sal else ""
        _company_fallback = _app_for_sal.company_name if _app_for_sal else "the"
        _team_phrase_fallback = (
            f"{_company_fallback} {_team_label_fallback} Team"
            if _team_label_fallback
            else f"{_company_fallback} Hiring Team"
        )
        salutation = f"Dear {_team_phrase_fallback},"
        salutation_requires_review = True
        try:
            from pipeline.company_research import research_hiring_contact, build_salutation
            _contact = research_hiring_contact(
                company_name=_app_for_sal.company_name,
                job_title=_app_for_sal.job_title,
                jd_text=_app_for_sal.job_description or "",
                application_id=app_id_str,
            )
            _sal = build_salutation(_contact, _app_for_sal.company_name, _team_label_fallback)
            salutation = _sal["salutation"]
            salutation_requires_review = _sal.get("requires_review", True)
        except Exception as _se:
            _set_cl_run(app_id, warning=f"Could not find a named hiring contact — defaulting to team address. ({type(_se).__name__})")

        payload = {
            "letter_text": letter_text,
            "salutation": salutation,
            "salutation_requires_review": salutation_requires_review,
            "branch_name": packet.persona_group,  # JSON key kept stable for the frontend; source renamed internally (persona_group)
            "cover_letter_plan": packet.cover_letter_plan,
            "generation_status": packet.generation_status,
        }

        # Always a new versioned row, not an overwrite-in-place — same fix
        # as the resume write site above. file_path stays unset here; the
        # cover letter isn't rendered to a file until export is requested
        # (unlike the resume, which renders eagerly via the trim loop) —
        # the export endpoints below set it once a real file exists.
        db.add(Draft(
            application_id=app_id,
            draft_type="cover_letter",
            draft_version=_next_draft_version(db, app_id, "cover_letter"),
            draft_json=json.dumps(payload),
            # Tags Stage 3 schematic-calibration passes so they're
            # filterable out of a user's real draft-version history by
            # default (internal design notes (not in this public copy) §4.1).
            # None for every real application run — the normal case.
            purpose=cl_inputs.get("draft_purpose"),
        ))
        db.commit()

        _set_cl_run(app_id, step="complete", status="complete")

    except Exception as e:
        _set_cl_run(app_id, step="error", status="error", error=str(e))
    finally:
        db.close()


class CoverLetterRunRequest(BaseModel):
    cover_letter_type: str = "standard"
    company_signal_type: Optional[str] = None
    company_signal_text: Optional[str] = None
    company_signal_source: Optional[str] = None
    branch_override: str = "auto"


@router.post("/{app_id}/cover-letter/run")
def start_cover_letter(
    app_id: int,
    body: CoverLetterRunRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    _require_onboarding_approved(user, db)

    with _cl_runs_lock:
        run = _cl_runs.get(app_id, {})
        if run.get("status") == "running":
            return {"status": "already_running", "step": run.get("step")}

    _set_cl_run(app_id, step="route_branch", status="running", error=None,
                started_at=datetime.now(timezone.utc).isoformat())

    application = {
        "company_name": app.company_name,
        "job_title": app.job_title,
        "job_description": app.job_description,
        "role_family": app.role_family,
        "fit_score": None,
        "fit_category": None,
        "company_signal_type": app.company_signal_type,
        "company_signal_text": app.company_signal_text,
        "company_signal_source": app.company_signal_source,
    }
    cl_inputs = {**body.model_dump(), "user_id": user.username}

    thread = threading.Thread(
        target=_run_cover_letter_pipeline,
        args=(app_id, application, cl_inputs),
        daemon=True,
    )
    thread.start()
    return {"status": "started"}


@router.get("/{app_id}/cover-letter/status")
def get_cl_status(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    with _cl_runs_lock:
        run = dict(_cl_runs.get(app_id, {}))

    if not run:
        d = _get_latest_draft(db, app_id, "cover_letter")
        if d:
            return {
                "step": "complete",
                "status": "complete",
                "error": None,
                "warning": None,
                "draft": json.loads(d.draft_json),
            }
        return {"step": None, "status": "idle", "error": None, "warning": None, "draft": None}

    draft = None
    if run.get("status") == "complete":
        d = _get_latest_draft(db, app_id, "cover_letter")
        if d:
            draft = json.loads(d.draft_json)

    return {
        "step": run.get("step"),
        "status": run.get("status", "idle"),
        "error": run.get("error"),
        "warning": run.get("warning"),
        "draft": draft,
    }


class CLTextEdit(BaseModel):
    letter_text: str
    salutation: Optional[str] = None


@router.patch("/{app_id}/cover-letter/edit")
def edit_cover_letter(
    app_id: int,
    body: CLTextEdit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "cover_letter")
    if not d:
        raise HTTPException(status_code=404, detail="No cover letter draft yet")

    payload = json.loads(d.draft_json)
    payload["letter_text"] = body.letter_text
    if body.salutation is not None:
        payload["salutation"] = body.salutation
    d.draft_json = json.dumps(payload)
    db.commit()
    return {"ok": True}


# Note: the old DOCX-only "/cover-letter/export" endpoint was removed
# 2026-08-06 — dead code (frontend/src/pages/Applications.tsx only ever
# calls /cover-letter/export/pdf) and DOCX as a format is dropped entirely
# by the rendering-engine migration.
@router.post("/{app_id}/cover-letter/export/pdf")
def export_cover_letter_pdf(
    app_id: int,
    format_preset_override: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from fastapi.responses import FileResponse
    from pipeline.pdf_renderer import render_cover_letter_pdf
    from pipeline.paths import BASE_DIR
    OUTPUTS_DIR = BASE_DIR / "outputs"

    app = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    d = _get_latest_draft(db, app_id, "cover_letter")
    if not d:
        raise HTTPException(status_code=404, detail="No cover letter draft yet")

    payload = json.loads(d.draft_json)
    meta = render_cover_letter_pdf(
        cover_letter_dict={"letter_text": payload.get("letter_text", ""), "salutation": payload.get("salutation")},
        application_id=get_output_folder_name(user.username, app.company_name, app.job_title),
        company_name=app.company_name,
        job_title=app.job_title,
        output_base_path=OUTPUTS_DIR,
        user_id=user.username,
        style_preset=format_preset_override,
    )
    pdf_path = Path(meta.get("file_path", ""))
    if not pdf_path.exists():
        raise HTTPException(status_code=500, detail="Render failed — PDF not found")

    if not app.output_folder:
        app.output_folder = str(pdf_path.parent)
    d.file_path = str(pdf_path)
    db.commit()

    filename = f"{app.company_name} - {app.job_title} - Cover Letter.pdf".translate(_UNSAFE_CHARS)
    return FileResponse(path=str(pdf_path), media_type="application/pdf", filename=filename)
