# pipeline/config_loader.py
# Loads and validates all config files for the job application pipeline.
# All other pipeline modules import from here to access config values.
#
# Usage:
#   from pipeline.config_loader import load_all_configs, get_model
#   configs = load_all_configs(user_id="joe.whitfield")
#   model = get_model("resume_writer")
#
# Split per internal design notes (not in this public copy) Phase 2: role_families.yaml,
# forbidden_claims.yaml, and skills_pool.yaml describe one person's
# judgment calls, not neutral pipeline settings, and live per-user under
# users/{user_id}/inventory/. models.yaml (infrastructure) and the scoring
# formula/thresholds in scoring_rules.yaml stay global — those are pipeline
# behavior choices, not personal facts. salary_bands is the one part of
# scoring_rules.yaml that's personal (dollar-figure comp targets), so it
# lives in a per-user scoring_rules.yaml containing just that section —
# same filename, two locations, deliberately: one holds the shared formula,
# the other holds one person's comp calibration.

import logging
import yaml
from pathlib import Path

from pipeline.paths import get_user_config_path, PIPELINE_DEFAULT_USER

logger = logging.getLogger(__name__)

CONFIG_DIR = Path(__file__).parent.parent / "config"

GLOBAL_CONFIG_FILES = {
    "models":        CONFIG_DIR / "models.yaml",
    "scoring_rules": CONFIG_DIR / "scoring_rules.yaml",
    # Shared, growing JD-concept -> theme-category map for retrieval scoring.
    # Global deliberately, not per-user — see the file's own header for why.
    "requirement_theme_map": CONFIG_DIR / "requirement_theme_map.yaml",
    # Shared, growing JD-concept -> literal keyword synonyms for fit
    # scoring's requirement-coverage matching. Same reasoning as
    # requirement_theme_map — generic JD vocabulary, not personal data.
    "coverage_keywords": CONFIG_DIR / "coverage_keywords.yaml",
}

# Config name -> filename stem under users/{user_id}/inventory/
PER_USER_CONFIG_NAMES = {
    "role_families":    "role_families",
    "forbidden_claims": "forbidden_claims",
    "skills_pool":      "skills_pool",
}

_global_cache: dict = {}
_per_user_cache: dict[str, dict] = {}


def _resolve_user_id(user_id: str | None) -> str:
    if user_id:
        return user_id
    logger.warning(
        "[config_loader] user_id not provided — defaulting to "
        f"'{PIPELINE_DEFAULT_USER}'. Pass user_id explicitly when the "
        "caller knows which user it's serving."
    )
    return PIPELINE_DEFAULT_USER


