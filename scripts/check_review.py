# scripts/check_review.py
import sys
import json
sys.path.insert(0, '.')
from pipeline.db import get_connection

conn = get_connection()
row = conn.execute(
    'SELECT draft_json FROM drafts WHERE application_id = ? '
    'AND draft_version = 2 ORDER BY created_at DESC LIMIT 1',
    ('app_2026-06-09_example-company_business-operations-manager',)
).fetchone()
conn.close()

if not row:
    print('No Draft 2 found. Run pipeline first.')
    sys.exit(1)

draft2 = json.loads(row['draft_json'])

from pipeline.independent_reviewer import run_independent_review
from pipeline.db import get_connection as gc

conn2 = gc()
jd_row = conn2.execute(
    'SELECT parsed_json FROM parsed_jds WHERE application_id = ? '
    'ORDER BY created_at DESC LIMIT 1',
    ('app_2026-06-09_example-company_business-operations-manager',)
).fetchone()
gap_row = conn2.execute(
    'SELECT gap_report_json FROM gap_reports WHERE application_id = ? '
    'ORDER BY created_at DESC LIMIT 1',
    ('app_2026-06-09_example-company_business-operations-manager',)
).fetchone()
conn2.close()

parsed_jd = json.loads(jd_row['parsed_json']) if jd_row else {}
gap_report = json.loads(gap_row['gap_report_json']) if gap_row else {}

review = run_independent_review(
    draft2_dict=draft2,
    parsed_jd=parsed_jd,
    gap_report=gap_report,
    application_id='app_2026-06-09_example-company_business-operations-manager',
)
r = review.to_dict()

print(f"Review method          : {r['review_method']}")
print(f"Structural quality     : {r['structural_quality_score']}/100")
print(f"Coverage score         : {r['coverage_score']}%")
print(f"Hard fails             : {r['hard_fail_count']}")
print(f"Warnings               : {r['warning_count']}")
print(f"V2 ready               : {r['v2_ready']}")
print(f"\nOverall assessment:")
print(f"  {r['overall_assessment']}")
print(f"\nHighest value edits ({len(r['highest_value_edits'])}):")
for e in r['highest_value_edits']:
    print(f"  - {e[:80]}")
print(f"\nRisk flags ({len(r['risk_flags'])}):")
for f in r['risk_flags'][:5]:
    print(f"  ! {f[:80]}")
print(f"\nDo not change ({len(r['do_not_change'])}):")
for d in r['do_not_change'][:3]:
    print(f"  + {d[:70]}")
print(f"\nIndependent review findings: {r['independent_review']['finding_count']}")
print(f"Technical validation findings: {r['technical_validation']['finding_count']}")