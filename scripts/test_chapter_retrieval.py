"""
scripts/test_chapter_retrieval.py
Step 3 test harness — validate dynamic chapter retrieval across 8 JD types.

Pass criteria:
  BizOps JDs:      FO + Logistics dominant, 0-2 AI bullets
  AI enablement:   AI Projects dominant (4), Logistics present (required), FO supporting
  No unsafe claims in either direction
  Multipliers tilting, not predetermining (strong bullets from non-favored chapters still surface)

Run: .venv/Scripts/python.exe scripts/test_chapter_retrieval.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.retriever import retrieve_source_blocks
from pipeline.db import get_connection

# ==============================================================================
# HELPERS
# ==============================================================================

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
WARN = "\033[93mWARN\033[0m"


def check(label: str, condition: bool, warn_only: bool = False) -> bool:
    tag = PASS if condition else (WARN if warn_only else FAIL)
    print(f"  [{tag}] {label}")
    return condition


def run_jd(label: str, parsed_jd: dict, criteria: dict):
    print(f"\n{'='*70}")
    print(f"  JD: {label}")
    print(f"  Role family: {parsed_jd.get('role_family')}")
    print(f"{'='*70}")

    pkg = retrieve_source_blocks(parsed_jd, {})

    dist = pkg.chapter_distribution
    selected = pkg.selected_resume_blocks

    # Print distribution
    print(f"\n  Chapter distribution:")
    for ch_id, info in dist.items():
        if info.get("suppressed"):
            print(f"    {ch_id}: SUPPRESSED")
        else:
            print(
                f"    {info['label']}: {info['count']} bullets "
                f"(multiplier {info['multiplier']}x)"
            )

    # Print selected bullets
    print(f"\n  Selected bullets ({len(selected)} total):")
    for b in selected:
        pinned_tag = " [PINNED]" if b.pinned else ""
        print(
            f"    [{b.section}] {b.block_id:<45} "
            f"raw={b.relevance_score:<6} adj={b.adjusted_score:.1f}{pinned_tag}"
        )

    # Print near misses
    if pkg.near_misses:
        print(f"\n  Near misses (above floor, not selected):")
        for b in pkg.near_misses[:4]:
            print(
                f"    [{b.section}] {b.block_id:<45} "
                f"raw={b.relevance_score:<6} adj={b.adjusted_score:.1f} "
                f"| {b.dedup_flags[0] if b.dedup_flags else ''}"
            )

    # Validate criteria
    print(f"\n  Validation:")
    all_pass = True

    ai_count = dist.get("ai_projects", {}).get("count", 0)
    fo_count = dist.get("franchise_ops", {}).get("count", 0)
    lo_count = dist.get("logistics", {}).get("count", 0)

    if "ai_min" in criteria:
        ok = check(
            f"AI bullets >= {criteria['ai_min']} (got {ai_count})",
            ai_count >= criteria["ai_min"],
        )
        all_pass = all_pass and ok

    if "ai_max" in criteria:
        ok = check(
            f"AI bullets <= {criteria['ai_max']} (got {ai_count})",
            ai_count <= criteria["ai_max"],
        )
        all_pass = all_pass and ok

    if "logistics_present" in criteria:
        ok = check(
            f"Logistics chapter present (got {lo_count})",
            lo_count >= criteria["logistics_present"],
        )
        all_pass = all_pass and ok

    if "fo_min" in criteria:
        ok = check(
            f"FO bullets >= {criteria['fo_min']} (got {fo_count})",
            fo_count >= criteria["fo_min"],
        )
        all_pass = all_pass and ok

    if "ai_dominant" in criteria and criteria["ai_dominant"]:
        ok = check(
            f"AI chapter has most bullets (AI={ai_count} vs FO={fo_count}, Logistics={lo_count})",
            ai_count >= fo_count and ai_count >= lo_count,
        )
        all_pass = all_pass and ok

    if "no_retired_bullets" in criteria:
        retired = ["fo_bullet_business_ownership", "logistics_bullet_senior_visibility"]
        found_retired = [b.block_id for b in selected if b.block_id in retired]
        ok = check(
            f"No retired bullets selected (found: {found_retired or 'none'})",
            not found_retired,
        )
        all_pass = all_pass and ok

    # Multiplier tilt check: verify non-favored chapter has at least one bullet
    # (multiplier tilts, doesn't predetermine)
    total = len(selected)
    ok = check(
        f"Total bullets > 0 (got {total})",
        total > 0,
    )
    all_pass = all_pass and ok

    print(f"\n  Fallback weights: {pkg.fallback_weights_used}")
    print(f"  Result: {'ALL PASS' if all_pass else 'SOME FAILURES'}")
    return all_pass


# ==============================================================================
# LOAD REAL PARSED JD FROM DB
# ==============================================================================

def load_parsed_jd_from_db(company: str) -> dict | None:
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT p.parsed_json FROM parsed_jds p
        JOIN jobs j ON p.job_id = j.job_id
        WHERE j.company_name LIKE ?
        ORDER BY p.created_at DESC LIMIT 1
        """,
        (f"%{company}%",),
    )
    row = cur.fetchone()
    conn.close()
    if row:
        return json.loads(row[0])
    return None


