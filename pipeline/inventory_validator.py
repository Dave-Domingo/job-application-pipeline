# pipeline/inventory_validator.py
# Step 7 — Deterministic validation for proposed master_inventory.yaml changes.
#
# All checks run in memory against the proposed entry and the current inventory.
# Nothing is written to disk here. The write sequence lives in master_update_applier.py.
#
# Validation result schema:
#   {
#     "passed": bool,               # False = blocked (do not apply)
#     "errors": list[dict],         # blocking failures — must fix before apply
#     "warnings": list[dict],       # non-blocking advisories
#     "check_results": dict,        # per-check pass/fail for UI display
#   }
#
# Checks (a-j from spec):
#   a. Proposed entry is valid YAML-serializable (no parse errors)
#   b. Required fields present (id, title — plus verified_facts for fact sections)
#   c. No duplicate IDs within section or across bullet pools
#   d. source_facts references exist in inventory (for bullet entries)
#   e. chapter IDs referenced in bullets exist in chapters list
#   f. bullet_pool keys referenced in chapters exist under resume_bullets
#   g. No forbidden claim terms (from this user's own forbidden_claims.yaml)
#   h. No problematic YAML colon-space patterns in string values
#   i. claim_risk value is valid enum (low / medium / high) if present
#   j. No empty required string fields

import yaml
from pathlib import Path
from typing import Any

from pipeline.inventory import _load_inventory, get_chapters, get_all_facts
from pipeline.config_loader import get_forbidden_claims
from pipeline.paths import get_user_config_path
from pipeline.resume_writer import count_words, count_chars, split_bullet, FORMAT_CONTRACT
from pipeline.resume_styles import get_effective_style

VALID_CLAIM_RISK = {"low", "medium", "high"}

# The original 5, plus edit_chapter (2026-08-01 — backfilling an
# existing chapter's employer field needed a real edit path; add_chapter
# alone can only ever append, never update an existing id) — all live in
# master_inventory.yaml, validated against get_chapters()'s
# fact_pool/bullet_pool.
_MASTER_INVENTORY_CHANGE_TYPES = {
    "add_fact", "add_bullet", "add_chapter", "edit_chapter", "edit_fact", "edit_bullet",
    # Narrative arcs (2026-08-05) — synthesized multi-fact connective
    # narratives, stored as a flat top-level list (see
    # pipeline/inventory.py's get_all_arcs), not chapter-pool-keyed like
    # facts/bullets.
    "add_arc", "edit_arc",
}

# Added for the promotion mechanism (internal design notes (not in this public copy) §9.9) —
# these write to role_families.yaml, skills_pool.yaml, and
# forbidden_claims.yaml respectively, not master_inventory.yaml. Sibling
# copy of this key-field map lives in master_update_applier.py, which
# imports it from here rather than redefining it — same concept, one
# source, matching the pattern fixed elsewhere in this codebase's
# per-user audit rather than reproducing it.
CLAIM_BOUNDARY_KEY_FIELDS = {
    "forbidden_claims": "claim",
    "claimable_fundamentals": "tool",
    "approved_rewrites": "risky_claim",
}

VALID_CHANGE_TYPES = _MASTER_INVENTORY_CHANGE_TYPES | {
    "add_role_family", "edit_role_family",
    "add_skill", "edit_skill",
    "add_claim_boundary", "edit_claim_boundary",
    "add_resume_config", "edit_resume_config",
    "edit_identity",
    # licenses: is a single top-level flat list, not id-based — same
    # shape/treatment as edit_identity, not the _MASTER_INVENTORY_CHANGE_TYPES
    # id/title-based group.
    "edit_licenses",
}

# The 2 fixed metadata keys in role_families.yaml — every other top-level
# key is a real role family entry. Confirmed against the real skeleton
# (_ROLE_FAMILIES_SKELETON in master_update_applier.py) and real user
# files — never a role-family name itself.
_ROLE_FAMILIES_METADATA_KEYS = {"classification_rules", "field_weights"}


# ==============================================================================
# RESULT HELPERS
# ==============================================================================

def _err(check: str, message: str, field: str = None) -> dict:
    return {"severity": "error", "check": check, "message": message, "field": field}


def _warn(check: str, message: str, field: str = None) -> dict:
    return {"severity": "warning", "check": check, "message": message, "field": field}


# ==============================================================================
# CHECK FUNCTIONS
# ==============================================================================

def _check_yaml_serializable(entry: dict) -> list[dict]:
    """Check (a) — entry must be YAML-serializable without errors."""
    issues = []
    try:
        yaml.dump(entry, allow_unicode=True)
    except Exception as e:
        issues.append(_err("yaml_serializable", f"Entry cannot be serialized to YAML: {e}"))
    return issues


