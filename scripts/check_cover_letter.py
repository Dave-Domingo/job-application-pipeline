# scripts/check_cover_letter.py
# Diagnostic: inspect the most recent cover letter brief.
# Reads from the sidecar cover_letter_brief_metadata.json and the drafts table.
#
# Usage:
#   python scripts/check_cover_letter.py
#   python scripts/check_cover_letter.py --app <application_id>

import sys
import json
import argparse
from pathlib import Path

sys.path.insert(0, '.')

OUTPUT_BASE = Path(__file__).parent.parent / "outputs"


def find_latest_brief() -> Path | None:
    candidates = sorted(
        OUTPUT_BASE.rglob("cover_letter_brief_metadata.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def find_brief_for_app(application_id: str) -> Path | None:
    path = OUTPUT_BASE / application_id / "cover_letter_brief_metadata.json"
    return path if path.exists() else None


def load_full_brief(application_id: str) -> dict | None:
    """Load the full brief dict from the drafts table."""
    try:
        import json as _json
        from pipeline.db import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT draft_json FROM drafts WHERE application_id = ? AND draft_type = 'cover_letter_brief' "
            "ORDER BY created_at DESC LIMIT 1",
            (application_id,)
        ).fetchone()
        conn.close()
        if row:
            return _json.loads(row["draft_json"])
    except Exception:
        pass
    return None


def print_report(meta_path: Path):
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    application_id = meta.get("application_id", "unknown")
    brief = load_full_brief(application_id)

    docx_path = Path(meta.get("file_path", ""))
    file_exists = docx_path.exists()

    print("==============================================")
    print("  Cover Letter Brief Check                   ")
    print("==============================================")
    print(f"Application    : {application_id}")
    print(f"Company        : {meta.get('company_name')}  |  {meta.get('job_title')}")
    print(f"Type           : {meta.get('cover_letter_type', '').upper()}")
    print(f"Artifact label : {meta.get('artifact_label', 'cover_letter_brief_v1')}")
    print(f"DOCX on disk   : {'YES' if file_exists else 'NO — file missing'}")
    print()

    print(f"Spine          : {meta.get('selected_spine', 'unknown')}")
    print()

    ready = meta.get("ready_for_v2_write", False)
    manual = meta.get("manual_input_required", False)
    spec_status = meta.get("company_specificity_status", "unknown")
    cov_status = meta.get("coverage_status", "unknown")

    print(f"Ready for V2   : {'YES' if ready else 'NO'}")
    print(f"Manual input   : {'REQUIRED' if manual else 'Not required'}")
    print(f"Company spec   : {spec_status.upper()}")
    print(f"Coverage       : {cov_status.upper()}")

    blockers = meta.get("readiness_blockers", [])
    if blockers:
        print(f"\nReadiness blockers ({len(blockers)}):")
        for b in blockers:
            print(f"  ! {b}")

    cov_warnings = meta.get("coverage_warnings", [])
    if cov_warnings:
        print(f"\nCoverage warnings ({len(cov_warnings)}):")
        for w in cov_warnings:
            print(f"  ~ {w}")

    if brief:
        bridge = brief.get("bridge", {})
        thesis = brief.get("thesis", {})
        overlay = brief.get("role_family_overlay", {})
        proof_slots = brief.get("proof_slots", {})
        stories = brief.get("selected_stories", [])

        print()
        print("--- Bridge ---")
        print(f"  {bridge.get('spine_description', '[not set]')}")
        elements = bridge.get("required_elements", [])
        if elements:
            for el in elements:
                print(f"    •  {el}")

        print()
        print("--- Thesis ---")
        print(f"  Role family  : {thesis.get('role_family', '')}")
        print(f"  Value claim  : {thesis.get('value_claim', '')}")
        print(f"  Proof slots  : {', '.join(thesis.get('proof_slots', []))}")

        print()
        print("--- Role-Family Overlay ---")
        print(f"  {overlay.get('positioning_note', '[not set]')}")
        emp = overlay.get("emphasize", [])
        if emp:
            print(f"  Emphasize    : {' / '.join(emp)}")

        print()
        print(f"--- Proof Slots ({len(proof_slots)}) ---")
        for slot_key, slot in proof_slots.items():
            print(f"  {slot_key.upper()}: {slot.get('title', '')}")
            print(f"    Story    : {slot.get('core_story', '').strip()[:120]}...")

        print()
        print(f"--- Stories selected: {len(stories)} ---")
        for s in stories:
            print(f"  {s.get('id')}  —  {s.get('title')}")
    else:
        print()
        print("[Full brief not found in database — run pipeline to generate]")

    print()
    if not file_exists:
        print("ERROR: DOCX brief file not found. Re-run from render_cover_letter_docx.")
    elif not ready:
        print("Next step: Resolve readiness blockers, then re-run from generate_cover_letter_brief.")
    else:
        print("Brief is ready for V2 write.")
        print(f"  {docx_path}")

    print("==============================================")


def main():
    parser = argparse.ArgumentParser(
        description="Check the most recent cover letter brief output."
    )
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="Application ID to inspect. Defaults to the most recently generated brief.",
    )
    args = parser.parse_args()

    if args.app:
        meta_path = find_brief_for_app(args.app)
        if not meta_path:
            print(f"No cover letter brief metadata found for application '{args.app}'.")
            print(f"Expected: {OUTPUT_BASE / args.app / 'cover_letter_brief_metadata.json'}")
            sys.exit(1)
    else:
        meta_path = find_latest_brief()
        if not meta_path:
            print("No cover letter brief metadata found in outputs/ folder.")
            print("Run the pipeline through generate_cover_letter_brief first.")
            sys.exit(1)

    print_report(meta_path)


if __name__ == "__main__":
    main()
