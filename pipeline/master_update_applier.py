# pipeline/master_update_applier.py
# Step 7+8 — Full inventory write sequence with deterministic + LLM advisory validation.
#
# Write sequence (every inventory change):
#   1. Deterministic validation (inventory_validator.py) — blocks on failure
#   2. LLM advisory validation (GPT-4o-mini) — advisory only, does not block
#   3. On user approval:
#      a. Serialize proposed entry to YAML in memory
#      b. Write to temp file
#      c. Parse temp file (final safety check)
#      d. Create timestamped backup
#      e. Atomic replace (rename temp → master_inventory.yaml)
#      f. Invalidate inventory cache
#      g. git add master_inventory.yaml (not auto-commit — user controls cadence)
#      h. Append to change_log.jsonl
#
# Every function takes an explicit user_id — unlike pipeline/inventory.py's
# read path, there is no silent fallback default here. This is the write
# path; a wrong-user default here would mean writing into the wrong
# person's profile, which is a worse failure mode than a read defaulting
# to the wrong data. Callers must say which user they're writing for.
#
# All four paths (inventory, backups, change log, lock) live under that
# user's own users/{user_id}/inventory/ directory — nothing here reads or
# writes a shared, cross-user location anymore.
#
# Two public entry points:
#   validate_change(entry, change_type, user_id)  → full validation report (deterministic + LLM)
#   apply_change(entry, change_type, validation_result, user_id, overrides)  → write

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import yaml
from ruamel.yaml import YAML

from pipeline.inventory import _load_inventory, invalidate_cache, get_chapters
from pipeline.inventory_validator import validate_inventory_change, CLAIM_BOUNDARY_KEY_FIELDS
from pipeline.config_loader import invalidate_user_config_cache

from pipeline.paths import get_user_dir

# Override policy: which issue types can be acknowledged and still applied
OVERRIDABLE_ISSUE_TYPES = {
    "contradiction", "supersession", "claim_inflation", "scope_mismatch",
    "duplicate_content",
}
# These always block regardless of override
NON_OVERRIDABLE_CHECKS = {
    "yaml_serializable", "required_fields", "duplicate_id",
    "forbidden_claims", "empty_required_string", "claim_risk_enum",
}

# Which physical file (users/{user_id}/inventory/{stem}.yaml) each
# change_type writes to. Added for the promotion mechanism
# (internal design notes (not in this public copy) §9.9) — originally this module only ever
# wrote to master_inventory.yaml; role_family/skill/claim_boundary
# candidates need role_families.yaml/skills_pool.yaml/forbidden_claims.yaml,
# which had no write path here at all before this.
CHANGE_TYPE_FILE = {
    "add_chapter":        "master_inventory",
    "edit_chapter":        "master_inventory",
    "add_fact":            "master_inventory",
    "edit_fact":           "master_inventory",
    "add_bullet":          "master_inventory",
    "edit_bullet":         "master_inventory",
    "add_arc":             "master_inventory",
    "edit_arc":            "master_inventory",
    "edit_identity":       "master_inventory",
    "edit_licenses":       "master_inventory",
    "add_role_family":     "role_families",
    "edit_role_family":    "role_families",
    "add_skill":           "skills_pool",
    "edit_skill":          "skills_pool",
    "add_claim_boundary":  "forbidden_claims",
    "edit_claim_boundary": "forbidden_claims",
    "add_resume_config":   "resume_config",
    "edit_resume_config":  "resume_config",
}


# ==============================================================================
# PER-USER PATH RESOLUTION
# Everything below lives under users/{user_id}/inventory/ — no shared
# cross-user location. Each user has their own backups, change log, and
# write lock, so one user's writes never contend with another's.
# ==============================================================================

def _target_path(user_id: str, file_stem: str) -> Path:
    return get_user_dir(user_id) / "inventory" / f"{file_stem}.yaml"


def _inventory_path(user_id: str) -> Path:
    """master_inventory.yaml specifically — kept as its own name since most
    callers (compute_inventory_hash, restore_backup, list_backups) are
    intentionally still scoped to just that one file."""
    return _target_path(user_id, "master_inventory")


def _backup_dir(user_id: str) -> Path:
    return get_user_dir(user_id) / "inventory" / "backups"


def _change_log_path(user_id: str) -> Path:
    return get_user_dir(user_id) / "inventory" / "change_log.jsonl"


def _lock_path(user_id: str) -> Path:
    return get_user_dir(user_id) / "inventory" / ".inventory.lock"


# ==============================================================================
# RUAMEL.YAML STRUCTURED READ/WRITE
# Replaces the old line-scanning text-splice approach (_insert_fact_entry,
# _insert_bullet_entry, etc. — removed). ruamel.yaml's round-trip mode
# preserves comments and formatting while mutating a real parsed object
# graph instead of counting indentation in raw text, which produced two
# confirmed bugs before this migration (silent no-op on an empty list,
# wrong indent depth) and — caught empirically while evaluating this
# migration — at least one silent data-loss bug already live in Joe's
# real file: a duplicate `verified_facts:` key that PyYAML's safe_load
# silently resolved by keeping only the last one. ruamel's strict
# duplicate-key detection (default here) turns that failure mode into a
# loud one going forward. See internal design notes (not in this public copy), 2026-07-27.
# ==============================================================================

