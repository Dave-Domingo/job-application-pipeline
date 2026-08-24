# scripts/check_parsed_jd.py
# Parses and scores a job description and prints the full output.
# Useful for verifying parser and scorer output on any JD.
#
# Command to run:
#   python scripts/check_parsed_jd.py

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.jd_parser import parse_jd
from pipeline.fit_scorer import score_fit
from pipeline.retriever import retrieve_source_blocks
from pipeline.resume_writer import generate_draft_1

JOB_TITLE = "Business Operations Manager"
COMPANY = "Example Company"
SALARY_MIN = 95000
SALARY_MAX = 125000
JD_TEXT = """
We are looking for a Business Operations Manager to help scale our team.

Responsibilities:
- Build and maintain operating cadences across the organization
- Design workflow systems and process improvements
- Support executive reporting and decision-making
- Coordinate cross-functional initiatives and stakeholder alignment
- Track KPIs and surface performance visibility to leadership

Requirements:
- 3 to 5 years of experience in business operations or strategy and operations
- Strong analytical and problem-solving skills
- Experience with Google Workspace and SaaS tools
- Excellent communication and stakeholder management skills
- Ability to work in ambiguous, fast-moving environments

Preferred:
- Experience with Salesforce or similar CRM
- SQL or data analysis experience
- MBA or equivalent
"""


def print_section(title: str):
    print(f"\n{'='*46}")
    print(f"  {title}")
    print(f"{'='*46}")


