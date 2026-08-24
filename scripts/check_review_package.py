# scripts/check_review_package.py
# Diagnostic: inspect the review package for a given application.
# Reads from the sidecar review_package_metadata.json.
#
# Usage:
#   python scripts/check_review_package.py --app <application_id>
#   python scripts/check_review_package.py  (most recent)

import sys
import json
import argparse
from pathlib import Path

sys.path.insert(0, '.')

OUTPUT_BASE = Path(__file__).parent.parent / "outputs"


def find_latest_package() -> Path | None:
    candidates = sorted(
        OUTPUT_BASE.rglob("review_package_metadata.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def find_package_for_app(application_id: str) -> Path | None:
    path = OUTPUT_BASE / application_id / "review_package_metadata.json"
    return path if path.exists() else None


def print_report(meta_path: Path):
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    overall       = meta.get("overall", {})
    resume        = meta.get("resume", {})
    cover_letter  = meta.get("cover_letter", {})
    custom        = meta.get("custom_answers", {})
    audit         = meta.get("audit", {})

    application_id = meta.get("application_id", "unknown")

    print("==============================================")
    print("  Review Package Check                       ")
    print("==============================================")
    print(f"Application    : {application_id}")
    print(f"Company        : {meta.get('company_name')}  |  {meta.get('job_title')}")
    print(f"Package path   : {meta.get('review_package_path')}")
    print()

    print("--- Overall Readiness ---")
    print(f"  Package assembled  : {'YES' if overall.get('review_package_complete') else 'NO'}")
    print(f"  Model write ready  : {'YES' if overall.get('model_write_ready') else 'NO'}")
    print(f"  Needs manual input : {'YES' if overall.get('needs_manual_input') else 'No'}")
    print(f"  Submission ready   : NO  (V1 artifact — always false)")

    blockers = overall.get("blockers", [])
    if blockers:
        print(f"\n  Blockers ({len(blockers)}):")
        for b in blockers:
            print(f"    ! {b}")
    print()

    print("--- Resume ---")
    print(f"  Status             : {resume.get('status', 'unknown').upper()}")
    print(f"  File on disk       : {'YES' if resume.get('file_exists') else 'NO'}")
    print(f"  Content source     : {resume.get('content_source') or 'unknown'}")
    print(f"  Bullets rendered   : {resume.get('bullets_rendered') or '?'}")
    print(f"  Profile placeholder: {'YES' if resume.get('profile_placeholder') else 'No'}")
    print(f"  Manual page check  : {'REQUIRED' if resume.get('manual_page_check_required') else 'Not required'}")
    if resume.get("layout_warnings"):
        print(f"  Layout warnings:")
        for w in resume["layout_warnings"]:
            print(f"    ~ {w}")
    print()

    print("--- Cover Letter ---")
    cl_status = cover_letter.get("status", "unknown")
    if cl_status == "not_required":
        print("  Not required for this application")
    else:
        print(f"  Status             : {cl_status.upper()}")
        print(f"  File on disk       : {'YES' if cover_letter.get('file_exists') else 'NO'}")
        print(f"  Type               : {cover_letter.get('cover_letter_type') or 'unknown'}")
        print(f"  Spine              : {cover_letter.get('selected_spine') or 'unknown'}")
        print(f"  Coverage           : {cover_letter.get('coverage_status') or 'unknown'}")
        print(f"  Model write ready  : {'YES' if cover_letter.get('model_write_ready') else 'NO'}")
        if cover_letter.get("blockers"):
            print(f"  Blockers:")
            for b in cover_letter["blockers"]:
                print(f"    ! {b[:100]}")
    print()

    print("--- Custom Questions ---")
    if custom.get("status") == "none":
        print("  No custom questions for this application")
    else:
        print(f"  Total              : {custom.get('total', 0)}")
        print(f"  Ready for V2       : {custom.get('ready_count', 0)}")
        print(f"  Blocked            : {custom.get('blocked_count', 0)}")
        print(f"  Manual review      : {custom.get('manual_review_count', 0)}")
        if meta.get("custom_answers_path"):
            print(f"  Briefs JSON        : {meta['custom_answers_path']}")
        if custom.get("blockers"):
            print(f"  Blockers:")
            for b in custom["blockers"][:5]:
                print(f"    ! {b[:100]}")
    print()

    print("--- Audit ---")
    print(f"  Stage              : {audit.get('audit_stage', 'unknown')} (NOT final submission audit)")
    print(f"  Result             : {'PASSED' if audit.get('audit_passed') else 'FAILED'}")
    print(f"  Checks             : run={audit.get('checks_run', 0)}  "
          f"pass={audit.get('pass_count', 0)}  "
          f"warn={audit.get('warning_count', 0)}  "
          f"fail={audit.get('fail_count', 0)}")
    print()

    print("--- Next Steps ---")
    if not overall.get("model_write_ready"):
        if not resume.get("file_exists"):
            print("  Re-run pipeline from render_resume_docx — resume DOCX missing")
        if resume.get("manual_page_check_required"):
            print(f"  Open resume DOCX and confirm one-page fit")
            print(f"  Run: python scripts/check_render.py")
        if cover_letter.get("blockers"):
            print(f"  Resolve cover letter blockers")
            print(f"  Run: python scripts/check_cover_letter.py")
        if custom.get("blocked_count", 0) > 0:
            print(f"  Resolve {custom['blocked_count']} custom answer blocker(s)")
            print(f"  Run: python scripts/check_custom_answers.py --app {application_id}")
        if not audit.get("audit_passed"):
            print(f"  Fix audit failures")
            print(f"  Run: python scripts/check_audit.py")
    else:
        print("  All V1 inputs ready for model write.")
        print("  Activate V2 when API keys are configured.")
    print("==============================================")


def main():
    parser = argparse.ArgumentParser(
        description="Check the review package for an application."
    )
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="Application ID to inspect. Defaults to the most recently assembled package.",
    )
    args = parser.parse_args()

    if args.app:
        meta_path = find_package_for_app(args.app)
        if not meta_path:
            print(f"No review package found for application '{args.app}'.")
            print(f"Expected: {OUTPUT_BASE / args.app / 'review_package_metadata.json'}")
            sys.exit(1)
    else:
        meta_path = find_latest_package()
        if not meta_path:
            print("No review package found in outputs/ folder.")
            print("Run the pipeline through assemble_review_package first.")
            sys.exit(1)

    print_report(meta_path)


if __name__ == "__main__":
    main()
