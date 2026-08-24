# pipeline/paths.py
# Central resolver for all user-scoped file paths.
# All pipeline modules that need user-specific files must import from here.
# Do NOT hardcode paths to master_history/ or users/ elsewhere.

import re
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent

DEFAULT_SCHEMATICS = {
    "bizops": "cover_letter_writer.md",
    "ai_enablement": "cover_letter_writer_ai_branch.md",
}

# Single-user dev default. Remove when multi-user goes live (Phase 1).
# All modules that need a default user_id must read this constant — do not
# hardcode a username elsewhere in the pipeline.
# Matches the real DB username so PIPELINE_DEFAULT_USER resolves to the
# same account the authenticated-user code path already uses — no more
# split between "joe" (hardcoded default) and "joe.whitfield" (real user).
PIPELINE_DEFAULT_USER = "joe.whitfield"

# Matches the validation applied at registration (api/routers/auth_router.py).
# Kept here too, deliberately redundant: every user-scoped path resolves
# through get_user_slug() rather than trusting that a username reaching this
# module was already validated upstream. A username failing this pattern is
# rejected outright, not stripped/rewritten — silently transforming input
# risks two different usernames colliding on the same slug.
_USER_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")


def get_user_slug(username: str) -> str:
    """
    Validate that `username` is safe to use as a filesystem path segment.
    Returns it unchanged if valid; raises ValueError otherwise. Never joins
    raw, unvalidated user input into a path.
    """
    if not _USER_SLUG_PATTERN.match(username):
        raise ValueError(
            f"'{username}' is not a valid user slug — usernames must be "
            f"3-64 characters, start with a letter or digit, and contain "
            f"only letters, digits, '.', '_', or '-'."
        )
    return username


def get_user_dir(user_id: str) -> Path:
    return BASE_DIR / "users" / get_user_slug(user_id)


def get_user_inventory_path(user_id: str) -> Path:
    path = get_user_dir(user_id) / "inventory" / "master_inventory.yaml"
    if path.exists():
        return path
    raise FileNotFoundError(
        f"master_inventory.yaml not found for user '{user_id}' at {path}. "
        f"Create users/{user_id}/inventory/master_inventory.yaml to onboard this user."
    )


# Layer 1 config files that live alongside master_inventory.yaml under the
# same inventory/ directory — role_families, forbidden_claims, resume_config,
# skills_pool all describe the person, not the branch (see
# internal design notes (not in this public copy) §2.2's layer table).
def get_user_config_path(user_id: str, config_name: str) -> Path:
    return get_user_dir(user_id) / "inventory" / f"{config_name}.yaml"


def get_branch_extension_path(user_id: str, branch_name: str) -> Path:
    return get_user_dir(user_id) / "branches" / f"{branch_name}_extension.yaml"


def get_user_schematic_path(user_id: str, persona_group: str) -> Path:
    """
    persona_group is a per-user-defined label (role_families.yaml's
    persona_group field), not a shared/registered taxonomy — picks which
    optional personal cover-letter schematic override to append. The
    schematic itself is universal (internal design notes (not in this public copy));
    this only selects whose voice/content preferences layer on top, if any.
    """
    return get_user_dir(user_id) / "schematics" / f"{persona_group}_schematic.md"


def get_user_schematic_config_path(user_id: str, persona_group: str) -> Path:
    """
    Companion structured-value file written alongside the personal
    schematic at promotion time (pipeline/schematic_promotion.py) — holds
    typed values extracted from the schematic's confirmed sections (e.g.
    the Length section's word_count_ceiling) that generation needs as
    real numbers, not re-derived by parsing the schematic's prose.
    """
    return get_user_dir(user_id) / "schematics" / f"{persona_group}_schematic_config.yaml"


def get_default_schematic_path(branch_name: str) -> Path:
    filename = DEFAULT_SCHEMATICS.get(branch_name)
    if filename is None:
        raise ValueError(
            f"No default schematic registered for branch '{branch_name}'. "
            f"Add it to DEFAULT_SCHEMATICS in paths.py."
        )
    return BASE_DIR / "prompts" / filename


_UNSAFE_PATH_CHARS = re.compile(r'[\\/:*?"<>|]')


def get_output_folder_name(user_id: str, company_name: str, job_title: str) -> str:
    """
    Filesystem-safe, user-scoped rendered-output folder path fragment:
    '{user_slug}/{Company} - {Job Title}'.

    Every module that writes rendered resume/cover-letter output must
    build its folder name through this function — not by hand.
    `application_id` alone has no user boundary and, more concretely,
    two different code paths (the pipeline's internal trim-render step
    and the on-demand export endpoints) used to key off it directly,
    each writing the same application's output to a different,
    inconsistent, unscoped folder (found 2026-07-28 auditing the
    outputs/ directory — see internal design notes (not in this public copy)). Company/
    title alone isn't safe either — two different users applying to the
    same company and role title would collide in the same folder.
    """
    user = get_user_slug(user_id)
    company = _UNSAFE_PATH_CHARS.sub("", (company_name or "Unknown").strip())
    title = _UNSAFE_PATH_CHARS.sub("", (job_title or "Unknown").strip())
    return f"{user}/{company} - {title}"
