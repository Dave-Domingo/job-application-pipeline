# scripts/check_draft2.py
# Verify Draft 2 reconciliation package contents.
# Command: python scripts/check_draft2.py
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

if not row:
    print('No Draft 2 found.')
    sys.exit(1)

draft = json.loads(row['draft_json'])
print(f"Draft version          : {draft.get('draft_version')}")
print(f"Profile status         : {draft.get('profile_status')}")
print(f"Ready for model rewrite: {draft.get('ready_for_model_rewrite')}")
print(f"Changes made           : {len(draft.get('changes_made', []))}")
for c in draft.get('changes_made', []):
    print(f"  - {c}")
print(f"\nClarification answers used: {len(draft.get('clarification_answers_used', []))}")
for a in draft.get('clarification_answers_used', []):
    print(f"  - {a.get('requirement', '')[:60]}")
    print(f"    framing: {a.get('allowed_framing', '')}")
    print(f"    scope  : {a.get('answer_scope', '')}")
print(f"\nRevision notes (wording gaps): {len(draft.get('revision_notes', []))}")
for n in draft.get('revision_notes', []):
    print(f"  - {n.get('requirement', '')[:60]}")
print(f"\nCompression notes      : {len(draft.get('compression_notes', []))}")
print(f"Blocked requirements   : {len(draft.get('blocked_requirements', []))}")
print(f"Unaddressed gaps       : {len(draft.get('unaddressed_gaps', []))}")
print(f"Rule violations        : {len(draft.get('rule_violations', []))}")
print(f"\nRevision instructions  : {len(draft.get('revision_instructions', []))}")
for r in draft.get('revision_instructions', []):
    print(f"  - [{r.get('resolution')}] {r.get('requirement', '')[:50]}")
conn.close()