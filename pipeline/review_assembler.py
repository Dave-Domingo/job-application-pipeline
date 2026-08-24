# pipeline/review_assembler.py
# Milestone 20: Review package assembler.
# Aggregates all pipeline artifacts for one application into a human-readable
# review_package.md and a machine-readable review_package_metadata.json.
#
# Does not copy, move, zip, or submit anything.
# Does not fix missing inputs.
# Does not set submission readiness — that is always false for V1 artifacts.
#
# Outputs:
#   outputs/{application_id}/review_package.md           — human review
#   outputs/{application_id}/review_package_metadata.json — machine-readable
#   outputs/{application_id}/custom_answer_briefs_v1.json — if custom questions exist

import json
from dataclasses import dataclass, asdict
from datetime import date
from pathlib import Path
from typing import Optional

from pipeline.db import (
    get_pending_updates_for_app,
    get_pending_updates_for_batch,
    get_pending_updates_global_count,
)


# ==============================================================================
# COMPONENT READINESS READERS
# ==============================================================================

def _read_resume_readiness(out_dir: Path) -> dict:
    meta_path = out_dir / "render_metadata.json"
    if not meta_path.exists():
        return {
            "status": "missing",
            "file_exists": False,
            "docx_path": None,
            "content_source": None,
            "bullets_rendered": None,
            "layout_not_final": True,
            "manual_page_check_required": True,
            "profile_placeholder": True,
            "layout_warnings": ["render_metadata.json not found — resume render node may not have run"],
            "model_write_ready": False,
        }

    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    docx_path = Path(meta.get("file_path", ""))
    file_exists = docx_path.exists()
    layout_not_final = meta.get("layout_not_final", True)
    placeholder = meta.get("profile_placeholder", True)
    manual_req = meta.get("manual_page_verification_required", True)

    return {
        "status": "rendered" if file_exists else "file_missing",
        "file_exists": file_exists,
        "docx_path": str(docx_path) if file_exists else None,
        "content_source": meta.get("content_source"),
        "bullets_rendered": meta.get("total_bullets_rendered"),
        "layout_not_final": layout_not_final,
        "manual_page_check_required": manual_req,
        "profile_placeholder": placeholder,
        "layout_warnings": meta.get("layout_warnings", []),
        "model_write_ready": file_exists and not layout_not_final and not placeholder,
    }


def _read_cover_letter_readiness(out_dir: Path, cover_letter_required: bool) -> dict:
    if not cover_letter_required:
        return {"status": "not_required", "model_write_ready": True, "blockers": []}

    meta_path = out_dir / "cover_letter_brief_metadata.json"
    if not meta_path.exists():
        return {
            "status": "missing",
            "file_exists": False,
            "docx_path": None,
            "cover_letter_type": None,
            "selected_spine": None,
            "coverage_status": None,
            "company_specificity_status": None,
            "model_write_ready": False,
            "blockers": ["cover_letter_brief_metadata.json not found — cover letter node may not have run"],
        }

    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    docx_path = Path(meta.get("file_path", ""))
    file_exists = docx_path.exists()
    ready = meta.get("ready_for_v2_write", False)
    blockers = meta.get("readiness_blockers", [])

    return {
        "status": "brief_ready" if (file_exists and ready) else ("brief_blocked" if file_exists else "missing"),
        "file_exists": file_exists,
        "docx_path": str(docx_path) if file_exists else None,
        "cover_letter_type": meta.get("cover_letter_type"),
        "selected_spine": meta.get("selected_spine"),
        "coverage_status": meta.get("coverage_status"),
        "company_specificity_status": meta.get("company_specificity_status"),
        "coverage_warnings": meta.get("coverage_warnings", []),
        "model_write_ready": ready and file_exists,
        "blockers": blockers,
    }


def _read_custom_answers_readiness(custom_answers: list) -> dict:
    if not custom_answers:
        return {"status": "none", "total": 0, "ready_count": 0,
                "blocked_count": 0, "manual_review_count": 0,
                "model_write_ready": True, "blockers": []}

    total = len(custom_answers)
    ready = sum(1 for a in custom_answers if a.get("ready_for_v2_write"))
    blocked = sum(1 for a in custom_answers if not a.get("ready_for_v2_write"))
    manual = sum(1 for a in custom_answers if a.get("manual_review_required"))

    blockers = []
    for a in custom_answers:
        for b in a.get("readiness_blockers", []):
            blockers.append(f"Q{a.get('question_index', '?') + 1}: {b}")

    return {
        "status": "ready" if blocked == 0 else "partially_blocked",
        "total": total,
        "ready_count": ready,
        "blocked_count": blocked,
        "manual_review_count": manual,
        "model_write_ready": blocked == 0,
        "blockers": blockers,
    }