def load_yaml(path: Path) -> dict:
    """Load and return a YAML file as a Python dict."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _load_global_configs() -> dict:
    global _global_cache
    if _global_cache:
        return _global_cache

    configs = {}
    for name, path in GLOBAL_CONFIG_FILES.items():
        if not path.exists():
            raise FileNotFoundError(
                f"Config file missing: {path}\nExpected at: {path.resolve()}"
            )
        try:
            configs[name] = load_yaml(path)
        except yaml.YAMLError as e:
            raise ValueError(f"YAML parse error in {path.name}:\n{e}")

    _global_cache = configs
    return configs


def _load_per_user_configs(user_id: str) -> dict:
    if user_id in _per_user_cache:
        return _per_user_cache[user_id]

    configs = {}
    for name, stem in PER_USER_CONFIG_NAMES.items():
        path = get_user_config_path(user_id, stem)
        if not path.exists():
            # Transitional fallback during the Phase 2 migration window —
            # falls back to the (formerly global, soon-to-be-retired) shared
            # copy so existing behavior doesn't break mid-migration.
            fallback_path = CONFIG_DIR / f"{stem}.yaml"
            logger.warning(
                "[config_loader] no per-user %s.yaml for '%s' — falling back "
                "to config/%s.yaml.", stem, user_id, stem,
            )
            path = fallback_path
        if not path.exists():
            raise FileNotFoundError(
                f"Config file missing: {path}\nExpected at: {path.resolve()}"
            )
        try:
            configs[name] = load_yaml(path)
        except yaml.YAMLError as e:
            raise ValueError(f"YAML parse error in {path.name}:\n{e}")

    _per_user_cache[user_id] = configs
    return configs


def invalidate_user_config_cache(user_id: str | None = None) -> None:
    """
    Clear the per-user config cache (role_families/forbidden_claims/
    skills_pool). Call after any write to one of those 3 files — a
    separate cache over a separate loading path from
    pipeline/inventory.py's own cache/invalidate_cache, which only ever
    covered master_inventory.yaml. Found live (2026-08-04): a self-serve
    skill draft was accepted and written to skills_pool.yaml correctly,
    but the running server kept serving the pre-write in-process cache to
    GET /profile/skills-catalog until this was added.
    """
    global _per_user_cache
    if user_id:
        _per_user_cache.pop(user_id, None)
    else:
        _per_user_cache = {}


def load_all_configs(user_id: str | None = None) -> dict:
    """
    Load all config files and return as a single dict keyed by config name —
    global configs (models, scoring_rules) plus the resolved user's Layer 1
    config bundle (role_families, forbidden_claims, skills_pool).
    """
    resolved = _resolve_user_id(user_id)
    configs = dict(_load_global_configs())
    configs.update(_load_per_user_configs(resolved))
    return configs


def get_models_config() -> dict:
    """Return the full models.yaml config. Global infrastructure config -
    not user-scoped, so this never attempts (or warns about) per-user
    resolution, unlike load_all_configs()."""
    return _load_global_configs()["models"]


def get_model(node_name: str) -> str:
    """
    Return the model string for a given node name.
    Returns 'stub' if stub_mode is true. Infrastructure config — global,
    not user-scoped.
    """
    configs = _load_global_configs()
    models_config = configs["models"]

    if models_config.get("stub_mode", True):
        return "stub"

    nodes = models_config.get("nodes", {})
    if node_name not in nodes:
        raise KeyError(
            f"Node '{node_name}' not found in config/models.yaml. "
            f"Available nodes: {list(nodes.keys())}"
        )

    return nodes[node_name]["model"]


def get_scoring_weights() -> dict:
    """Return the priority score formula weights. Global — a pipeline
    behavior choice, not a personal fact."""
    configs = _load_global_configs()
    return configs["scoring_rules"]["weights"]


def get_fit_categories() -> dict:
    """Return the fit category thresholds. Global, same reasoning as above."""
    configs = _load_global_configs()
    return configs["scoring_rules"]["fit_categories"]


def get_salary_bands(user_id: str | None = None) -> list:
    """
    Return the salary scoring bands for a specific user. Per-user — these
    are dollar-figure comp targets calibrated to one person's job search,
    not a neutral formula (e.g. a "search max" figure for one user means
    nothing for a different user).
    """
    resolved = _resolve_user_id(user_id)
    path = get_user_config_path(resolved, "scoring_rules")
    if not path.exists():
        logger.warning(
            "[config_loader] no per-user scoring_rules.yaml (salary_bands) "
            "for '%s' — falling back to config/scoring_rules.yaml.", resolved,
        )
        configs = _load_global_configs()
        return configs["scoring_rules"]["salary_bands"]
    user_scoring = load_yaml(path)
    return user_scoring["salary_bands"]


def get_requirement_theme_map() -> dict:
    """Return the shared JD-concept -> theme-category map. Global — see
    config/requirement_theme_map.yaml's header for why this stays shared
    rather than per-user."""
    configs = _load_global_configs()
    return configs["requirement_theme_map"]


def get_coverage_keywords() -> dict:
    """Return the shared JD-concept -> keyword-synonym map. Global — see
    config/coverage_keywords.yaml's header for why this stays shared
    rather than per-user."""
    configs = _load_global_configs()
    return configs["coverage_keywords"]


def get_portfolio_mode() -> dict:
    """Return the active portfolio mode and its settings. Global."""
    configs = _load_global_configs()
    scoring = configs["scoring_rules"]
    active = scoring.get("active_mode", "sprint")
    return {
        "active_mode": active,
        "settings": scoring["portfolio_modes"][active]
    }


def get_forbidden_tools(user_id: str | None = None) -> list[str]:
    """Return list of forbidden tool names for a specific user."""
    configs = load_all_configs(user_id)
    return [
        entry["tool"]
        for entry in configs["forbidden_claims"].get("forbidden_tools", [])
    ]


def get_forbidden_claims(user_id: str | None = None) -> list[str]:
    """Return list of forbidden claim strings for a specific user."""
    configs = load_all_configs(user_id)
    return [
        entry["claim"]
        for entry in configs["forbidden_claims"].get("forbidden_claims", [])
    ]


def get_claimable_fundamentals(user_id: str | None = None) -> list[dict]:
    """
    Return the claimable_fundamentals list — tools that are otherwise in
    forbidden_tools but have explicit approved_skill_phrases the user can
    claim at a fundamentals level ("SQL Fundamentals," "Tableau
    Fundamentals"), plus their own blocked_phrases that still overstate
    beyond that level even when the approved framing is also present.
    """
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("claimable_fundamentals", [])


def get_forbidden_phrases(user_id: str | None = None) -> dict:
    """Return forbidden phrases organized by category, for a specific user."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("forbidden_phrases", {})


def get_screen_risk_terms(user_id: str | None = None) -> list:
    """Return JD-language terms indicating a screening/fit risk for this
    specific user (missing/unclaimable credential or requirement) — see
    forbidden_claims.yaml's screen_risk_terms section header for why this
    is personal, not a shared taxonomy."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("screen_risk_terms", [])


def get_confirmable_adjacent_terms(user_id: str | None = None) -> list:
    """Return JD-language terms worth asking this user to confirm rather
    than treating as a flat gap — personal, curated per user."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("confirmable_adjacent_terms", [])


def get_question_group_map(user_id: str | None = None) -> dict:
    """Return this user's term -> question_group_id map, used by gap
    analysis to normalize a JD requirement to a stable, reusable question
    identity. Personal — which terms this user has recurring gaps in is
    specific to their own background, not a shared taxonomy."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("question_group_map", {})


def get_question_defaults(user_id: str | None = None) -> dict:
    """Return this user's question_group_id -> suggested default answer
    map — the safe framing to fall back to when a gap question isn't
    answered live. Personal, in this user's own voice and tool stack."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("question_defaults", {})


def get_question_templates(user_id: str | None = None) -> list[dict]:
    """Return this user's ordered list of {match_terms, template} gap
    question templates. Order matters — first match wins, mirroring the
    original hardcoded if/elif precedence."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("question_templates", [])


def get_safe_framing_map(user_id: str | None = None) -> dict:
    """
    Return this user's question_group_id -> structured safe-framing
    guidance (allowed_framing/supporting_facts/instruction_for_v2), used
    by draft2_generator.py once a gap question has been answered. Same
    question_group_id taxonomy as question_group_map/question_defaults,
    different shape/consumer — see forbidden_claims.yaml's section header.
    """
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get("safe_framing_map", {})


def get_question_default_template(user_id: str | None = None) -> str:
    """Return this user's fallback question template for a requirement
    that matched no specific term — must contain a {requirement} placeholder."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get(
        "question_default_template",
        "The JD requires: '{requirement}'. No direct inventory coverage was "
        "found. Do you have relevant experience in this area not yet "
        "captured in your master inventory?",
    )


