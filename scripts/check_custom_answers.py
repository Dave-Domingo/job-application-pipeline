# scripts/check_custom_answers.py
# Diagnostic: inspect custom answer briefs for a given application.
# Reads from the drafts table (draft_type="custom_answer_brief").
#
# Usage:
#   python scripts/check_custom_answers.py --app <application_id>
#   python scripts/check_custom_answers.py --sample
#   python scripts/check_custom_answers.py --sample --verbose

import sys
import json
import argparse

sys.path.insert(0, '.')


def load_briefs_from_db(application_id: str) -> list | None:
    try:
        from pipeline.db import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT draft_json FROM drafts WHERE application_id = ? "
            "AND draft_type = 'custom_answer_brief' "
            "ORDER BY created_at DESC LIMIT 1",
            (application_id,)
        ).fetchone()
        conn.close()
        if row:
            data = json.loads(row["draft_json"])
            return data.get("answers", [])
    except Exception as e:
        print(f"[DB error: {e}]")
    return None


def run_sample() -> list:
    from pipeline.custom_question_writer import generate_custom_answer_briefs, SAMPLE_QUESTIONS
    briefs = generate_custom_answer_briefs(
        application_id="sample_test",
        company_name="Acme Corp",
        job_title="Director of Strategy and Operations",
        custom_questions=SAMPLE_QUESTIONS,
        role_family="Strategy and Business Operations",
        has_company_input=False,
    )
    return [b.to_dict() for b in briefs]


def print_briefs(briefs: list, verbose: bool = False):
    total = len(briefs)
    ready_count   = sum(1 for b in briefs if b.get("ready_for_v2_write"))
    manual_count  = sum(1 for b in briefs if b.get("manual_review_required"))
    blocked_count = sum(1 for b in briefs if not b.get("ready_for_v2_write"))

    print("==============================================")
    print("  Custom Answer Briefs                       ")
    print("==============================================")
    print(f"Total questions  : {total}")
    print(f"Ready for V2     : {ready_count}")
    print(f"Need manual review: {manual_count}")
    print(f"Blocked          : {blocked_count}")
    print()

    for b in briefs:
        idx        = b.get("question_index", "?")
        qtext      = b.get("question_text", "")
        qtype      = b.get("question_type", "?")
        conf       = b.get("classification_confidence", "?")
        matched    = b.get("matched_keywords", [])
        manual     = b.get("manual_review_required", False)
        ready      = b.get("ready_for_v2_write", False)
        bridge     = b.get("use_career_bridge", False)
        stories    = b.get("selected_story_ids", [])
        blockers   = b.get("readiness_blockers", [])
        lc         = b.get("length_constraints", {})

        status_tag = "READY" if ready else "BLOCKED"
        manual_tag = " [MANUAL REVIEW]" if manual else ""

        print(f"--- Q{idx + 1}: {qtype.upper()}  [{status_tag}]{manual_tag} ---")
        print(f"  Question     : {qtext[:90]}{'...' if len(qtext) > 90 else ''}")
        print(f"  Confidence   : {conf}  |  keywords: {', '.join(matched[:4]) if matched else 'none'}")
        print(f"  Use bridge   : {'YES — ' + b.get('recommended_spine', '') if bridge else 'No'}")
        print(f"  Stories      : {', '.join(stories) if stories else 'none'}")
        print(f"  Length       : {lc.get('limit_type', '?')} limit  |  "
              f"tiers: {', '.join(lc.get('recommended_tiers', []))}")

        if blockers:
            print(f"  Blockers:")
            for bl in blockers:
                print(f"    ! {bl[:100]}")

        if verbose:
            strategy = b.get("answer_strategy", "")
            key_pts  = b.get("key_points", [])
            claims   = b.get("approved_claims", [])
            avoids   = b.get("claims_to_avoid", [])
            risks    = b.get("risk_controls", [])

            print(f"  Strategy     : {strategy[:120]}...")
            if key_pts:
                print(f"  Key points:")
                for pt in key_pts:
                    print(f"    •  {pt[:100]}")
            if claims:
                print(f"  Approved claims ({len(claims)}):")
                for c in claims[:3]:
                    print(f"    ✓  {c[:90]}")
            if avoids:
                print(f"  Claims to avoid:")
                for av in avoids[:3]:
                    print(f"    ✗  {av[:90]}")
            if risks:
                print(f"  Risk controls:")
                for r in risks[:4]:
                    print(f"    ~  {r[:90]}")

        print()

    if blocked_count:
        print(f"Next step: resolve {blocked_count} blocked brief(s) before V2 write.")
    elif manual_count:
        print(f"Next step: manually review {manual_count} brief(s) before V2 write.")
    else:
        print("All briefs ready for V2 write.")
    print("==============================================")


def main():
    parser = argparse.ArgumentParser(
        description="Inspect custom answer briefs."
    )
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="Application ID to inspect.",
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="Run against synthetic sample questions (no DB required).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print strategy, key points, claims, and risk controls.",
    )
    args = parser.parse_args()

    if args.sample:
        print("[SAMPLE MODE — synthetic questions, no real application data]")
        print()
        briefs = run_sample()
        print_briefs(briefs, verbose=args.verbose)
        return

    if not args.app:
        print("Usage:")
        print("  python scripts/check_custom_answers.py --app <application_id>")
        print("  python scripts/check_custom_answers.py --sample")
        print("  python scripts/check_custom_answers.py --sample --verbose")
        sys.exit(1)

    briefs = load_briefs_from_db(args.app)
    if briefs is None:
        print(f"No custom answer briefs found for application '{args.app}'.")
        print("Run the pipeline through generate_custom_answer_briefs first.")
        sys.exit(1)

    print_briefs(briefs, verbose=args.verbose)


if __name__ == "__main__":
    main()