def _read_pending_updates(application_id: str, batch_id: str) -> dict:
    """Read pending master update queue for this app/batch and global count."""
    try:
        app_items   = get_pending_updates_for_app(application_id)
        batch_items = get_pending_updates_for_batch(batch_id) if batch_id else []
        global_count = get_pending_updates_global_count()

        # Deduplicate: batch_items may include app_items
        batch_only = [i for i in batch_items if i["application_id"] != application_id]

        # Only surface inline items that are still actionable
        actionable_statuses = {"pending", "approved", "needs_conflict_review", "model_review_recommended"}
        inline_items = [i for i in app_items if i.get("status") in actionable_statuses]

        return {
            "current_application_count": len(app_items),
            "current_batch_count": len(batch_items),
            "global_pending_count": global_count,
            "items": inline_items,
        }
    except Exception:
        return {
            "current_application_count": 0,
            "current_batch_count": 0,
            "global_pending_count": 0,
            "items": [],
        }


def _read_audit_readiness(audit_report: Optional[dict]) -> dict:
    if not audit_report:
        return {
            "status": "missing",
            "audit_passed": False,
            "audit_stage": "pre_v2_rewrite",
            "checks_run": 0,
            "pass_count": 0,
            "warning_count": 0,
            "fail_count": 0,
            "blocking_reason": "No audit report found on packet",
        }

    return {
        "status": "passed" if audit_report.get("audit_passed") else "failed",
        "audit_passed": audit_report.get("audit_passed", False),
        "audit_stage": "pre_v2_rewrite",
        "checks_run": audit_report.get("checks_run", 0),
        "pass_count": audit_report.get("pass_count", 0),
        "warning_count": audit_report.get("warning_count", 0),
        "fail_count": audit_report.get("fail_count", 0),
        "blocking_reason": audit_report.get("blocking_reason"),
    }


# ==============================================================================
# OVERALL READINESS
# ==============================================================================

def _build_overall_readiness(
    resume: dict,
    cover_letter: dict,
    custom_answers: dict,
    audit: dict,
) -> dict:
    all_blockers = []

    if not resume["file_exists"]:
        all_blockers.append("Resume DOCX not found — re-run render_resume_docx")
    if resume["manual_page_check_required"]:
        all_blockers.append("Resume manual page check required — open DOCX and confirm one-page fit")
    if resume["profile_placeholder"]:
        all_blockers.append("Resume profile is a placeholder — V2 model write required")

    all_blockers.extend(cover_letter.get("blockers", []))
    all_blockers.extend(custom_answers.get("blockers", []))

    if not audit["audit_passed"]:
        all_blockers.append(f"Audit not passed — {audit.get('blocking_reason', 'see audit report')}")

    model_write_ready = (
        resume["file_exists"]
        and cover_letter["model_write_ready"]
        and custom_answers["model_write_ready"]
        and audit["audit_passed"]
    )

    needs_manual_input = bool(
        resume["manual_page_check_required"]
        or cover_letter.get("blockers")
        or custom_answers.get("manual_review_count", 0) > 0
    )

    return {
        "review_package_complete": True,
        "model_write_ready": model_write_ready,
        "needs_manual_input": needs_manual_input,
        "submission_ready": False,   # always False for V1 deterministic package
        "blockers": all_blockers,
    }


# ==============================================================================
# MARKDOWN MANIFEST WRITER
# ==============================================================================

