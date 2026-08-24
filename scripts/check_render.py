# scripts/check_render.py
# Diagnostic: confirm the most recent DOCX render exists and print render metadata.
# Reads from the sidecar render_metadata.json written next to the .docx file.
# Does not re-run the renderer.
#
# Usage:
#   python scripts/check_render.py
#   python scripts/check_render.py --app <application_id>

import sys
import json
import argparse
from pathlib import Path

sys.path.insert(0, '.')

OUTPUT_BASE = Path(__file__).parent.parent / "outputs"


def find_latest_render() -> Path | None:
    candidates = sorted(
        OUTPUT_BASE.rglob("render_metadata.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def find_render_for_app(application_id: str) -> Path | None:
    path = OUTPUT_BASE / application_id / "render_metadata.json"
    return path if path.exists() else None


def print_report(meta_path: Path):
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    docx_path  = Path(meta.get("file_path", ""))
    file_exists = docx_path.exists()

    print("==============================================")
    print("  DOCX Render Check                          ")
    print("==============================================")
    print(f"Metadata file  : {meta_path}")
    print(f"DOCX file      : {docx_path}")
    print(f"File on disk   : {'YES' if file_exists else 'NO — file missing'}")
    print()

    print(f"Render method  : {meta.get('render_method')}")
    print(f"Layout preset  : {meta.get('layout_preset')}")
    print()

    print("Font hierarchy (pt):")
    print(f"  Name      : {meta.get('font_size_name_pt')}pt bold")
    print(f"  Role hdr  : {meta.get('font_size_role_pt')}pt bold")
    print(f"  Body      : {meta.get('font_size_body_pt')}pt  (bullets, profile, education, skills)")
    print(f"  Section   : {meta.get('font_size_section_pt')}pt bold ALL-CAPS + border rule")
    print(f"  Contact   : {meta.get('font_size_contact_pt')}pt")
    print(f"  Font face : {meta.get('font_name')}")
    print()

    print(f"Margins (in)   : top={meta.get('margin_top_in')}  bottom={meta.get('margin_bottom_in')}  "
          f"left={meta.get('margin_left_in')}  right={meta.get('margin_right_in')}")
    print(f"Content source : {meta.get('content_source')}")
    print(f"Bullets render.: {meta.get('total_bullets_rendered', '?')}")
    print()

    profile_ph   = meta.get("profile_placeholder", False)
    layout_final = not meta.get("layout_not_final", False)
    page_status  = meta.get("page_count_verification", "unknown")
    manual_req   = meta.get("manual_page_verification_required", True)

    print(f"Profile placeholder  : {'YES — layout may shift after V2 generation' if profile_ph else 'No'}")
    print(f"Layout final         : {'NO — placeholder content present' if not layout_final else 'Yes'}")
    print(f"Page verification    : {page_status.upper()}")
    print(f"Manual review needed : {'YES — open DOCX and confirm one-page fit' if manual_req else 'No'}")

    warnings = meta.get("layout_warnings", [])
    if warnings:
        print(f"\nLayout warnings ({len(warnings)}):")
        for w in warnings:
            print(f"  ! {w}")
    else:
        print(f"\nLayout warnings : None")

    missing = meta.get("missing_contact_fields", [])
    if missing:
        print(f"\nMissing contact fields: {', '.join(missing)}")

    print()
    if not file_exists:
        print("ERROR: DOCX file not found. Re-run the pipeline from render_resume_docx.")
    elif manual_req:
        print("Next step: Open the DOCX and confirm it fits on one page.")
        print(f"  {docx_path}")
    else:
        print("Render looks complete.")

    print("==============================================")


def main():
    parser = argparse.ArgumentParser(
        description="Check the most recent DOCX render output."
    )
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="Application ID to inspect. Defaults to the most recently rendered output.",
    )
    args = parser.parse_args()

    if args.app:
        meta_path = find_render_for_app(args.app)
        if not meta_path:
            print(f"No render metadata found for application '{args.app}'.")
            print(f"Expected: {OUTPUT_BASE / args.app / 'render_metadata.json'}")
            sys.exit(1)
    else:
        meta_path = find_latest_render()
        if not meta_path:
            print("No render metadata found in outputs/ folder.")
            print("Run the pipeline through the render_resume_docx node first.")
            sys.exit(1)

    print_report(meta_path)


if __name__ == "__main__":
    main()