def _yaml_rt() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 100000  # never auto-wrap long lines — keep content as authored
    y.indent(mapping=2, sequence=4, offset=2)  # matches this repo's existing YAML convention
    y.allow_duplicate_keys = False  # fail loudly instead of silently losing data
    return y


def _load_yaml_file(path: Path):
    yaml_rt = _yaml_rt()
    with open(path, "r", encoding="utf-8") as f:
        return yaml_rt.load(f)


def _dump_yaml_file(data, path: Path) -> None:
    yaml_rt = _yaml_rt()
    with open(path, "w", encoding="utf-8") as f:
        yaml_rt.dump(data, f)


def _dump_yaml_text(data) -> str:
    yaml_rt = _yaml_rt()
    buf = io.StringIO()
    yaml_rt.dump(data, buf)
    return buf.getvalue()


# ==============================================================================
# INVENTORY HASH
# ==============================================================================

def compute_inventory_hash(user_id: str) -> str:
    """SHA-256 hash of a user's master_inventory.yaml. Written to render metadata sidecar."""
    inv_path = _inventory_path(user_id)
    if not inv_path.exists():
        return "missing"
    with open(inv_path, "rb") as f:
        return "sha256:" + hashlib.sha256(f.read()).hexdigest()[:16]


# ==============================================================================
# WRITE LOCK
# ==============================================================================

