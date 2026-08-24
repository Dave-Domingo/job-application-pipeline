# scripts/check_audit.py
# Diagnostic: load the most recent audit report from the DB and print results.
# Does not run the audit — reads what was saved by the last pipeline run.
#
# Usage:
#   python scripts/check_audit.py
#   python scripts/check_audit.py --app <application_id>

import sys
import json
import argparse
sys.path.insert(0, '.')

from pipeline.db import get_connection

STATUS_ICONS = {
    "pass":    "PASS   ",
    "warning": "WARN   ",
    "fail":    "FAIL   ",
}


def main():
    parser = argparse.ArgumentParser(
        description="Print the most recent audit report from the database."
    )
    parser.add_argument(
        "--app",
        type=str,
        default=None,
        help="Application ID to inspect. Defaults to the most recent audit.",
    )
    args = parser.parse_args()

    conn = get_connection()

    if args.app:
        row = conn.execute(
            """
            SELECT ar.claim_text, ar.severity, ar.created_at,
                   a.company_name, a.job_title, a.application_id
            FROM audit_reports ar
            JOIN applications a ON ar.application_id = a.application_id
            WHERE ar.application_id = ? AND ar.issue_type = 'audit_summary'
            ORDER BY ar.created_at DESC LIMIT 1
            """,
            (args.app,),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT ar.claim_text, ar.severity, ar.created_at,
                   a.company_name, a.job_title, a.application_id
            FROM audit_reports ar
            JOIN applications a ON ar.application_id = a.application_id
            WHERE ar.issue_type = 'audit_summary'
            ORDER BY ar.created_at DESC LIMIT 1
            """
        ).fetchone()

    conn.close()

    if not row:
        print("No audit report found in database.")
        print("Run the pipeline through the audit_resume node first.")
        sys.exit(1)

    print("==============================================")
    print("  Audit Report                               ")
    print("==============================================")
    print(f"Application : {row['company_name']} — {row['job_title']}")
    print(f"App ID      : {row['application_id']}")
    print(f"Created     : {row['created_at']}")
    print(f"Overall     : {row['severity'].upper()}")
    print()

    report = json.loads(row["claim_text"])
    print(f"Audit method : {report.get('audit_method')}")
    print(f"Checks run   : {report.get('checks_run')}")
    print(f"Pass         : {report.get('pass_count')}")
    print(f"Warnings     : {report.get('warning_count')}")
    print(f"Fails        : {report.get('fail_count')}")
    print(f"Passed       : {report.get('audit_passed')}")

    if report.get("blocking_reason"):
        print(f"\nBlocking reason:")
        print(f"  {report.get('blocking_reason')}")

    print(f"\nResults:")
    print(f"  {'STATUS':<10} {'CHECK':<30} {'LOCATION'}")
    print(f"  {'-'*10} {'-'*30} {'-'*30}")

    for r in report.get("results", []):
        icon = STATUS_ICONS.get(r.get("status", ""), r.get("status", "?").upper())
        check = r.get("check_id", "")
        location = r.get("location", "")[:40]
        print(f"  {icon:<10} {check:<30} {location}")
        if r.get("status") in ("fail", "warning"):
            print(f"  {'':10} {r.get('detail', '')}")

    print()
    if report.get("audit_passed"):
        print("Audit passed. Ready for V2 model rewrite.")
    else:
        fail_count = report.get("fail_count", 0)
        print(f"Audit failed with {fail_count} fail(s).")
        print("Fix the issues, then resume the application from the React app.")

    print("==============================================")


if __name__ == "__main__":
    main()