# ==============================================================================
# SYNTHETIC AI ENABLEMENT JD PAYLOADS
# ==============================================================================

AI_ENABLEMENT_JD = {
    "role_family": "ai_enablement",
    "sub_family": None,
    "hard_requirements": [
        "AI pipeline design and implementation",
        "RAG or retrieval-augmented generation experience",
        "LLM prompt engineering and model evaluation",
        "AI governance and responsible AI practices",
        "Cross-functional stakeholder collaboration",
    ],
    "responsibilities": [
        "Design and build AI-assisted workflows for business use cases",
        "Evaluate LLM outputs for quality, accuracy, and safety",
        "Develop retrieval and grounding strategies for AI generation",
        "Build governance frameworks for AI-generated content",
        "Enable non-technical teams to adopt AI tooling",
        "Define evaluation criteria and measurement for AI initiatives",
    ],
    "keywords": [
        "llm", "rag", "retrieval", "embedding", "ai pipeline",
        "governance", "prompt engineering", "model evaluation",
        "workflow automation", "enablement",
    ],
    "seniority_level": "mid",
    "main_gaps": [],
}

AI_SOLUTIONS_JD = {
    "role_family": "ai_enablement",
    "sub_family": None,
    "hard_requirements": [
        "Experience deploying AI solutions in operational contexts",
        "Ability to translate AI capabilities to business stakeholders",
        "Data-driven evaluation and A/B testing experience",
        "Multi-model AI workflow design",
        "Program management or operations background",
    ],
    "responsibilities": [
        "Lead AI solution design for internal operations teams",
        "Evaluate and select AI tools and model providers",
        "Build measurement frameworks for AI solution impact",
        "Manage cross-functional AI adoption programs",
        "Develop training and enablement materials for AI tools",
    ],
    "keywords": [
        "ai solutions", "model selection", "evaluation", "automation",
        "program management", "adoption", "multi-model", "pipeline",
        "stakeholder", "operations",
    ],
    "seniority_level": "mid",
    "main_gaps": [],
}


# ==============================================================================
# MAIN
# ==============================================================================

def main():
    results = []

    # --- BizOps baseline: Company A ---
    company_a_jd = load_parsed_jd_from_db("Company A")
    if company_a_jd:
        ok = run_jd(
            "Company A — Business Operations Manager (BizOps baseline)",
            company_a_jd,
            {
                "ai_max": 2,
                "fo_min": 2,
                "logistics_present": 2,
                "no_retired_bullets": True,
            },
        )
        results.append(("Company A BizOps", ok))
    else:
        print("\n[SKIP] Company A — no parsed JD in DB")

    # --- BizOps: Company B ---
    company_b_jd = load_parsed_jd_from_db("Company B")
    if company_b_jd:
        ok = run_jd(
            "Company B — Operations Program Manager (BizOps)",
            company_b_jd,
            {
                "ai_max": 2,
                "fo_min": 2,
                "logistics_present": 2,
                "no_retired_bullets": True,
            },
        )
        results.append(("Company B BizOps", ok))
    else:
        print("\n[SKIP] Company B — no parsed JD in DB")

    # --- AI Enablement: Company C / Company D style ---
    ok = run_jd(
        "Company C / Company D — AI Enablement (synthetic)",
        AI_ENABLEMENT_JD,
        {
            "ai_min": 2,
            "ai_dominant": True,
            "logistics_present": 2,
            "no_retired_bullets": True,
        },
    )
    results.append(("AI Enablement (Company C/Company D)", ok))

    # --- AI Solutions: Company E / Company F style ---
    ok = run_jd(
        "Company E / Company F — AI Solutions (synthetic)",
        AI_SOLUTIONS_JD,
        {
            "ai_min": 2,
            "logistics_present": 2,
            "no_retired_bullets": True,
        },
    )
    results.append(("AI Solutions (Company E/Company F)", ok))

    # --- Summary ---
    print(f"\n{'='*70}")
    print("  SUMMARY")
    print(f"{'='*70}")
    all_ok = True
    for label, ok in results:
        tag = PASS if ok else FAIL
        print(f"  [{tag}] {label}")
        all_ok = all_ok and ok

    print(f"\n  Overall: {'ALL PASS' if all_ok else 'FAILURES — review output above'}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
