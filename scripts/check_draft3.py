# scripts/check_draft3.py
import sys
import json
sys.path.insert(0, '.')
from pipeline.db import get_connection

conn = get_connection()
row = conn.execute(
    'SELECT draft_json FROM drafts WHERE application_id = ? '
    'AND draft_version = 3 ORDER BY created_at DESC LIMIT 1',
    ('app_2026-06-09_example-company_business-operations-manager',)
).fetchone()
conn.close()

if not row:
    print('No Draft 3 found - checking if it was saved...')
    conn2 = get_connection()
    all_drafts = conn2.execute('SELECT draft_id, draft_version, application_id FROM drafts').fetchall()
    print(f'Total drafts in DB: {len(all_drafts)}')
    for d in all_drafts:
        print(f'  v{d["draft_version"]} | {d["application_id"]}')
    conn2.close()
    sys.exit(1)

d3 = json.loads(row['draft_json'])
print(f"Draft version          : {d3.get('draft_version')}")
print(f"Draft method           : {d3.get('draft3_method')}")
print(f"Profile status         : {d3.get('profile_status')}")
print(f"Ready for V2 rewrite   : {d3.get('ready_for_v2_rewrite')}")
print(f"Ready for struct audit : {d3.get('ready_for_structural_audit')}")
print(f"Ready for final audit  : {d3.get('ready_for_final_audit')}")
print(f"Blocking issues        : {len(d3.get('blocking_issues', []))}")
print(f"Issue dispositions     : {len(d3.get('issue_dispositions', []))}")
print(f"Unresolved hard fails  : {len(d3.get('unresolved_hard_fails', []))}")
print(f"Known non-blocking gaps: {len(d3.get('known_non_blocking_gaps', []))}")
print(f"\nDisposition breakdown:")
from collections import Counter
counts = Counter(d.get('disposition') for d in d3.get('issue_dispositions', []))
for disp, count in sorted(counts.items()):
    print(f"  {disp:<40} : {count}")
print(f"\nV2 rewrite brief sections:")
brief = d3.get('v2_rewrite_brief', {})
print(f"  compression_targets    : {len(brief.get('compression_targets', []))}")
print(f"  wording_strengthening  : {len(brief.get('wording_strengthening', []))}")
print(f"  clarification_context  : {len(brief.get('clarification_context', []))}")
print(f"  safe_adjacent_framing  : {len(brief.get('safe_adjacent_framing', []))}")
print(f"  known_gaps_do_not_claim: {len(brief.get('known_gaps_do_not_claim', []))}")
print(f"  blocked_requirements   : {len(brief.get('blocked_requirements', []))}")