def _write_markdown(
    out_dir: Path,
    application_id: str,
    company_name: str,
    job_title: str,
    overall: dict,
    resume: dict,
    cover_letter: dict,
    custom_answers: dict,
    audit: dict,
    pending_updates: dict,
) -> Path:
    lines = []

    def h(text):  lines.append(f"## {text}")
    def row(label, value): lines.append(f"- **{label}**: {value}")
    def blank(): lines.append("")
    def item(text): lines.append(f"- {text}")
    def warn(text): lines.append(f"  - ! {text}")
    def check(text): lines.append(f"- [ ] {text}")

    today = date.today().isoformat()

    lines.append(f"# Review Package — {company_name} / {job_title}")
    lines.append(f"Generated: {today}  |  Application: `{application_id}`")
    blank()
    lines.append("> This is a V1 deterministic pipeline output. "
                 "All materials are pre-model-write planning artifacts unless noted otherwise. "
                 "Submission readiness is always FALSE until a finalization node clears it.")
    blank()

    # --- Overall ---
    h("Overall Readiness")
    row("Review package assembled", "YES")
    row("Model write ready",        "YES" if overall["model_write_ready"] else "NO")
    row("Needs manual input",       "YES" if overall["needs_manual_input"] else "No")
    row("Submission ready",         "NO — V1 artifact, not finalized")
    if overall["blockers"]:
        blank()
        lines.append("**Blockers:**")
        for b in overall["blockers"]:
            warn(b)
    blank()

    # --- Resume ---
    h("Resume")
    row("File", resume.get("docx_path") or "MISSING")
    row("File on disk",             "YES" if resume["file_exists"] else "NO")
    row("Content source",           resume.get("content_source") or "unknown")
    row("Bullets rendered",         str(resume.get("bullets_rendered") or "?"))
    row("Layout final",             "NO — placeholder content" if resume["layout_not_final"] else "Yes")
    row("Profile placeholder",      "YES — V2 write required" if resume["profile_placeholder"] else "No")
    row("Manual page check",        "REQUIRED — open DOCX" if resume["manual_page_check_required"] else "Not required")
    if resume.get("layout_warnings"):
        blank()
        lines.append("**Layout warnings:**")
        for w in resume["layout_warnings"]:
            warn(w)
    blank()

    # --- Cover Letter ---
    h("Cover Letter")
    if cover_letter["status"] == "not_required":
        row("Status", "Not required for this application")
    else:
        row("File",                    cover_letter.get("docx_path") or "MISSING")
        row("File on disk",            "YES" if cover_letter.get("file_exists") else "NO")
        row("Type",                    cover_letter.get("cover_letter_type") or "unknown")
        row("Spine",                   cover_letter.get("selected_spine") or "unknown")
        row("Coverage",                cover_letter.get("coverage_status") or "unknown")
        row("Company specificity",     cover_letter.get("company_specificity_status") or "unknown")
        row("Model write ready",       "YES" if cover_letter["model_write_ready"] else "NO")
        if cover_letter.get("blockers"):
            blank()
            lines.append("**Blockers:**")
            for b in cover_letter["blockers"]:
                warn(b)
        if cover_letter.get("coverage_warnings"):
            blank()
            lines.append("**Coverage warnings:**")
            for w in cover_letter["coverage_warnings"]:
                warn(w)
    blank()

    # --- Custom Questions ---
    h("Custom Questions")
    if custom_answers["status"] == "none":
        row("Status", "No custom questions for this application")
    else:
        row("Total questions",      str(custom_answers["total"]))
        row("Ready for V2",         str(custom_answers["ready_count"]))
        row("Blocked",              str(custom_answers["blocked_count"]))
        row("Manual review needed", str(custom_answers["manual_review_count"]))
        if custom_answers.get("blockers"):
            blank()
            lines.append("**Blockers:**")
            for b in custom_answers["blockers"]:
                warn(b)
    blank()

    # --- Audit ---
    h("Audit")
    row("Stage",         "pre_v2_rewrite — this is NOT the final submission audit")
    row("Result",        "PASSED" if audit["audit_passed"] else "FAILED")
    row("Checks run",    str(audit.get("checks_run", 0)))
    row("Passed",        str(audit.get("pass_count", 0)))
    row("Warnings",      str(audit.get("warning_count", 0)))
    row("Fails",         str(audit.get("fail_count", 0)))
    if not audit["audit_passed"] and audit.get("blocking_reason"):
        blank()
        lines.append(f"**Blocking reason:** {audit['blocking_reason']}")
    blank()

    # --- Pending Master Updates ---
    h("Pending Master Updates")
    app_count    = pending_updates.get("current_application_count", 0)
    batch_count  = pending_updates.get("current_batch_count", 0)
    global_count = pending_updates.get("global_pending_count", 0)
    row("This application", str(app_count))
    row("This batch",       str(batch_count))
    row("Global queue",     f"{global_count} item(s) awaiting review across all batches")
    inline = pending_updates.get("items", [])
    if inline:
        blank()
        lines.append("**Items for this application:**")
        for item in inline:
            lines.append(
                f"- `{item['pending_id']}`  [{item.get('status', 'pending').upper()}]  "
                f"{item.get('update_type', '')}  —  {item.get('proposed_text', '')[:80]}"
            )
    elif app_count == 0:
        blank()
        lines.append("No pending updates for this application.")
    blank()

    # --- Next Steps ---
    h("Next Steps")
    if not resume["file_exists"]:
        check("Re-run pipeline from `render_resume_docx` — resume DOCX missing")
    if resume["manual_page_check_required"]:
        check(f"Open `{resume.get('docx_path') or 'resume_draft_v1.docx'}` — confirm one-page fit")
        check("Run: `python scripts/check_render.py`")
    if cover_letter["status"] not in ("not_required",) and cover_letter.get("blockers"):
        check("Resolve cover letter blockers (see above)")
        check("Run: `python scripts/check_cover_letter.py`")
    if custom_answers["status"] != "none" and custom_answers["blocked_count"] > 0:
        check(f"Resolve {custom_answers['blocked_count']} custom answer blocker(s)")
        check(f"Run: `python scripts/check_custom_answers.py --app {application_id}`")
    if not audit["audit_passed"]:
        check("Fix audit failures before proceeding")
        check("Run: `python scripts/check_audit.py`")
    if overall["model_write_ready"]:
        check("All V1 inputs ready — activate V2 when API keys are configured")
    if pending_updates.get("global_pending_count", 0) > 0:
        check(f"Review {pending_updates['global_pending_count']} pending master inventory update(s)")
    blank()
    lines.append(f"Run: `python scripts/check_review_package.py --app {application_id}`")

    md_path = out_dir / "review_package.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return md_path


# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

def assemble_review_package(
    application_id: str,
    company_name: str,
    job_title: str,
    cover_letter_required: bool,
    audit_report: Optional[dict],
    custom_answers: list,
    output_base_path: Path,
    batch_id: str = None,
    independent_review: Optional[dict] = None,
) -> dict:
    """
    Aggregate all pipeline artifacts into a review package.
    Returns a metadata dict; does not modify any existing artifact.
    """
    out_dir = output_base_path / application_id
    out_dir.mkdir(parents=True, exist_ok=True)

    resume          = _read_resume_readiness(out_dir)
    cover_letter    = _read_cover_letter_readiness(out_dir, cover_letter_required)
    custom          = _read_custom_answers_readiness(custom_answers)
    audit           = _read_audit_readiness(audit_report)
    overall         = _build_overall_readiness(resume, cover_letter, custom, audit)
    pending_updates = _read_pending_updates(application_id, batch_id or "")

    # Write custom answer briefs JSON if questions exist
    ca_json_path = None
    if custom_answers:
        ca_json_path = out_dir / "custom_answer_briefs_v1.json"
        with open(ca_json_path, "w", encoding="utf-8") as f:
            json.dump({"application_id": application_id, "answers": custom_answers}, f, indent=2)

    md_path = _write_markdown(
        out_dir=out_dir,
        application_id=application_id,
        company_name=company_name,
        job_title=job_title,
        overall=overall,
        resume=resume,
        cover_letter=cover_letter,
        custom_answers=custom,
        audit=audit,
        pending_updates=pending_updates,
    )

    metadata = {
        "application_id":       application_id,
        "company_name":         company_name,
        "job_title":            job_title,
        "review_package_path":  str(md_path),
        "custom_answers_path":  str(ca_json_path) if ca_json_path else None,
        "overall":              overall,
        "resume":               resume,
        "cover_letter":         cover_letter,
        "custom_answers":       custom,
        "audit":                audit,
        "pending_master_updates": pending_updates,
        "independent_review":   independent_review,
        "artifact_label":       "review_package_v1",
        "submission_ready":     False,
    }

    meta_path = out_dir / "review_package_metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    return metadata
