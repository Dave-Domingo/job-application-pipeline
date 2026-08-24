# pipeline/cover_letter_branch.py
# Branch factory for cover letter generation.
#
# Design: branch type defines letter structure; user provides content.
# Adding a new user: create users/<user_id>/ tree + inventory + extension file.
# Adding a new branch: subclass CoverLetterBranch and register in BRANCH_REGISTRY.

import logging
from pathlib import Path
from typing import Optional

import yaml

from pipeline.paths import (
    get_branch_extension_path,
    get_default_schematic_path,
    get_user_schematic_path,
    PIPELINE_DEFAULT_USER,
)

logger = logging.getLogger(__name__)


class CoverLetterBranch:
    def __init__(self, user_id: str):
        self.user_id = user_id

    def schematic_path(self) -> Path:
        raise NotImplementedError

    def load_extension(self) -> dict:
        raise NotImplementedError

    def prepare_brief_context(self, parsed_jd: dict, master_inventory: dict) -> dict:
        raise NotImplementedError


class BizOpsBranch(CoverLetterBranch):
    def schematic_path(self) -> Path:
        user_path = get_user_schematic_path(self.user_id, "bizops")
        return user_path if user_path.exists() else get_default_schematic_path("bizops")

    def load_extension(self) -> dict:
        # BizOps extension migration is a separate milestone.
        # For now returns empty dict; cover_letter_writer.py reads from master_inventory.
        return {}

    def prepare_brief_context(self, parsed_jd: dict, master_inventory: dict) -> dict:
        # BizOps brief assembly is handled by the existing cover_letter_writer.py logic.
        # This method is a pass-through stub for interface consistency.
        return {}


class AIEnablementBranch(CoverLetterBranch):
    def schematic_path(self) -> Path:
        user_path = get_user_schematic_path(self.user_id, "ai_enablement")
        return user_path if user_path.exists() else get_default_schematic_path("ai_enablement")

    def load_extension(self) -> dict:
        path = get_branch_extension_path(self.user_id, "ai_enablement")
        if not path.exists():
            raise FileNotFoundError(
                f"AI enablement extension not found for user '{self.user_id}' at {path}. "
                f"Create users/{self.user_id}/branches/ai_enablement_extension.yaml "
                "to onboard this user."
            )
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def retrieve_proof1(
        self,
        primary: Optional[int],
        secondary: Optional[int],
        inventory: list,
    ) -> list:
        """
        Returns list of one or two proof1 inventory entries.

        Pairing rule: if primary or secondary is 4 or 5, returns the 4_5 entry only.
        If both primary and secondary are set (and neither is 4/5), returns both entries.
        If only primary is set, returns that entry only.
        """
        is_scale_pair = primary in (4, 5) or secondary in (4, 5)

        if is_scale_pair:
            entry = next((e for e in inventory if e.get("id") == "4_5"), None)
            if entry is None:
                raise ValueError("proof1_inventory is missing the required '4_5' entry.")
            return [entry]

        def find_entry(sp: int) -> Optional[dict]:
            return next((e for e in inventory if e.get("subproblem") == sp), None)

        primary_entry = find_entry(primary) if primary is not None else None
        secondary_entry = find_entry(secondary) if secondary is not None else None

        if primary_entry is None and primary is not None:
            logger.warning(
                f"[AIEnablementBranch] No proof1 entry found for subproblem {primary}. "
                "Brief will have empty proof1_entries."
            )
            return []

        if secondary_entry is not None:
            return [primary_entry, secondary_entry]

        return [primary_entry]

    def _render_gap(self, extension: dict) -> str:
        """Render gap section from gap_lead + gap_bullets + credentials."""
        lead = extension.get("fixed_sections", {}).get("gap_lead", "").strip()
        bullets = extension.get("gap_bullets", [])
        credentials = {c["name"]: c["status"] for c in extension.get("credentials", [])}

        rendered_bullets = []
        for bullet in bullets:
            if bullet.get("render_from") == "credentials":
                status_filter = bullet.get("status_filter", ["planned", "in_progress", "completed"])
                cred_names = [
                    name for name, status in credentials.items()
                    if status in status_filter
                ]
                if cred_names:
                    rendered_bullets.append(
                        f"- {bullet['label']}: {' and '.join(cred_names)}."
                    )
            else:
                rendered_bullets.append(f"- {bullet['label']}: {bullet['text'].strip()}")

        return lead + "\n" + "\n".join(rendered_bullets)

    def prepare_brief_context(self, parsed_jd: dict, master_inventory: dict) -> dict:
        primary = parsed_jd.get("primary_subproblem")
        secondary = parsed_jd.get("secondary_subproblem")

        extension = self.load_extension()
        fixed = extension["fixed_sections"]

        fixed_section_originals = {
            "opener": fixed["opener"].strip(),
            "proof2": fixed["proof2"].strip(),
            "gap": self._render_gap(extension),
            "close_move2": fixed["close_move2"].strip(),
        }

        # Early return when no sub-problem was extracted (e.g., manual override
        # without extraction, or very low confidence JD). Does not crash on None.
        if primary is None:
            return {
                "cover_letter_type": "ai_enablement",
                "user_id": self.user_id,
                "ai_archetype": parsed_jd.get("ai_archetype"),
                "primary_subproblem": None,
                "secondary_subproblem": secondary,
                "subproblem_confidence": parsed_jd.get("subproblem_confidence", 0.0),
                "proof1_entries": [],
                "fixed_section_originals": fixed_section_originals,
                "schematic_path": str(self.schematic_path()),
                "manual_input_required": True,
                "ready_for_draft": False,
            }

        proof1_inventory = extension.get("proof1_inventory", [])
        entries = self.retrieve_proof1(primary, secondary, proof1_inventory)

        return {
            "cover_letter_type": "ai_enablement",
            "user_id": self.user_id,
            "ai_archetype": parsed_jd.get("ai_archetype"),
            "primary_subproblem": primary,
            "secondary_subproblem": secondary,
            "subproblem_confidence": parsed_jd.get("subproblem_confidence", 0.0),
            "proof1_entries": entries,
            "fixed_section_originals": fixed_section_originals,
            "schematic_path": str(self.schematic_path()),
            "manual_input_required": False,
            "ready_for_draft": True,
        }


BRANCH_REGISTRY: dict[str, type[CoverLetterBranch]] = {
    "bizops": BizOpsBranch,
    "ai_enablement": AIEnablementBranch,
}


def get_branch(branch_name: str, user_id: str) -> CoverLetterBranch:
    cls = BRANCH_REGISTRY.get(branch_name)
    if cls is None:
        raise ValueError(
            f"Unknown branch: '{branch_name}'. "
            f"Available: {list(BRANCH_REGISTRY.keys())}"
        )
    return cls(user_id=user_id)