def _check_required_fields(entry: dict, change_type: str) -> list[dict]:
    """Check (b) — required fields by change type.

    The blanket id/title requirement only applies to the original 5
    master_inventory.yaml change types — role_family/skill/claim_boundary
    entries use their own natural keys (family_key, display_phrase, the
    claim_boundary_type-specific field) instead of id/title, and each gets
    its own required-field block below.
    """
    issues = []

    if change_type in _MASTER_INVENTORY_CHANGE_TYPES:
        entry_id = entry.get("id", "").strip()
        if not entry_id:
            issues.append(_err("required_fields", "Field 'id' is required and cannot be empty.", "id"))
        # Chapters use 'label' as their display field, not 'title' — every
        # real hand-authored chapter (see users/joe.whitfield/inventory/
        # master_inventory.yaml's chapters:) has id/label/bullet_pool/
        # fact_pool/display_order, never a 'title' key. The blanket title
        # check below only applies to facts/bullets, which do use 'title'.
        if change_type not in ("add_chapter", "edit_chapter"):
            title = entry.get("title", "").strip()
            if not title:
                issues.append(_err("required_fields", "Field 'title' is required and cannot be empty.", "title"))

    if change_type == "add_fact":
        if not entry.get("verified_facts"):
            issues.append(_err("required_fields",
                               "Fact sections require at least one 'verified_facts' entry.", "verified_facts"))
        if not entry.get("mechanism_arc", "").strip():
            issues.append(_warn("required_fields",
                                "Fact sections should have a 'mechanism_arc' describing the story.", "mechanism_arc"))

    if change_type in ("add_bullet", "edit_bullet"):
        if not entry.get("bullet", "").strip():
            issues.append(_err("required_fields", "Bullet text ('bullet') cannot be empty.", "bullet"))
        if not entry.get("source_facts"):
            issues.append(_err("required_fields",
                               "Bullets must reference at least one source fact via 'source_facts'.", "source_facts"))

    if change_type in ("add_arc", "edit_arc"):
        source_facts = entry.get("source_facts") or []
        if len(source_facts) < 2:
            issues.append(_err("required_fields",
                               "Arcs must reference at least 2 source facts via 'source_facts' — "
                               "a single fact isn't an arc, it's just a fact.", "source_facts"))
        if not entry.get("connective_synthesis", "").strip():
            issues.append(_err("required_fields",
                               "Arcs require 'connective_synthesis' describing the throughline "
                               "between the selected facts.", "connective_synthesis"))
        if not entry.get("chapter_id", "").strip():
            issues.append(_err("required_fields",
                               "Arcs require 'chapter_id' — arcs are constrained to facts within "
                               "one chapter.", "chapter_id"))

    if change_type in ("add_chapter", "edit_chapter"):
        for field in ("bullet_pool", "fact_pool"):
            if not entry.get(field, "").strip():
                issues.append(_err("required_fields", f"Chapter requires field '{field}'.", field))
        if entry.get("display_order") is None:
            issues.append(_err("required_fields", "Chapter requires 'display_order' (integer).", "display_order"))

    if change_type in ("add_role_family", "edit_role_family"):
        if not entry.get("family_key", "").strip():
            issues.append(_err("required_fields", "role_family entries require 'family_key'.", "family_key"))
        family_data = entry.get("family_data")
        if not isinstance(family_data, dict) or not family_data:
            issues.append(_err("required_fields",
                               "role_family entries require a non-empty 'family_data' dict.", "family_data"))
        elif not family_data.get("type"):
            issues.append(_err("required_fields", "family_data requires 'type' (parent/sub).", "family_data.type"))

    if change_type in ("add_resume_config", "edit_resume_config"):
        if not entry.get("role_family_key", "").strip():
            issues.append(_err("required_fields", "resume_config entries require 'role_family_key'.", "role_family_key"))
        chapter_weights = entry.get("chapter_weights")
        if not isinstance(chapter_weights, dict) or not chapter_weights:
            issues.append(_err("required_fields",
                               "resume_config entries require a non-empty 'chapter_weights' dict.", "chapter_weights"))
        else:
            for chapter_id, weights in chapter_weights.items():
                if not isinstance(weights, dict):
                    issues.append(_err("required_fields",
                                       f"chapter_weights['{chapter_id}'] must be a dict.", "chapter_weights"))
                    continue
                for field in ("multiplier", "include_threshold", "min_if_included", "max_bullets"):
                    if weights.get(field) is None:
                        issues.append(_err("required_fields",
                                           f"chapter_weights['{chapter_id}'] requires '{field}'.",
                                           f"chapter_weights.{chapter_id}.{field}"))

    if change_type in ("add_skill", "edit_skill"):
        if not entry.get("display_phrase", "").strip():
            issues.append(_err("required_fields", "skill entries require 'display_phrase'.", "display_phrase"))

    if change_type == "edit_identity":
        # Structurally different from every other change_type here —
        # identity is a single top-level dict in master_inventory.yaml,
        # not a list of matchable entries, and every field is
        # genuinely optional (partial-merge, matching the existing
        # PATCH /profile/identity request shape). No blanket id/title
        # check applies. Only real requirement: don't accept a
        # completely empty update — that's a no-op worth surfacing,
        # not silently succeeding at nothing.
        if not entry:
            issues.append(_err("required_fields", "At least one identity field must be provided."))

    if change_type in ("add_claim_boundary", "edit_claim_boundary"):
        cb_type = entry.get("claim_boundary_type")
        if cb_type not in CLAIM_BOUNDARY_KEY_FIELDS:
            issues.append(_err("required_fields",
                               f"claim_boundary_type must be one of {sorted(CLAIM_BOUNDARY_KEY_FIELDS)}.",
                               "claim_boundary_type"))
        else:
            key_field = CLAIM_BOUNDARY_KEY_FIELDS[cb_type]
            key_value = entry.get(key_field)
            if not (isinstance(key_value, str) and key_value.strip()):
                issues.append(_err("required_fields",
                                   f"claim_boundary_type '{cb_type}' entries require field '{key_field}'.",
                                   key_field))

    return issues