class InventoryWriteLock:
    """
    Simple file-based lock, scoped to one user. Prevents concurrent writes
    mid-pipeline-run for that user only — a lock shared across all users
    would serialize every user's writes against each other even though
    they touch entirely different files.
    Usage:
        with InventoryWriteLock(user_id):
            ... write ...
    """

    def __init__(self, user_id: str, timeout_s: float = 10.0):
        self.user_id = user_id
        self.lock_path = _lock_path(user_id)
        self.timeout_s = timeout_s

    def __enter__(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            try:
                self.lock_path.touch(exist_ok=False)
                return self
            except FileExistsError:
                time.sleep(0.1)
        raise TimeoutError(
            f"Could not acquire inventory write lock for user '{self.user_id}' "
            f"after {self.timeout_s}s. Another process may be writing — retry "
            "in a moment."
        )

    def __exit__(self, *args):
        self.lock_path.unlink(missing_ok=True)


# ==============================================================================
# LLM ADVISORY VALIDATION (Step 8)
# GPT-4o-mini: advisory only. Does not block on issues — surfaces them for
# user resolution. Override allowed for all advisory issue types.
# ==============================================================================

_LLM_ADVISORY_PROMPT = """\
You are reviewing a proposed addition to a job application inventory YAML file.
The inventory is the source of truth for a candidate's verified experience facts,
resume bullets, and positioning claims.

Your job: identify advisory concerns only. Do NOT block — the human always
decides whether to apply. Be specific and cite existing inventory content when
flagging issues.

Proposed entry (change_type: {change_type}):
{proposed_yaml}

Related existing inventory entries:
{related_entries}

Respond with JSON only — no explanation outside the JSON block:
{{
  "verdict": "clean | conflict | supersession | inflation | scope_mismatch | duplicate",
  "issues": [
    {{
      "type": "contradiction | supersession | claim_inflation | scope_mismatch | duplicate_content",
      "description": "Specific plain-language description referencing exact existing content",
      "existing_entry_location": "section.subsection or null",
      "existing_entry_text": "Quoted text from existing entry or null",
      "resolution_options": ["replace_existing", "modify_proposed", "add_as_distinct_claim_with_note", "discard_proposed"]
    }}
  ],
  "supersession_suggestions": [
    {{
      "existing_entry_location": "...",
      "reason": "...",
      "suggested_action": "replace | archive | keep_both"
    }}
  ],
  "approved_to_apply": true
}}

If no issues: verdict = "clean", issues = [], supersession_suggestions = [], approved_to_apply = true.
Return only valid JSON. No markdown fences.
"""


def _get_related_entries(entry: dict, change_type: str, inv: dict, user_id: str) -> str:
    """Extract a compact representation of the most relevant existing inventory entries."""
    lines = []

    # For bullets: compare against sibling bullets in the same bullet_pool,
    # not the bullet's own cited source_facts. A bullet is *supposed* to
    # closely restate its source fact, so handing the LLM that fact as
    # "related content to check for duplication" flagged nearly every real
    # add_bullet/edit_bullet as a false positive (found live 2026-07-31).
    # Sibling bullets are the real duplicate-content risk this check exists
    # to catch — mirrors the add_fact/edit_fact pattern below (adjacent
    # sections from the same fact_pool).
    if change_type in ("add_bullet", "edit_bullet"):
        from pipeline.inventory import get_bullets_by_pool
        bullet_pool = entry.get("bullet_pool", "")
        entry_id = entry.get("id", "")
        siblings = get_bullets_by_pool(bullet_pool, user_id=user_id) if bullet_pool else []
        for b in siblings:
            if b.get("id") == entry_id:
                continue  # edit_bullet: exclude the bullet's own prior version
            lines.append(f"[{b.get('id')}] {b.get('title', '')}: {b.get('bullet', '')}")

    # For facts: include adjacent sections from the same fact_pool (the
    # entry must declare which pool it targets — see _resolve_section_key)
    if change_type in ("add_fact", "edit_fact"):
        fact_pool = entry.get("fact_pool", "")
        entry_id = entry.get("id", "")
        sections = inv.get(fact_pool, {}).get("sections", []) if fact_pool else []
        sample = [s for s in sections if s.get("id") != entry_id][:3]
        for sec in sample:
            lines.append(f"[{sec.get('id')}] {sec.get('title', '')}")
            for vf in (sec.get("verified_facts") or [])[:2]:
                lines.append(f"  - {vf}")

    # For skills: no branch existed here at all before this — found live
    # (2026-07-31, gap-response write-back testing) when a fabricated
    # "Enterprise B2B sales experience" skill, unrelated to the candidate's
    # entire real background, went through with zero flag, because the LLM
    # advisory was handed "(no related entries found)" and had nothing to
    # judge scope_mismatch or duplicate_content against. Existing skills
    # catch duplicates; the chapter label list gives the model enough
    # real-domain context to sanity-check plausibility.
    if change_type in ("add_skill", "edit_skill"):
        existing_skills = inv.get("skills", []) or []
        for s in existing_skills[:20]:
            phrase = s.get("display_phrase", "")
            if phrase:
                lines.append(f"[skill] {phrase}")

    # For arcs: compare against sibling arcs in the same chapter, same
    # reasoning as bullets above (siblings are the real duplicate-content
    # risk, not the arc's own source facts) — without this branch a new
    # arc would hit "(no related entries found)" and get the same
    # zero-flag gap the skills branch above was added to fix.
    if change_type in ("add_arc", "edit_arc"):
        from pipeline.inventory import get_arcs_by_chapter
        chapter_id = entry.get("chapter_id", "")
        entry_id = entry.get("id", "")
        siblings = get_arcs_by_chapter(chapter_id, user_id=user_id) if chapter_id else []
        for a in siblings:
            if a.get("id") == entry_id:
                continue  # edit_arc: exclude the arc's own prior version
            lines.append(f"[{a.get('id')}] {a.get('title', '')}: {a.get('connective_synthesis', '')}")

    # Chapter labels give scope/plausibility context for facts, skills,
    # and arcs — a claim that has nothing to do with any of the
    # candidate's real chapters is exactly the kind of scope_mismatch this
    # check exists to catch, but the model can't reason about scope with
    # zero picture of what the candidate's real domain actually is.
    if change_type in ("add_fact", "edit_fact", "add_skill", "edit_skill", "add_arc", "edit_arc"):
        from pipeline.inventory import get_chapters
        chapters = get_chapters(user_id=user_id)
        if chapters:
            lines.append("")
            lines.append("Candidate's real chapters (career domain, for scope context):")
            for c in chapters:
                label = c.get("label") or c.get("id", "")
                if label:
                    lines.append(f"- {label}")

    return "\n".join(lines[:60]) if lines else "(no related entries found)"


def run_llm_advisory(entry: dict, change_type: str, user_id: str) -> dict:
    """
    Call GPT-4o-mini for advisory validation of a proposed inventory change.
    Returns the parsed LLM advisory result dict.
    Falls back to a stub result on model error — LLM advisory is never blocking.
    """
    inv = _load_inventory(user_id=user_id)
    related = _get_related_entries(entry, change_type, inv, user_id)
    proposed_yaml = yaml.dump(entry, allow_unicode=True, default_flow_style=False)

    prompt = _LLM_ADVISORY_PROMPT.format(
        change_type=change_type,
        proposed_yaml=proposed_yaml,
        related_entries=related,
    )

    try:
        from pipeline.model_caller import call_model
        response = call_model(
            node_name="inventory_llm_advisory",
            messages=[{"role": "user", "content": prompt}],
            application_id="inventory_advisory",
            temperature_override=0.0,
            max_tokens_override=800,
        )
        raw = response.content

        # Strip markdown fences if model included them
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip().rstrip("```").strip()

        result = json.loads(raw)
        result["llm_advisory_ran"] = True
        return result

    except Exception as e:
        return {
            "verdict": "clean",
            "issues": [],
            "supersession_suggestions": [],
            "approved_to_apply": True,
            "llm_advisory_ran": False,
            "llm_advisory_error": str(e),
        }


# ==============================================================================
# FULL VALIDATION (deterministic + LLM advisory)
# ==============================================================================

def validate_change(entry: dict, change_type: str, user_id: str, run_llm: bool = True) -> dict:
    """
    Run the full validation pipeline:
      1. Deterministic checks (blocks on failure)
      2. LLM advisory (advisory only, never blocks)

    Returns:
        {
          "deterministic": {...},   # from inventory_validator
          "llm_advisory": {...},    # from run_llm_advisory
          "can_apply": bool,        # True if deterministic passes (LLM never blocks)
          "requires_acknowledgment": bool,  # True if LLM found overridable issues
        }
    """
    det = validate_inventory_change(entry, change_type, user_id=user_id)

    llm = None
    if run_llm and det["passed"]:
        llm = run_llm_advisory(entry, change_type, user_id)
    elif not run_llm:
        llm = {
            "verdict": "skipped",
            "issues": [],
            "supersession_suggestions": [],
            "approved_to_apply": True,
            "llm_advisory_ran": False,
        }
    else:
        # Deterministic failed — skip LLM (pointless to run advisory on broken entry)
        llm = {
            "verdict": "skipped_deterministic_failure",
            "issues": [],
            "supersession_suggestions": [],
            "approved_to_apply": True,
            "llm_advisory_ran": False,
        }

    llm_issues = llm.get("issues", []) if llm else []
    requires_ack = any(
        i.get("type") in OVERRIDABLE_ISSUE_TYPES for i in llm_issues
    )

    return {
        "deterministic": det,
        "llm_advisory": llm,
        "can_apply": det["passed"],
        "requires_acknowledgment": requires_ack,
    }


# ==============================================================================
# STRUCTURAL MUTATION HELPERS
# Operate on a parsed ruamel.yaml object graph, not raw text — no more
# indent-counting or line-scanning. Generic across all 5 Layer 1 files;
# each file's specific shape (flat list, nested section list, top-level
# key) is handled by the _apply_* dispatch functions below, all built on
# these few primitives.
# ==============================================================================

# Which fields are routing-only (tell this module where an entry goes,
# not persisted as a field on the entry itself) — scoped per change_type,
# not a single global blocklist. fact_pool/bullet_pool are routing
# metadata on a *fact* or *bullet* entry, but on a *chapter* entry they're
# the real, persisted definition of which pools that chapter owns —
# stripping them there would silently write a broken chapter with no
# fact_pool/bullet_pool at all.
_ROUTING_KEYS_BY_CHANGE_TYPE = {
    "add_fact": ("fact_pool",), "edit_fact": ("fact_pool",),
    "add_bullet": ("bullet_pool",), "edit_bullet": ("bullet_pool",),
    "add_claim_boundary": ("claim_boundary_type",), "edit_claim_boundary": ("claim_boundary_type",),
}


def _clone_entry_for_yaml(entry: dict, change_type: str = "") -> dict:
    """Strip only the routing keys relevant to this specific change_type."""
    routing_keys = _ROUTING_KEYS_BY_CHANGE_TYPE.get(change_type, ())
    return {k: v for k, v in entry.items() if k not in routing_keys}


def _append_list_entry(container: dict, list_key: str, entry: dict) -> None:
    """Append entry to container[list_key], creating the list if absent or empty."""
    if not container.get(list_key):
        container[list_key] = []
    container[list_key].append(entry)


def _replace_list_entry(container: dict, list_key: str, entry: dict, match_field: str, match_value: str) -> bool:
    """
    Replace the first item in container[list_key] whose match_field equals
    match_value. Returns True if a match was found and replaced, False
    otherwise — callers turn a False into a loud error rather than a
    silent no-op.
    """
    items = container.get(list_key) or []
    for i, item in enumerate(items):
        if item.get(match_field) == match_value:
            items[i] = entry
            return True
    return False


# ==============================================================================
# SECTION KEY RESOLVER
# ==============================================================================

def _resolve_section_key(entry: dict, change_type: str, user_id: str) -> tuple[str, str | None]:
    """
    Returns (top_level_key, nested_key_or_None) for insertion, resolved
    against this specific user's own chapters: definitions — never
    inferred from an ID-prefix convention (that only ever worked because
    it happened to match Joe's own naming), and never defaulted to
    another user's section names when nothing matches.

    Raises ValueError if the entry doesn't declare which pool it targets,
    or declares one that isn't one of this user's own chapters — a wrong
    guess here means silently misfiling a fact/bullet into the wrong
    section, which is worse than failing loudly.
    """
    if change_type in ("add_chapter", "edit_chapter"):
        return "chapters", None

    chapters = get_chapters(user_id=user_id)

    if change_type in ("add_fact", "edit_fact"):
        fact_pool = entry.get("fact_pool")
        valid_pools = {c["fact_pool"] for c in chapters if c.get("fact_pool")}
        if not fact_pool:
            raise ValueError(
                "add_fact/edit_fact entries must declare 'fact_pool' — which "
                f"chapter's fact section this belongs to. Valid pools for this "
                f"user: {sorted(valid_pools)}"
            )
        if fact_pool not in valid_pools:
            raise ValueError(
                f"fact_pool '{fact_pool}' does not match any chapter this user "
                f"has defined. Valid pools: {sorted(valid_pools)}"
            )
        return fact_pool, "sections"

    if change_type in ("add_bullet", "edit_bullet"):
        bullet_pool = entry.get("bullet_pool")
        valid_pools = {c["bullet_pool"] for c in chapters if c.get("bullet_pool")}
        if not bullet_pool:
            raise ValueError(
                "add_bullet/edit_bullet entries must declare 'bullet_pool' — "
                f"which chapter's bullet pool this belongs to. Valid pools for "
                f"this user: {sorted(valid_pools)}"
            )
        if bullet_pool not in valid_pools:
            raise ValueError(
                f"bullet_pool '{bullet_pool}' does not match any chapter this "
                f"user has defined. Valid pools: {sorted(valid_pools)}"
            )
        return "resume_bullets", bullet_pool

    if change_type in ("add_arc", "edit_arc"):
        # Unlike fact_pool/bullet_pool, chapter_id is NOT stripped as a
        # routing-only key (see _ROUTING_KEYS_BY_CHANGE_TYPE below) —
        # narrative_arcs is a flat top-level list, not chapter-pool-keyed,
        # so chapter_id has to stay on the entry itself for later
        # grouping (get_arcs_by_chapter). Validated the same way
        # fact_pool/bullet_pool are: must reference a real chapter.
        chapter_id = entry.get("chapter_id")
        valid_chapter_ids = {c["id"] for c in chapters if c.get("id")}
        if not chapter_id:
            raise ValueError(
                "add_arc/edit_arc entries must declare 'chapter_id' — which "
                f"chapter this arc belongs to. Valid chapters for this user: "
                f"{sorted(valid_chapter_ids)}"
            )
        if chapter_id not in valid_chapter_ids:
            raise ValueError(
                f"chapter_id '{chapter_id}' does not match any chapter this "
                f"user has defined. Valid chapters: {sorted(valid_chapter_ids)}"
            )
        return "narrative_arcs", None

    return "experience_facts", None


# ==============================================================================
# PER-FILE APPLY DISPATCH
# Each function mutates `data` (the parsed ruamel object for one file) in
# place. Raises ValueError on a problem specific to applying this change
# (e.g. an edit target that doesn't exist) — apply_change() below catches
# that and turns it into the same {"success": False, "error": ...} shape
# every other failure mode already uses.
# ==============================================================================

def _apply_fact_or_bullet_or_chapter(
    data: dict, entry: dict, change_type: str, top_key: str, nested_key: str | None
) -> None:
    clean_entry = _clone_entry_for_yaml(entry, change_type)
    old_id = entry.get("id") if change_type.startswith("edit_") else None

    if change_type == "add_chapter":
        _append_list_entry(data, "chapters", clean_entry)
    elif change_type == "edit_chapter":
        if not _replace_list_entry(data, "chapters", clean_entry, "id", old_id):
            raise ValueError(f"No existing chapter with id '{old_id}' found in 'chapters'.")
    elif change_type == "add_fact":
        section = data.setdefault(top_key, {})
        _append_list_entry(section, "sections", clean_entry)
    elif change_type == "edit_fact":
        section = data.get(top_key, {})
        if not _replace_list_entry(section, "sections", clean_entry, "id", old_id):
            raise ValueError(f"No existing fact with id '{old_id}' found in '{top_key}.sections'.")
    elif change_type == "add_bullet":
        pool = data.setdefault("resume_bullets", {})
        _append_list_entry(pool, nested_key, clean_entry)
    elif change_type == "edit_bullet":
        pool = data.get("resume_bullets", {})
        if not _replace_list_entry(pool, nested_key, clean_entry, "id", old_id):
            raise ValueError(f"No existing bullet with id '{old_id}' found in 'resume_bullets.{nested_key}'.")
    elif change_type == "add_arc":
        _append_list_entry(data, "narrative_arcs", clean_entry)
    elif change_type == "edit_arc":
        if not _replace_list_entry(data, "narrative_arcs", clean_entry, "id", old_id):
            raise ValueError(f"No existing arc with id '{old_id}' found in 'narrative_arcs'.")


def _apply_identity(data: dict, entry: dict) -> None:
    """
    master_inventory.yaml's identity: block — a single dict, not a list
    of matchable entries like every other change type in this module.
    Partial merge: only the fields present in `entry` get written,
    matching what api/routers/profile.py's PATCH /identity request
    already assumed (all fields Optional) before this had a real write
    path to actually reach.
    """
    identity = data.setdefault("identity", {})
    for key, value in entry.items():
        identity[key] = value


def _apply_licenses(data: dict, entry: dict) -> None:
    """
    master_inventory.yaml's licenses: block — a flat list of strings, not
    id-based like facts/bullets/chapters. Whole-list replace (not a
    partial merge like identity's per-field one, since there's no
    natural per-item key to merge a list of plain strings on) — same
    "replace the whole thing" shape as edit_role_family's family_data.
    """
    data["licenses"] = entry.get("licenses", [])


def _apply_role_family(data: dict, entry: dict, change_type: str) -> None:
    """role_families.yaml: each family is its own top-level key, not a list
    item — a structurally different insertion than fact/bullet/skill."""
    family_key = entry.get("family_key")
    family_data = entry.get("family_data")
    if change_type == "add_role_family":
        data[family_key] = family_data
    else:  # edit_role_family — existence already confirmed by validation
        data[family_key] = family_data


def _apply_resume_config(data: dict, entry: dict, change_type: str, user_id: str) -> None:
    """
    resume_config.yaml: chapter_multipliers is a top-level dict keyed by
    role_family_key — same structural shape as role_families.yaml's
    family_key keying, so this mirrors _apply_role_family's body exactly
    (dict-key upsert, identical for add/edit — see that function's own
    comment for why a dict-keyed file has no real add-vs-edit distinction
    at the write layer, only at the duplicate-check layer above it).

    Also ensures a real "default" bucket exists (internal design notes (not in this public copy)'s
    resume_config finding) the first time this runs for a user — one
    neutral entry per this user's current real chapters, not a single
    vague blanket value, since retriever.py's fallback
    (multipliers.get(role_family, multipliers.get("default", {}))) still
    looks up the specific chapter_id inside whichever bucket it lands on.
    Written once; never overwrites an existing "default" a human may have
    since edited.
    """
    role_family_key = entry.get("role_family_key")
    chapter_weights = entry.get("chapter_weights")
    multipliers = data.setdefault("chapter_multipliers", {})
    multipliers[role_family_key] = chapter_weights

    if "default" not in multipliers:
        from pipeline.inventory import get_chapters
        real_chapters = get_chapters(user_id=user_id)
        multipliers["default"] = {
            chapter.get("id"): {
                "multiplier": 1.0, "include_threshold": 40, "min_if_included": 1, "max_bullets": 4,
            }
            for chapter in real_chapters if chapter.get("id")
        }


def _apply_skill(data: dict, entry: dict, change_type: str) -> None:
    """skills_pool.yaml: flat list, matched by display_phrase (no id field)."""
    clean_entry = _clone_entry_for_yaml(entry, change_type)
    display_phrase = entry.get("display_phrase")
    if change_type == "add_skill":
        _append_list_entry(data, "skills", clean_entry)
    else:  # edit_skill
        if not _replace_list_entry(data, "skills", clean_entry, "display_phrase", display_phrase):
            raise ValueError(f"No existing skill with display_phrase '{display_phrase}' found.")


def _apply_claim_boundary(data: dict, entry: dict, change_type: str) -> None:
    """forbidden_claims.yaml: 3 separate lists (forbidden_claims,
    claimable_fundamentals, approved_rewrites), discriminated by
    claim_boundary_type — each with its own natural key field."""
    cb_type = entry.get("claim_boundary_type")
    key_field = CLAIM_BOUNDARY_KEY_FIELDS[cb_type]
    clean_entry = _clone_entry_for_yaml(entry, change_type)
    key_value = clean_entry.get(key_field)
    if change_type == "add_claim_boundary":
        _append_list_entry(data, cb_type, clean_entry)
    else:  # edit_claim_boundary
        if not _replace_list_entry(data, cb_type, clean_entry, key_field, key_value):
            raise ValueError(f"No existing '{cb_type}' entry with {key_field}='{key_value}' found.")


# ==============================================================================
# ATOMIC WRITE SEQUENCE
# ==============================================================================

def _write_backup(user_id: str, file_stem: str = "master_inventory") -> Path:
    backup_dir = _backup_dir(user_id)
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"{file_stem}_{timestamp}.yaml"
    shutil.copy2(_target_path(user_id, file_stem), backup_path)
    return backup_path


def _write_change_log(
    entry: dict, change_type: str, target_section: str, validation_result: dict,
    user_id: str, file_stem: str = "master_inventory",
):
    change_log_path = _change_log_path(user_id)
    change_log_path.parent.mkdir(parents=True, exist_ok=True)
    entry_key = (
        entry.get("id") or entry.get("family_key") or entry.get("display_phrase")
        or entry.get(CLAIM_BOUNDARY_KEY_FIELDS.get(entry.get("claim_boundary_type"), ""), "")
        or ""
    )
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "change_type": change_type,
        "target_file": f"{file_stem}.yaml",
        "entry_id": entry_key,
        "target_section": target_section,
        "summary": entry.get("title") or entry.get("family_key") or entry.get("display_phrase") or "",
        "deterministic_passed": validation_result.get("deterministic", {}).get("passed"),
        "llm_verdict": validation_result.get("llm_advisory", {}).get("verdict"),
        "inventory_hash_after": compute_inventory_hash(user_id) if file_stem == "master_inventory" else None,
    }
    with open(change_log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _git_add(path: Path, user_id: str):
    try:
        subprocess.run(
            ["git", "add", str(path)],
            cwd=str(get_user_dir(user_id).parent.parent),
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass  # non-fatal — the user controls commit cadence


# ==============================================================================
# MAIN APPLY FUNCTION
# ==============================================================================

def apply_change(
    entry: dict,
    change_type: str,
    validation_result: dict,
    user_id: str,
    overrides: dict = None,
) -> dict:
    """
    Apply an approved inventory change atomically, for a specific user.

    Args:
        entry:             The proposed entry dict (YAML-serializable).
        change_type:       One of VALID_CHANGE_TYPES.
        validation_result: Output of validate_change(). Must have can_apply=True.
        user_id:           Which user's inventory to write to. Required — there
                            is no default; writing to the wrong user's profile
                            is a worse failure than a read defaulting.
        overrides:         Dict of {issue_type: bool} for acknowledged LLM issues.

    Returns:
        {
          "success": bool,
          "backup_path": str,
          "target_section": str,
          "inventory_hash": str,
          "error": str or None,
        }
    """
    overrides = overrides or {}

    if change_type not in CHANGE_TYPE_FILE:
        return {"success": False, "error": f"Unknown change_type '{change_type}'."}

    file_stem = CHANGE_TYPE_FILE[change_type]
    target_path = _target_path(user_id, file_stem)

    if not validation_result.get("can_apply"):
        return {
            "success": False,
            "error": "Deterministic validation did not pass. Fix errors before applying.",
        }

    # Check that all non-clean LLM issues have been acknowledged
    llm_issues = validation_result.get("llm_advisory", {}).get("issues", [])
    unresolved = [
        i for i in llm_issues
        if i.get("type") in OVERRIDABLE_ISSUE_TYPES
        and not overrides.get(i.get("type"))
    ]
    if unresolved:
        return {
            "success": False,
            "error": (
                f"{len(unresolved)} LLM advisory issue(s) require acknowledgment before applying: "
                f"{[i.get('type') for i in unresolved]}"
            ),
        }

    top_key = nested_key = None
    if change_type == "edit_identity":
        # identity: is a single top-level dict, not a fact_pool/bullet_pool-
        # routed list entry — _resolve_section_key doesn't apply.
        target_section = "identity"
    elif change_type == "edit_licenses":
        # licenses: is a single top-level flat list, same reasoning as
        # identity above — not a fact_pool/bullet_pool-routed entry.
        target_section = "licenses"
    elif file_stem == "master_inventory":
        try:
            top_key, nested_key = _resolve_section_key(entry, change_type, user_id)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        target_section = f"{top_key}.{nested_key}" if nested_key else top_key
    else:
        target_section = file_stem

    if not target_path.exists():
        return {
            "success": False,
            "error": (
                f"{target_path.name} does not exist for user '{user_id}'. "
                "Call ensure_user_bundle_exists() before promoting any candidate."
            ),
        }

    try:
        with InventoryWriteLock(user_id):
            # --- a. Read current file as a structured, comment-preserving object ---
            data = _load_yaml_file(target_path)

            # --- b. Mutate in memory ---
            try:
                if change_type == "edit_identity":
                    _apply_identity(data, entry)
                elif change_type == "edit_licenses":
                    _apply_licenses(data, entry)
                elif file_stem == "master_inventory":
                    _apply_fact_or_bullet_or_chapter(data, entry, change_type, top_key, nested_key)
                elif file_stem == "role_families":
                    _apply_role_family(data, entry, change_type)
                elif file_stem == "skills_pool":
                    _apply_skill(data, entry, change_type)
                elif file_stem == "forbidden_claims":
                    _apply_claim_boundary(data, entry, change_type)
                elif file_stem == "resume_config":
                    _apply_resume_config(data, entry, change_type, user_id)
            except ValueError as e:
                return {"success": False, "error": str(e)}

            # --- c. Write to temp file and re-parse (final safety check) ---
            fd, tmp_path = tempfile.mkstemp(suffix=".yaml", dir=str(target_path.parent))
            try:
                modified_text = _dump_yaml_text(data)
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
                    tmp_f.write(modified_text)
                _load_yaml_file(Path(tmp_path))
            except Exception as e:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
                return {"success": False, "error": f"Write/verify failed: {e}"}

            # --- d. Backup ---
            backup_path = _write_backup(user_id, file_stem)

            # --- e. Atomic replace ---
            shutil.move(tmp_path, str(target_path))

            # --- f. Invalidate cache. master_inventory.yaml goes through
            # pipeline/inventory.py's cache; role_families/forbidden_claims/
            # skills_pool go through pipeline/config_loader.py's separate
            # per-user cache (found live, 2026-08-04 — this branch used to
            # only clear the first one, leaving the second stale until a
            # server restart even though the write itself succeeded). ---
            if file_stem == "master_inventory":
                invalidate_cache(user_id=user_id)
            else:
                invalidate_user_config_cache(user_id=user_id)

            # --- g. git add ---
            _git_add(target_path, user_id)

            # --- h. Change log ---
            _write_change_log(entry, change_type, target_section, validation_result, user_id, file_stem)

            return {
                "success": True,
                "backup_path": str(backup_path),
                "target_section": target_section,
                "target_file": f"{file_stem}.yaml",
                "inventory_hash": compute_inventory_hash(user_id) if file_stem == "master_inventory" else None,
            }

    except TimeoutError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": f"Unexpected error during apply: {e}"}


# ==============================================================================
# BOOTSTRAP — FIRST-TIME USER BUNDLE CREATION
# Creates users/{user_id}/inventory/ and the 5 Layer 1 files with minimal
# skeleton content, if they don't already exist. Idempotent and additive
# only — never overwrites a file that's already there. This is what makes
# promotion work for a brand-new user; before this, master_update_applier.py
# could only ever edit a file that already existed (internal design notes (not in this public copy)
# §9.9's "unresolved gap, not yet built").
# ==============================================================================

# Mirrors the global boilerplate already hand-written in
# users/joe.whitfield/inventory/role_families.yaml — mechanism config, not
# personal content, so it's safe to seed identically for every new user.
_ROLE_FAMILIES_SKELETON = {
    "classification_rules": {
        "min_anchor_matches": 1,
        "broad_keywords_cannot_classify_alone": True,
        "min_weighted_score_for_classification": 70,
        "ambiguous_threshold": 15,
    },
    "field_weights": {
        "job_title": 3,
        "first_25pct_of_jd": 2,
        "requirements_section": 2,
        "generic_body_text": 1,
    },
}


def ensure_user_bundle_exists(user_id: str, identity: dict | None = None) -> dict:
    """
    Create users/{user_id}/inventory/ and the 5 Layer 1 files with minimal
    skeleton content, for any file that doesn't already exist. Safe to call
    before every promotion run — existing files and their content are never
    touched.

    Returns {"created": [...filenames...], "already_existed": [...filenames...]}.
    """
    inv_dir = get_user_dir(user_id) / "inventory"
    inv_dir.mkdir(parents=True, exist_ok=True)

    skeletons = {
        "master_inventory": {"identity": identity or {}, "chapters": []},
        "role_families": dict(_ROLE_FAMILIES_SKELETON),
        "skills_pool": {"skills": []},
        "forbidden_claims": {
            "forbidden_claims": [],
            "claimable_fundamentals": [],
            "approved_rewrites": [],
        },
        "resume_config": {
            "story_cluster_defaults": {"max_per_cluster": 1},
            "chapter_multipliers": {},
        },
    }

    created, already_existed = [], []
    for stem, skeleton in skeletons.items():
        path = _target_path(user_id, stem)
        if path.exists():
            already_existed.append(f"{stem}.yaml")
            continue
        _dump_yaml_file(skeleton, path)
        created.append(f"{stem}.yaml")

    return {"created": created, "already_existed": already_existed}


# ==============================================================================
# CHANGE LOG READER (for dashboard display)
# ==============================================================================

def read_change_log(user_id: str, limit: int = 20) -> list[dict]:
    """Return the most recent N change log entries for a user, newest first."""
    change_log_path = _change_log_path(user_id)
    if not change_log_path.exists():
        return []
    entries = []
    with open(change_log_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return list(reversed(entries))[:limit]


# ==============================================================================
# BACKUP RESTORE
# ==============================================================================

def restore_backup(backup_filename: str, user_id: str) -> dict:
    """
    Restore a user's master_inventory.yaml from a named backup file.
    Creates a backup of the current state first.
    """
    backup_path = _backup_dir(user_id) / backup_filename
    inventory_path = _inventory_path(user_id)
    if not backup_path.exists():
        return {"success": False, "error": f"Backup not found: {backup_filename}"}
    try:
        with InventoryWriteLock(user_id):
            pre_restore_backup = _write_backup(user_id)
            shutil.copy2(backup_path, inventory_path)
            invalidate_cache(user_id=user_id)
            _git_add(user_id)
        return {
            "success": True,
            "restored_from": str(backup_path),
            "pre_restore_backup": str(pre_restore_backup),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def list_backups(user_id: str) -> list[dict]:
    """Return all available backup files for a user, newest first."""
    backup_dir = _backup_dir(user_id)
    if not backup_dir.exists():
        return []
    backups = sorted(backup_dir.glob("master_inventory_*.yaml"), reverse=True)
    result = []
    for b in backups:
        result.append({
            "filename": b.name,
            "path": str(b),
            "size_kb": round(b.stat().st_size / 1024, 1),
            "created": datetime.fromtimestamp(b.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return result