def main():
    print("==============================================")
    print("  JD Parser + Fit Scorer - Output Check      ")
    print("==============================================")
    print(f"Job title : {JOB_TITLE}")
    print(f"Company   : {COMPANY}")
    print(f"Salary    : ${SALARY_MIN:,} - ${SALARY_MAX:,}")

    # Parse
    parsed = parse_jd(JOB_TITLE, COMPANY, JD_TEXT)
    parsed_dict = parsed.to_dict()

    print_section("PARSED JD")
    print(f"  Role family    : {parsed_dict['role_family']}")
    print(f"  Sub family     : {parsed_dict['sub_family']}")
    print(f"  Confidence     : {parsed_dict['confidence']}")
    print(f"  Seniority      : {parsed_dict['seniority_level']}")
    print(f"  Ambiguous      : {parsed_dict['ambiguous_family']}")
    print(f"  Reason         : {parsed_dict['classification_reason']}")
    print(f"\n  Hard requirements ({len(parsed_dict['hard_requirements'])}):")
    for r in parsed_dict["hard_requirements"]:
        print(f"    - {r}")
    print(f"\n  Tools mentioned: {', '.join(parsed_dict['tools_mentioned']) or 'none'}")
    print(f"  Forbidden tools detected: "
          f"{', '.join(parsed_dict['forbidden_tools_detected']) or 'none'}")
    print(f"  Screen risk keywords: "
          f"{', '.join(parsed_dict['screen_risk_keywords_detected']) or 'none'}")

    # Score
    scores = score_fit(
        parsed_jd=parsed_dict,
        salary_min=SALARY_MIN,
        salary_max=SALARY_MAX,
        cover_letter_required=False,
        custom_questions=[],
    )
    scores_dict = scores.to_dict()

    print_section("FIT SCORES")
    print(f"  Fit score      : {scores_dict['fit_score']} "
          f"— {scores_dict['fit_category'].upper()} "
          f"({scores_dict['fit_label']})")
    print(f"  Salary score   : {scores_dict['salary_score']} "
          f"— {scores_dict['salary_band']} "
          f"({scores_dict['salary_range']})")
    print(f"  Screen success : {scores_dict['screen_success_score']} "
          f"— {scores_dict['screen_success_label']}")
    print(f"  Tailoring eff  : {scores_dict['tailoring_efficiency_score']} "
          f"— {scores_dict['tailoring_efficiency_label']}")
    print(f"  Priority score : {scores_dict['priority_score']} "
          f"— {scores_dict['priority_label']}")
    print(f"  Family boost   : +{scores_dict['role_family_boost_applied']} points")
    print(f"  Interview odds : {scores_dict['cold_interview_odds']}")
    print(f"  Action         : {scores_dict['recommended_action']}")

    print_section("REQUIREMENT COVERAGE")
    for cov in scores_dict["requirement_coverage"]:
        status = cov["status"].upper().replace("_", " ")
        print(f"  [{status}]")
        print(f"    {cov['requirement'][:80]}")
        if cov["evidence"]:
            print(f"    → {cov['evidence']}")

    print_section("STRENGTHS AND GAPS")
    print(f"  Main strengths ({len(scores_dict['main_strengths'])}):")
    for s in scores_dict["main_strengths"]:
        print(f"    + {s[:80]}")
    print(f"\n  Main gaps ({len(scores_dict['main_gaps'])}):")
    for g in scores_dict["main_gaps"]:
        print(f"    - {g[:80]}")

    if scores_dict["screen_risk_factors"]:
        print(f"\n  Screen risk factors:")
        for r in scores_dict["screen_risk_factors"]:
            print(f"    ! {r}")

    if scores_dict["uncertainty_drivers"]:
        print(f"\n  Uncertainty drivers:")
        for u in scores_dict["uncertainty_drivers"]:
            print(f"    ? {u}")

    # Retrieval
    retrieval = retrieve_source_blocks(
        parsed_jd=parsed_dict,
        fit_scores=scores_dict,
        cover_letter_required=False,
        custom_questions=[],
    )
    retrieval_dict = retrieval.to_dict()

    print_section("RETRIEVED BLOCKS")
    allocation = retrieval_dict["slot_allocation"]
    fo_alloc = allocation["franchise_ops"]
    lo_alloc = allocation["logistics"]
    print(f"  Slot allocation  : "
          f"FO target {fo_alloc['target']} (min {fo_alloc['min']} max {fo_alloc['max']}) / "
          f"Logistics target {lo_alloc['target']} (min {lo_alloc['min']} max {lo_alloc['max']})")

    primary = retrieval_dict["selected_resume_blocks"]
    alternates = retrieval_dict["alternate_blocks"]
    print(f"  Primary selected : {len(primary)} bullets")
    print(f"  Alternates       : {len(alternates)} bullets")
    print("")

    for block in primary:
        section_label = "FO" if block["section"] == "franchise_ops" else "LOGISTICS"
        flags = f" [soft: {block['dedup_flags'][0][:60]}]" if block["dedup_flags"] else ""
        print(f"  [{section_label} slot {block['slot']}] {block['title']}")
        print(f"    Score: {block['relevance_score']} | {block['relevance_reason'][:60]}{flags}")

    if alternates:
        print(f"\n  Alternates:")
        for block in alternates:
            section_label = "FO" if block["section"] == "franchise_ops" else "LOGISTICS"
            print(f"  [{section_label}] {block['title']} (score {block['relevance_score']})")

    print(f"\n  Coverage summary : {retrieval_dict['coverage_summary']}")
    if retrieval_dict["known_gaps"]:
        print(f"  Known gaps       :")
        for gap in retrieval_dict["known_gaps"]:
            print(f"    - {gap[:80]}")

    # Draft 1
    draft = generate_draft_1(
        parsed_jd=parsed_dict,
        retrieval_package=retrieval_dict,
        job_title=JOB_TITLE,
        company_name=COMPANY,
        salary_min=SALARY_MIN,
        salary_max=SALARY_MAX,
    )
    draft_dict = draft.to_dict()

    print_section("RESUME DRAFT 1")
    print(f"  Profile status   : {draft_dict['profile_status']}")
    print(f"  Profile inputs   : {draft_dict['profile_inputs']['core_themes']}")
    print(f"  Total bullets    : {draft_dict['total_bullets']} "
          f"(target: {draft_dict['target_bullets']})")
    print(f"  Skills           : {draft_dict['skills_count']} groups")
    print(f"  Education        : {draft_dict['education']}")
    print("")

    for section in draft_dict["experience_sections"]:
        print(f"  {section['role_title']} ({section['date_range']})")
        for bullet in section["bullets"]:
            budget_flag = " [OVER BUDGET]" if bullet["over_budget"] else ""
            print(f"    • {bullet['label']}: {bullet['text'][:60]}..."
                  f"{budget_flag}")
            print(f"      Words: {bullet['word_count']}/{bullet['max_words']} | "
                  f"Source: {bullet['source_block_id']}")
        print("")

    if draft_dict["rule_violations"]:
        print(f"  Rule violations ({len(draft_dict['rule_violations'])}):")
        for v in draft_dict["rule_violations"]:
            print(f"    [{v['severity'].upper()}] {v['type']}: {v['detail'][:70]}")
    else:
        print("  Rule violations  : none")

    if draft_dict["generation_notes"]:
        print(f"\n  Generation notes:")
        for note in draft_dict["generation_notes"]:
            print(f"    {note}")

    print("\n==============================================")


if __name__ == "__main__":
    main()