# scripts/check_config.py
# Loads all config files and prints a summary to confirm everything
# parsed correctly and key values are accessible.
#
# Command to run:
#   python scripts/check_config.py

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.config_loader import (
    load_all_configs,
    get_model,
    get_scoring_weights,
    get_fit_categories,
    get_salary_bands,
    get_portfolio_mode,
    get_forbidden_tools,
    get_forbidden_claims,
    get_forbidden_phrases,
    get_soft_style_flags,
    is_stub_mode,
)


def main():
    print("==============================================")
    print("  Job Application Pipeline - Config Check    ")
    print("==============================================")
    print("Loading config files...")
    print("")

    try:
        configs = load_all_configs()
    except (FileNotFoundError, ValueError) as e:
        print(f"FAILED: {e}")
        sys.exit(1)

    # models.yaml
    models = configs["models"]
    node_count = len(models.get("nodes", {}))
    stub = is_stub_mode()
    print(f"  models.yaml           OK  "
          f"({node_count} node assignments, "
          f"stub_mode={'ON' if stub else 'OFF'})")

    # scoring_rules.yaml
    weights = get_scoring_weights()
    categories = get_fit_categories()
    bands = get_salary_bands()
    portfolio = get_portfolio_mode()
    print(f"  scoring_rules.yaml    OK  "
          f"({len(weights)} weights, "
          f"{len(categories)} fit categories, "
          f"{len(bands)} salary bands, "
          f"active_mode={portfolio['active_mode']})")

    # role_families.yaml
    families = configs["role_families"]
    family_names = [
        k for k, v in families.items()
        if isinstance(v, dict) and v.get("type") in ("parent", "overlay")
    ]
    print(f"  role_families.yaml    OK  "
          f"({len(family_names)} families: "
          f"{', '.join(family_names)})")

    # forbidden_claims.yaml
    forbidden_tools = get_forbidden_tools()
    forbidden_claims = get_forbidden_claims()
    forbidden_phrases = get_forbidden_phrases()
    soft_flags = get_soft_style_flags()
    filler_count = len(forbidden_phrases.get("generic_filler", []))
    defensive_count = len(forbidden_phrases.get("defensive_and_apologetic", []))
    opening_count = len(forbidden_phrases.get("weak_cover_letter_openings", []))
    print(f"  forbidden_claims.yaml OK  "
          f"({len(forbidden_tools)} forbidden tools, "
          f"{len(forbidden_claims)} forbidden claims, "
          f"{filler_count} filler phrases, "
          f"{defensive_count} defensive phrases, "
          f"{opening_count} weak openings, "
          f"{len(soft_flags)} soft style flags)")

    print("")
    print("Spot checks...")
    print("")

    # Stub mode check
    print(f"  Stub mode             : {'ON - no API calls will be made' if stub else 'OFF - live model calls enabled'}")

    # Model assignments
    test_nodes = ["resume_writer", "factual_auditor", "gap_reviewer"]
    for node in test_nodes:
        model = get_model(node)
        print(f"  {node:<25} : {model}")

    # Scoring weights
    w = get_scoring_weights()
    print(f"  Scoring weights       : "
          f"salary={w['salary_score']} "
          f"fit={w['fit_score']} "
          f"screen={w['screen_success_score']} "
          f"tailoring={w['tailoring_efficiency_score']}")

    # Fit categories
    cats = get_fit_categories()
    print(f"  Core fit range        : "
          f"{cats['core']['min']} to {cats['core']['max']}")
    print(f"  Skip below            : {cats['skip_below']}")

    # Portfolio mode
    print(f"  Active portfolio mode : "
          f"{portfolio['active_mode']} "
          f"({portfolio['settings']['weekly_target']} apps/week)")

    # Forbidden tools sample
    print(f"  Forbidden tools sample: {', '.join(forbidden_tools[:4])}...")

    print("")
    print("Config check complete. All files loaded successfully.")
    print("==============================================")


if __name__ == "__main__":
    main()