# scripts/check_inventory.py
# Loads a user's master_inventory.yaml via pipeline/inventory.py
# and prints a summary to verify the inventory is readable and complete.
#
# Command to run:
#   python scripts/check_inventory.py

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.inventory import (
    get_inventory_summary,
    get_bullet_by_id,
    get_fact_by_id,
    get_translation,
    get_tool_safe_claim,
)
from pipeline.paths import PIPELINE_DEFAULT_USER


def main():
    print("==============================================")
    print("  Job Application Pipeline - Inventory Check ")
    print("==============================================")
    print(f"Loading users/{PIPELINE_DEFAULT_USER}/inventory/master_inventory.yaml...")
    print("")

    try:
        summary = get_inventory_summary(user_id=PIPELINE_DEFAULT_USER)
    except (FileNotFoundError, Exception) as e:
        print(f"FAILED: {e}")
        sys.exit(1)

    print(f"  Identity               OK  ({summary['identity']})")
    for label, counts in summary["chapters"].items():
        print(f"  Chapter: {label:<20} {counts['bullets']} bullets, "
              f"{counts['fact_sections']} fact sections")
    print(f"  Resume bullets         OK  ({summary['total_bullets']} total)")
    print(f"  Fact sections          OK  ({summary['total_fact_sections']} total)")
    print(f"  Safe metrics           OK  ({summary['safe_metrics']} verified metrics)")
    print(f"  Safe tool categories   OK  ({summary['safe_tool_categories']} categories)")
    print(f"  Developing tools       OK  "
          f"({summary['developing_tools']} tools: "
          f"{', '.join(summary['developing_tool_names'])})")
    print(f"  Forbidden tools        OK  ({summary['forbidden_tools']} tools)")
    print(f"  Unsafe claims          OK  ({summary['unsafe_claims']} claims)")
    print(f"  Enterprise translations OK  ({summary['enterprise_translations']} mappings)")
    print(f"  Cover letter stories   OK  ({summary['cover_letter_stories']} stories)")
    print(f"  Role family positioning OK  ({summary['role_family_positioning']} families)")

    print("")
    print("Spot checks...")
    print("")

    # Bullet lookup
    bullet = get_bullet_by_id("fo_bullet_operational_infrastructure", user_id=PIPELINE_DEFAULT_USER)
    if bullet:
        print(f"  Bullet lookup          OK  ({bullet['title']})")
    else:
        print("  Bullet lookup          FAILED - fo_bullet_operational_infrastructure not found")

    # Fact lookup
    fact = get_fact_by_id("logistics_readiness_governance", user_id=PIPELINE_DEFAULT_USER)
    if fact:
        print(f"  Fact lookup            OK  ({fact['title']})")
    else:
        print("  Fact lookup            FAILED - logistics_readiness_governance not found")

    # Enterprise translation lookup
    translation = get_translation("Investment models", user_id=PIPELINE_DEFAULT_USER)
    if translation:
        print(f"  Translation lookup     OK  (Investment models -> {translation})")
    else:
        print("  Translation lookup     FAILED - Investment models not found")

    # Developing tool safe claim
    claim = get_tool_safe_claim("Tableau", user_id=PIPELINE_DEFAULT_USER)
    if claim:
        print(f"  Tool safe claim        OK  (Tableau -> {claim})")
    else:
        print("  Tool safe claim        FAILED - Tableau not found in developing tools")

    print("")
    print("Inventory check complete. Master inventory is readable and accessible.")
    print("==============================================")


if __name__ == "__main__":
    main()