def _check_duplicate_ids(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Check (c) — no duplicate IDs within any section or across bullet pools."""
    issues = []
    entry_id = entry.get("id", "").strip()
    if not entry_id:
        return issues

    # Scan all known ID-bearing sections
    def _collect_ids(obj: Any, path: str = "") -> list[tuple[str, str]]:
        found = []
        if isinstance(obj, dict):
            if "id" in obj and isinstance(obj["id"], str):
                found.append((obj["id"], path))
            for k, v in obj.items():
                found.extend(_collect_ids(v, f"{path}.{k}" if path else k))
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                found.extend(_collect_ids(item, f"{path}[{i}]"))
        return found

    all_ids = _collect_ids(inv)
    matching = [(existing_id, path) for existing_id, path in all_ids if existing_id == entry_id]

    # For edits it's expected the ID already exists in one location
    if change_type.startswith("edit_"):
        if len(matching) > 1:
            issues.append(_err("duplicate_id",
                               f"ID '{entry_id}' exists in multiple locations: "
                               f"{[p for _, p in matching]}. Cannot safely edit.",
                               "id"))
    else:
        if matching:
            issues.append(_err("duplicate_id",
                               f"ID '{entry_id}' already exists at: {matching[0][1]}. "
                               "Choose a unique ID.",
                               "id"))
    return issues


def _check_duplicate_family_key(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Duplicate check for role_family entries — keyed by top-level family_key, not id."""
    if change_type not in ("add_role_family", "edit_role_family"):
        return []
    family_key = entry.get("family_key", "").strip()
    if not family_key:
        return []
    exists = family_key in inv
    if change_type == "add_role_family" and exists:
        return [_err("duplicate_id", f"Role family '{family_key}' already exists.", "family_key")]
    if change_type == "edit_role_family" and not exists:
        return [_err("duplicate_id", f"Role family '{family_key}' does not exist — cannot edit.", "family_key")]
    return []


def _check_duplicate_resume_config(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Duplicate check for resume_config entries — keyed by role_family_key
    inside chapter_multipliers, same upsert-shaped structure as role_family
    (dict-keyed-by-string, not a list)."""
    if change_type not in ("add_resume_config", "edit_resume_config"):
        return []
    role_family_key = entry.get("role_family_key", "").strip()
    if not role_family_key:
        return []
    exists = role_family_key in (inv.get("chapter_multipliers") or {})
    if change_type == "add_resume_config" and exists:
        return [_err("duplicate_id",
                     f"resume_config already has weights for role family '{role_family_key}'.",
                     "role_family_key")]
    if change_type == "edit_resume_config" and not exists:
        return [_err("duplicate_id",
                     f"resume_config has no existing weights for role family '{role_family_key}' — cannot edit.",
                     "role_family_key")]
    return []


def _check_resume_config_references(entry: dict, change_type: str, user_id: str | None) -> list[dict]:
    """
    resume_config is the first candidate_type that references entries in
    TWO other Layer 1 files (role_families.yaml's role_family_key,
    master_inventory.yaml's chapter ids) rather than just checking
    duplicates within its own file. Safe to check against real disk state
    here (not same-session context) because _CANDIDATE_TYPE_ORDER
    (pipeline/onboarding_promotion.py) guarantees role_family and chapter
    candidates are already promoted before resume_config ever is.

    Also checks the 4 numeric fields are within sane bounds — same
    "compute the answer in code" principle as every other deterministic
    check in this pipeline, not trusting the model's own arithmetic.
    """
    if change_type not in ("add_resume_config", "edit_resume_config"):
        return []
    issues = []

    role_family_key = entry.get("role_family_key", "").strip()
    if role_family_key:
        role_families_path = get_user_config_path(user_id, "role_families")
        real_families = {}
        if role_families_path.exists():
            with open(role_families_path, "r", encoding="utf-8") as f:
                role_families_data = yaml.safe_load(f) or {}
            real_families = {
                k: v for k, v in role_families_data.items() if k not in _ROLE_FAMILIES_METADATA_KEYS
            }
        if role_family_key not in real_families:
            issues.append(_err("role_family_exists",
                               f"role_family_key '{role_family_key}' does not exist — propose the role family first.",
                               "role_family_key"))

    chapter_weights = entry.get("chapter_weights")
    if isinstance(chapter_weights, dict):
        real_chapter_ids = {c.get("id") for c in get_chapters(user_id=user_id)}
        for chapter_id, weights in chapter_weights.items():
            if chapter_id not in real_chapter_ids:
                issues.append(_err("chapter_id_exists",
                                   f"chapter_weights references unknown chapter '{chapter_id}'.",
                                   "chapter_weights"))
            if not isinstance(weights, dict):
                continue
            multiplier = weights.get("multiplier")
            if multiplier is not None and not (0.5 <= multiplier <= 2.0):
                issues.append(_err("resume_config_bounds",
                                   f"chapter_weights['{chapter_id}'].multiplier ({multiplier}) "
                                   "must be between 0.5 and 2.0.", "chapter_weights"))
            threshold = weights.get("include_threshold")
            if threshold is not None and not (0 <= threshold <= 100):
                issues.append(_err("resume_config_bounds",
                                   f"chapter_weights['{chapter_id}'].include_threshold ({threshold}) "
                                   "must be between 0 and 100.", "chapter_weights"))
            min_included = weights.get("min_if_included")
            max_bullets = weights.get("max_bullets")
            if min_included is not None and max_bullets is not None and min_included > max_bullets:
                issues.append(_err("resume_config_bounds",
                                   f"chapter_weights['{chapter_id}'].min_if_included ({min_included}) "
                                   f"cannot exceed max_bullets ({max_bullets}).", "chapter_weights"))

    return issues


def _check_duplicate_skill(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Duplicate check for skill entries — keyed by display_phrase, not id."""
    if change_type not in ("add_skill", "edit_skill"):
        return []
    display_phrase = entry.get("display_phrase", "").strip()
    if not display_phrase:
        return []
    existing = {s.get("display_phrase") for s in (inv.get("skills") or [])}
    if change_type == "add_skill" and display_phrase in existing:
        return [_err("duplicate_id", f"Skill '{display_phrase}' already exists.", "display_phrase")]
    if change_type == "edit_skill" and display_phrase not in existing:
        return [_err("duplicate_id", f"Skill '{display_phrase}' does not exist — cannot edit.", "display_phrase")]
    return []


def _check_duplicate_claim_boundary(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Duplicate check for claim_boundary entries — keyed by the type-specific natural key."""
    if change_type not in ("add_claim_boundary", "edit_claim_boundary"):
        return []
    cb_type = entry.get("claim_boundary_type")
    key_field = CLAIM_BOUNDARY_KEY_FIELDS.get(cb_type)
    if not key_field:
        return []  # missing/invalid claim_boundary_type already flagged by required_fields
    key_value = entry.get(key_field)
    if not (isinstance(key_value, str) and key_value.strip()):
        return []
    existing = {item.get(key_field) for item in (inv.get(cb_type) or [])}
    if change_type == "add_claim_boundary" and key_value in existing:
        return [_err("duplicate_id", f"{cb_type} entry with {key_field}='{key_value}' already exists.", key_field)]
    if change_type == "edit_claim_boundary" and key_value not in existing:
        return [_err("duplicate_id",
                     f"{cb_type} entry with {key_field}='{key_value}' does not exist — cannot edit.", key_field)]
    return []


def _load_target_inventory(change_type: str, user_id: str | None) -> dict:
    """
    Load whichever file this change_type's checks need to read against.
    The original 5 change types validate against master_inventory.yaml
    (via the cached, per-user _load_inventory). The 3 promotion-mechanism
    additions each validate against their own Layer 1 file instead — a
    plain, uncached read via config_loader's path resolver, since these
    are far less frequently read than master_inventory.yaml and don't
    need the same caching discipline.
    """
    if change_type in _MASTER_INVENTORY_CHANGE_TYPES:
        return _load_inventory(user_id)

    if change_type in ("add_role_family", "edit_role_family"):
        stem = "role_families"
    elif change_type in ("add_skill", "edit_skill"):
        stem = "skills_pool"
    elif change_type in ("add_claim_boundary", "edit_claim_boundary"):
        stem = "forbidden_claims"
    elif change_type in ("add_resume_config", "edit_resume_config"):
        stem = "resume_config"
    else:
        return {}

    path = get_user_config_path(user_id, stem)
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


_CANDIDATE_TYPE_ADD_CHANGE_TYPE = {
    "chapter": "add_chapter", "fact": "add_fact", "bullet": "add_bullet",
    "role_family": "add_role_family", "skill": "add_skill", "claim_boundary": "add_claim_boundary",
    "resume_config": "add_resume_config",
}


def get_existing_entry(candidate_type: str, proposed_content: dict, user_id: str) -> dict | None:
    """
    Look up the real existing entry with the same identity as
    proposed_content — used to tell a true duplicate (same identity,
    same content) apart from a real conflict (same identity, different
    content), which a bare duplicate_id error can't distinguish on its
    own (internal design notes (not in this public copy) §1). Mirrors each
    _check_duplicate_* function's own matching logic, since that's the
    real ground truth for what "the same identity" means per
    candidate_type — not a separate, possibly-drifting definition.
    """
    change_type = _CANDIDATE_TYPE_ADD_CHANGE_TYPE.get(candidate_type)
    if change_type is None:
        return None
    inv = _load_target_inventory(change_type, user_id)

    if candidate_type in ("chapter", "fact", "bullet"):
        target_id = proposed_content.get("id")
        if not target_id:
            return None

        def _find_by_id(obj: Any) -> dict | None:
            if isinstance(obj, dict):
                if obj.get("id") == target_id:
                    return obj
                for v in obj.values():
                    found = _find_by_id(v)
                    if found is not None:
                        return found
            elif isinstance(obj, list):
                for item in obj:
                    found = _find_by_id(item)
                    if found is not None:
                        return found
            return None

        return _find_by_id(inv)

    if candidate_type == "role_family":
        family_key = proposed_content.get("family_key")
        family_data = inv.get(family_key)
        return {"family_key": family_key, "family_data": family_data} if family_data else None

    if candidate_type == "skill":
        display_phrase = proposed_content.get("display_phrase")
        for s in inv.get("skills", []) or []:
            if s.get("display_phrase") == display_phrase:
                return s
        return None

    if candidate_type == "claim_boundary":
        cb_type = proposed_content.get("claim_boundary_type")
        key_field = CLAIM_BOUNDARY_KEY_FIELDS.get(cb_type)
        if not key_field:
            return None
        key_value = proposed_content.get(key_field)
        for item in inv.get(cb_type, []) or []:
            if item.get(key_field) == key_value:
                return item
        return None

    if candidate_type == "resume_config":
        # Found live (2026-07-31): missing here entirely meant every
        # resume_config candidate that reached duplicate detection (a
        # true, byte-identical re-confirmation of an already-promoted
        # role family's weights, harmless on its own) fell through to
        # this function's final `return None` — get_existing_entry()
        # returning None made the caller (api/routers/agentic_chat.py's
        # promotion classification) treat every one as a real conflict
        # needing a human decision, never a true duplicate to
        # auto-skip, even when nothing had actually changed. Same
        # dict-keyed-by-string shape as role_family above.
        role_family_key = proposed_content.get("role_family_key")
        chapter_weights = (inv.get("chapter_multipliers") or {}).get(role_family_key)
        return {"role_family_key": role_family_key, "chapter_weights": chapter_weights} if chapter_weights else None

    return None


def _check_source_facts_exist(entry: dict, change_type: str, inv: dict, user_id: str | None) -> list[dict]:
    """Check (d) — source_facts references exist in inventory.

    Reads fact IDs via get_all_facts(), which walks this user's own
    chapters: list rather than three hardcoded domain section names —
    a different user's fact sections live under entirely different keys.
    Extended to add_arc/edit_arc (2026-08-05) — arcs reference facts via
    the same 'source_facts' field, same real risk of a stale/typo'd id.
    """
    issues = []
    if change_type not in ("add_bullet", "edit_bullet", "add_arc", "edit_arc"):
        return issues

    source_facts = entry.get("source_facts", [])
    if not source_facts:
        return issues

    all_fact_ids = {f["id"] for f in get_all_facts(user_id=user_id) if f.get("id")}

    for ref in source_facts:
        if ref not in all_fact_ids:
            issues.append(_err("source_facts_exist",
                               f"source_facts reference '{ref}' not found in any experience section. "
                               "Add the fact section first, or correct the ID.",
                               "source_facts"))
    return issues


def _check_theme_rationale_consistency(entry: dict, change_type: str) -> list[dict]:
    """
    Check — theme_rationale's keys must exactly match themes' contents,
    whenever both are present on a fact or bullet. Self-Serve Profile
    Agent Phase 2 (2C)'s atomicity rule ("a reason only ever exists for
    a theme that's actually still assigned") only holds if something
    actually enforces it — without this check it's just a convention a
    caller could get wrong. Blocking, not a warning: a mismatch here
    means the record is internally inconsistent, not just worth a
    second look. Extended to add_bullet/edit_bullet (2026-08-03,
    2A-bullets) when bullet-drafting started writing theme_rationale
    too — same invariant, same risk, no reason to enforce it for facts
    only. Extended again to add_arc/edit_arc (2026-08-05) — arcs carry
    themes too, since they're scored via the same score_bullet_relevance
    mechanism bullets use (internal design notes (not in this public copy)'s Narrative Arc Synthesis design).
    """
    if change_type not in ("add_fact", "edit_fact", "add_bullet", "edit_bullet", "add_arc", "edit_arc"):
        return []
    themes = entry.get("themes")
    rationale = entry.get("theme_rationale")
    if themes is None or rationale is None:
        return []

    theme_set = set(themes)
    rationale_keys = set(rationale.keys())
    if theme_set != rationale_keys:
        missing = theme_set - rationale_keys
        extra = rationale_keys - theme_set
        detail = []
        if missing:
            detail.append(f"no rationale for: {sorted(missing)}")
        if extra:
            detail.append(f"stale rationale for themes no longer assigned: {sorted(extra)}")
        return [_err("theme_rationale_consistency",
                     "theme_rationale must have exactly one entry per theme in `themes` — " + "; ".join(detail),
                     "theme_rationale")]
    return []


def _check_fact_dependents(entry: dict, change_type: str, user_id: str | None) -> list[dict]:
    """Check — warn (never block) when correcting a fact that real bullets
    or arcs still cite via source_facts. Deterministic and 100% computable
    (unlike the LLM-advisory checks, which judge contradiction/duplication/
    scope — a dependency count needs no model opinion), so it belongs
    here, not in run_llm_advisory(). Not blocking: the correction may be
    exactly right; this just makes the blast radius visible before it
    applies. Scoped to edit_fact for now — will also apply once a
    delete_fact change type exists (internal design notes (not in this public copy)'s "No Deletion/Removal
    Path" entry).

    Extended to arcs (2026-08-05) — a fact cited only by a stored arc
    (never a bullet) could previously be edited/retired with zero
    warning, a real gap flagged in internal design notes (not in this public copy)'s Narrative Arc Synthesis
    design before arcs existed. Same get_..._by_source_fact pattern, not
    a new mechanism.
    """
    if change_type != "edit_fact":
        return []

    fact_id = entry.get("id", "")
    if not fact_id:
        return []

    from pipeline.inventory import get_bullets_by_source_fact, get_arcs_by_source_fact
    dependents = get_bullets_by_source_fact(fact_id, user_id=user_id)
    arc_dependents = get_arcs_by_source_fact(fact_id, user_id=user_id)

    issues = []
    if dependents:
        titles = ", ".join(b.get("title", b.get("id", "")) for b in dependents)
        issues.append(_warn("fact_has_dependents",
                      f"This fact is cited by {len(dependents)} resume bullet(s): {titles}. "
                      "They won't update automatically — review them after this change.",
                      "id"))
    if arc_dependents:
        titles = ", ".join(a.get("title", a.get("id", "")) for a in arc_dependents)
        issues.append(_warn("fact_has_dependents",
                      f"This fact is cited by {len(arc_dependents)} story arc(s): {titles}. "
                      "They won't update automatically — review them after this change.",
                      "id"))
    return issues


def _check_chapter_ids_exist(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Check (e) — for bullets, verify any chapter_id field references a real chapter."""
    issues = []
    chapter_id = entry.get("chapter_id")
    if not chapter_id:
        return issues

    chapters = inv.get("chapters", [])
    chapter_ids = {ch.get("id") for ch in chapters if ch.get("id")}
    if chapter_id not in chapter_ids:
        issues.append(_err("chapter_id_exists",
                           f"chapter_id '{chapter_id}' not found in chapters list. "
                           f"Known chapters: {sorted(chapter_ids)}",
                           "chapter_id"))
    return issues


def _check_bullet_pool_keys(entry: dict, change_type: str, inv: dict) -> list[dict]:
    """Check (f) — for new chapters, bullet_pool key must exist under resume_bullets."""
    issues = []
    if change_type != "add_chapter":
        return issues

    bullet_pool = entry.get("bullet_pool", "").strip()
    if not bullet_pool:
        return issues  # caught by required_fields check

    resume_bullets = inv.get("resume_bullets", {})
    if bullet_pool not in resume_bullets:
        issues.append(_warn("bullet_pool_key",
                            f"bullet_pool '{bullet_pool}' does not yet exist under resume_bullets. "
                            "It will be created as an empty pool — add bullets via the Inventory editor.",
                            "bullet_pool"))
    return issues


def _check_forbidden_claims(entry: dict, user_id: str | None) -> list[dict]:
    """Check (g) — no forbidden claim terms in any string field, for this user."""
    issues = []
    try:
        forbidden = get_forbidden_claims(user_id)
    except Exception:
        return []  # graceful degradation if config unavailable

    # Flatten all string values in entry
    def _strings(obj: Any) -> list[str]:
        if isinstance(obj, str):
            return [obj]
        if isinstance(obj, list):
            return [s for item in obj for s in _strings(item)]
        if isinstance(obj, dict):
            return [s for v in obj.values() for s in _strings(v)]
        return []

    # Exclude "avoid" — its entire purpose is to document the exact
    # forbidden phrase as a warning ("Do not say X"), so scanning it
    # structurally guarantees a false positive on well-formed data
    # (found live 2026-08-03, Self-Serve Profile Agent Phase 1 item 5
    # backfill: blocked 3 of Joe's real facts whose own avoid lists
    # named the term they exist to warn against). "theme_rationale" gets
    # the same exclusion pre-emptively (Phase 2, 2C) — it's UI-only
    # investigation text that can legitimately reference the exact term
    # it's clarifying isn't a claim, the same shape as the avoid bug.
    scan_entry = {k: v for k, v in entry.items() if k not in ("avoid", "theme_rationale")}
    all_text = " ".join(_strings(scan_entry)).lower()
    for claim in forbidden:
        if claim.lower() in all_text:
            issues.append(_err("forbidden_claims",
                               f"Forbidden claim term found: '{claim}'. "
                               "Remove or rephrase before applying.",
                               None))
    return issues


def _check_colon_space_patterns(entry: dict) -> list[dict]:
    """Check (h) — flag YAML colon-space patterns in string values that could break parsing."""
    issues = []

    def _check_str(s: str, field: str):
        # Detect ': ' in the middle of a line in a multi-line string — can break YAML
        for i, line in enumerate(s.splitlines()):
            stripped = line.strip()
            # Exclude lines that are clearly YAML keys (at start of a mapping)
            if ": " in stripped and not stripped.startswith("#"):
                # If it appears in a bullet or fact text, it's likely fine as prose
                # Flag only if it looks like it could be misinterpreted as a YAML key
                if stripped.count(": ") >= 2:
                    issues.append(_warn("colon_space_pattern",
                                        f"Field '{field}' line {i+1} contains multiple ': ' patterns. "
                                        "Verify YAML does not misparse this as a mapping key.",
                                        field))
                    break

    def _scan(obj: Any, path: str = ""):
        if isinstance(obj, str):
            _check_str(obj, path)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                _scan(v, f"{path}.{k}" if path else k)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                _scan(item, f"{path}[{i}]")

    _scan(entry)
    return issues


def _check_claim_risk_enum(entry: dict) -> list[dict]:
    """Check (i) — claim_risk must be low / medium / high if present."""
    issues = []
    cr = entry.get("claim_risk")
    if cr is not None and str(cr).lower() not in VALID_CLAIM_RISK:
        issues.append(_err("claim_risk_enum",
                           f"claim_risk '{cr}' is not valid. Must be one of: {sorted(VALID_CLAIM_RISK)}.",
                           "claim_risk"))
    return issues


def _check_empty_required_strings(entry: dict, change_type: str) -> list[dict]:
    """Check (j) — no empty strings in fields that semantically require content."""
    issues = []
    semantic_required = {
        "add_fact": ["id", "title"],
        "edit_fact": ["id", "title"],
        "add_bullet": ["id", "title", "bullet"],
        "edit_bullet": ["id", "title", "bullet"],
        "add_arc": ["id", "title", "chapter_id", "connective_synthesis"],
        "edit_arc": ["id", "title", "chapter_id", "connective_synthesis"],
        "add_chapter": ["id", "label", "bullet_pool", "fact_pool"],
        "edit_chapter": ["id", "label", "bullet_pool", "fact_pool"],
        "add_role_family": ["family_key"],
        "edit_role_family": ["family_key"],
        "add_skill": ["display_phrase"],
        "edit_skill": ["display_phrase"],
        "add_claim_boundary": ["claim_boundary_type"],
        "edit_claim_boundary": ["claim_boundary_type"],
        "add_resume_config": ["role_family_key"],
        "edit_resume_config": ["role_family_key"],
    }
    fields = semantic_required.get(change_type, ["id", "title"])
    for field in fields:
        val = entry.get(field)
        if isinstance(val, str) and not val.strip():
            issues.append(_err("empty_required_string",
                               f"Field '{field}' cannot be an empty string.",
                               field))
    return issues


def _check_bullet_length(entry: dict, change_type: str, user_id: str | None) -> list[dict]:
    """Check (k) — bullet length against this user's resolved format
    shape, at creation/edit time rather than only catching it later at
    Draft-1 render time. Per the resume format spec (removed from this public copy):
    "this should have caught his own bullets already" — no length check
    existed anywhere in the add_bullet/edit_bullet path before this.
    Warning-level, matching the severity of the equivalent check in
    resume_writer.py's build_bullet_draft() — this is new advisory
    coverage on a path that never enforced length before, not a new hard
    block that could break an existing workflow."""
    if change_type not in ("add_bullet", "edit_bullet"):
        return []

    bullet_text = (entry.get("bullet") or "").strip()
    if not bullet_text:
        return []  # empty bullet text is already covered by required_fields

    label_text = (entry.get("label") or "").strip()

    try:
        style = get_effective_style(user_id)
    except Exception:
        return []  # graceful degradation if config unavailable

    if style.bullet_length_shape == "unified":
        total_words = count_words(label_text) + count_words(bullet_text)
        total_chars = count_chars(label_text) + count_chars(bullet_text)
        if total_words > style.bullet_unified_max_words or total_chars > style.bullet_unified_max_chars:
            return [_warn("bullet_length",
                          f"Bullet (label+body) is {total_words} words / {total_chars} chars. "
                          f"Target for this format is {style.bullet_unified_max_words} words / "
                          f"{style.bullet_unified_max_chars} chars.",
                          "bullet")]
        return []

    # label_body_split shape (every user today, and Joe until his config
    # opts into the v2 preset). Mirrors build_bullet_draft()'s own
    # colon-split logic exactly — without an explicit 'label' field, the
    # whole bullet counts as body, same as at render time.
    if label_text:
        label_for_check, body_for_check = label_text, bullet_text
    else:
        label_for_check, body_for_check = split_bullet(bullet_text)
        if not label_for_check:
            body_for_check = bullet_text

    issues = []
    body_words = count_words(body_for_check)
    body_chars = count_chars(body_for_check)
    if (body_words > FORMAT_CONTRACT["bullet_body_max_words"] or
            body_chars > FORMAT_CONTRACT["bullet_body_max_chars"]):
        issues.append(_warn("bullet_length",
                            f"Bullet body is {body_words} words / {body_chars} chars. "
                            f"Max is {FORMAT_CONTRACT['bullet_body_max_words']} words / "
                            f"{FORMAT_CONTRACT['bullet_body_max_chars']} chars.",
                            "bullet"))

    label_words = count_words(label_for_check)
    if label_words > FORMAT_CONTRACT["bullet_label_max_words"]:
        issues.append(_warn("bullet_length",
                            f"Bullet label is {label_words} words. Max is "
                            f"{FORMAT_CONTRACT['bullet_label_max_words']}.",
                            "label"))
    return issues


# ==============================================================================
# MAIN VALIDATOR
# ==============================================================================

def validate_inventory_change(entry: dict, change_type: str, user_id: str | None = None) -> dict:
    """
    Run all deterministic validation checks on a proposed inventory change,
    against a specific user's inventory. Every check below reads that
    user's own chapters/fact_pool/bullet_pool structure — there is no
    default user here, since validating against the wrong person's
    inventory would pass/fail checks against data that isn't even theirs.

    Args:
        entry:       The proposed YAML entry as a Python dict.
        change_type: One of VALID_CHANGE_TYPES.
        user_id:     Which user's inventory to validate against.

    Returns:
        {
          "passed": bool,
          "errors": list[dict],       # blocking — must fix before apply
          "warnings": list[dict],     # advisory — user can acknowledge
          "check_results": dict,      # per-check name → "pass" | "error" | "warning"
        }
    """
    if change_type not in VALID_CHANGE_TYPES:
        return {
            "passed": False,
            "errors": [_err("change_type", f"Unknown change_type '{change_type}'. "
                            f"Must be one of: {sorted(VALID_CHANGE_TYPES)}")],
            "warnings": [],
            "check_results": {},
        }

    inv = _load_target_inventory(change_type, user_id)

    all_issues: list[dict] = []
    all_issues += _check_yaml_serializable(entry)
    all_issues += _check_required_fields(entry, change_type)
    all_issues += _check_duplicate_ids(entry, change_type, inv)
    all_issues += _check_duplicate_family_key(entry, change_type, inv)
    all_issues += _check_duplicate_skill(entry, change_type, inv)
    all_issues += _check_duplicate_claim_boundary(entry, change_type, inv)
    all_issues += _check_duplicate_resume_config(entry, change_type, inv)
    all_issues += _check_resume_config_references(entry, change_type, user_id)
    all_issues += _check_source_facts_exist(entry, change_type, inv, user_id)
    all_issues += _check_fact_dependents(entry, change_type, user_id)
    all_issues += _check_theme_rationale_consistency(entry, change_type)
    all_issues += _check_chapter_ids_exist(entry, change_type, inv)
    all_issues += _check_bullet_pool_keys(entry, change_type, inv)
    all_issues += _check_forbidden_claims(entry, user_id)
    all_issues += _check_colon_space_patterns(entry)
    all_issues += _check_claim_risk_enum(entry)
    all_issues += _check_empty_required_strings(entry, change_type)
    all_issues += _check_bullet_length(entry, change_type, user_id)

    errors = [i for i in all_issues if i["severity"] == "error"]
    warnings = [i for i in all_issues if i["severity"] == "warning"]

    # Build per-check summary
    check_names = [
        "yaml_serializable", "required_fields", "duplicate_id",
        "source_facts_exist", "fact_has_dependents", "theme_rationale_consistency",
        "chapter_id_exists", "bullet_pool_key",
        "forbidden_claims", "colon_space_pattern", "claim_risk_enum",
        "empty_required_string", "role_family_exists", "resume_config_bounds",
        "bullet_length",
    ]
    check_results = {}
    for name in check_names:
        matching_errors = [i for i in errors if i["check"] == name]
        matching_warns = [i for i in warnings if i["check"] == name]
        if matching_errors:
            check_results[name] = "error"
        elif matching_warns:
            check_results[name] = "warning"
        else:
            check_results[name] = "pass"

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "check_results": check_results,
    }