def get_soft_style_flags(user_id: str | None = None) -> list:
    """Return soft style flag entries with rewrite guidance, for a specific user."""
    configs = load_all_configs(user_id)
    return configs["forbidden_claims"].get(
        "soft_style_flags", {}
    ).get("flagged_phrases", [])


def get_role_family(family_name: str, user_id: str | None = None) -> dict:
    """Return config for a specific role family by name, for a specific user."""
    configs = load_all_configs(user_id)
    families = configs["role_families"]
    if family_name not in families:
        raise KeyError(
            f"Role family '{family_name}' not found in role_families.yaml "
            f"for user '{_resolve_user_id(user_id)}'."
        )
    return families[family_name]


def get_profile_themes(family_name: str, user_id: str | None = None) -> list[str]:
    """
    Return this user's profile-writing theme phrases for a role family —
    full prose phrases fed into the profile-writing prompt (e.g. "operating
    systems"), distinct from preferred_themes' short tags used for bullet
    retrieval scoring. Falls back to [] for an unknown family rather than
    raising, since a missing profile_themes list is a content gap (write a
    generic profile), not a structural error.
    """
    configs = load_all_configs(user_id)
    family = configs["role_families"].get(family_name, {})
    return family.get("profile_themes", []) if isinstance(family, dict) else []


def get_role_family_names(user_id: str | None = None) -> set[str]:
    """
    Return this user's actual role family names — the keys under
    role_families.yaml whose value is a real family entry (has a `type`:
    parent/overlay/standalone), not one of the file's meta config blocks
    (classification_rules, field_weights, output_format,
    default_retrieval_weights, excluded_families). Used to validate an
    extracted/submitted role_family value against families this specific
    user has actually defined, instead of a hardcoded set that only ever
    matched Joe's own families.
    """
    configs = load_all_configs(user_id)
    families = configs["role_families"]
    return {
        name for name, value in families.items()
        if isinstance(value, dict) and "type" in value
    }


def get_unique_persona_group(user_id: str | None = None) -> str | None:
    """
    Return this user's single persona_group if every one of their real role
    families (see get_role_family_names) that declares one agrees on the
    same value, else None. Used by route_branch's Auto path (2026-08-08):
    when JD classification misses or lands on an unconfigured family
    ("other"), a user whose families all point to one persona_group has no
    real ambiguity to preserve — defaulting to it beats silently dropping
    their personal schematic. A user with genuinely distinct persona
    groups per family keeps the existing no-override behavior, since
    picking one of several would be a real guess, not a safe default.
    """
    configs = load_all_configs(user_id)
    families = configs["role_families"]
    groups = {
        value.get("persona_group")
        for name, value in families.items()
        if isinstance(value, dict) and "type" in value and value.get("persona_group")
    }
    if len(groups) == 1:
        return next(iter(groups))
    return None


def is_stub_mode() -> bool:
    """Return True if the pipeline is running in stub mode. Global."""
    configs = _load_global_configs()
    return configs["models"].get("stub_mode", True)
