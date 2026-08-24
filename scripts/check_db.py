# scripts/check_db.py
import sys
from pathlib import Path
import json

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.db import get_all_jobs, get_connection

jobs = get_all_jobs()
print(f"Total jobs in database: {len(jobs)}")
for job in jobs:
    print(f"  - {job['company_name']} | {job['job_title']} | {job['job_id']}")