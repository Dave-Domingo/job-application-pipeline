# scripts/init_db.py
# Initialize the job pipeline database with the full schema.
# Run this once to create all tables.
# Safe to run again — uses CREATE TABLE IF NOT EXISTS.
#
# Command to run:
#   python scripts/init_db.py

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.db import (
    initialize_database,
    create_batch,
    insert_job,
    insert_application,
    get_job,
    get_application,
    get_batch,
)


def main():
    print("==============================================")
    print("  Job Application Pipeline - DB Init v2.0    ")
    print("==============================================")

    initialize_database()

    # Verify with a sample batch and job
    print("")
    print("Running verification...")

    # Sample batch
    batch_id = "2026-06-10_batch_test"
    create_batch(batch_id, batch_notes="Schema verification batch.")
    batch = get_batch(batch_id)
    if batch:
        print(f"  Batch created     : {batch['batch_id']}")
    else:
        print("  ERROR: Batch not created.")

    # Sample job
    sample_job_id = "2026-06-10_test-company_test-role"
    insert_job(
        job_id=sample_job_id,
        company_name="Test Company",
        job_title="Test Role",
        source="manual",
        date_found="2026-06-10",
    )
    job = get_job(sample_job_id)
    if job:
        print(f"  Job created       : {job['company_name']} - {job['job_title']}")
    else:
        print("  ERROR: Job not created.")

    # Sample application linked to batch
    app_id = f"app_{sample_job_id}"
    insert_application(
        application_id=app_id,
        job_id=sample_job_id,
        batch_id=batch_id,
        company_name="Test Company",
        job_title="Test Role",
    )
    app = get_application(app_id)
    if app:
        print(f"  Application created: {app['application_id']}")
        print(f"  Batch linked      : {app['batch_id']}")
        print(f"  Status            : {app['generation_status']}")
    else:
        print("  ERROR: Application not created.")

    print("")
    print("Database v2.0 initialized and verified.")
    print("==============================================")


if __name__ == "__main__":
    main()