from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import get_db
from api.models import User

router = APIRouter(prefix="/api/profile", tags=["profile"])

from pipeline.paths import get_user_inventory_path


def _load_inventory(user_id: str) -> dict:
    try:
        path = get_user_inventory_path(user_id)
    except FileNotFoundError:
        return {}
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}

_PROFILE_STORE: dict[int, dict] = {}


def _default_profile(user_id: int, username: str) -> dict:
    return {
        "user_id": user_id,
        "username": username,
        "display_name": username,
        "identity": {
            "name": "",
            "email": "",
            "phone": "",
            "location": "",
            "linkedin": "",
        },
        "role_families": [],
        "skills": [],
        "onboarding_complete": False,
    }


def _real_identity(user_id: str) -> dict:
    """
    Identity, read fresh from the real file every time — no in-memory
    caching for this field specifically. The old _seed_identity_from_
    inventory only re-read the file when the in-memory copy was
    completely empty, which meant the very first edit through the
    (previously fake) PATCH /identity permanently disconnected the
    cached copy from the real file for the rest of the server
    process's life. Real fix removes the cache for identity, not
    _PROFILE_STORE globally — skills/bullet overrides are untouched.
    """
    inv = _load_inventory(user_id)
    src = inv.get("identity", {})
    return {
        "name": src.get("name", ""),
        "email": src.get("email", ""),
        "phone": src.get("phone", ""),
        "location": src.get("location", ""),
        "linkedin": src.get("linkedin", ""),
    }


@router.get("/")
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.id not in _PROFILE_STORE:
        _PROFILE_STORE[user.id] = _default_profile(user.id, user.username)
    profile = _PROFILE_STORE[user.id]
    profile["identity"] = _real_identity(user.username)
    profile["onboarding_complete"] = all(profile["identity"].values())
    return profile


class IdentityUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    linkedin: Optional[str] = None


@router.patch("/identity")
def update_identity(
    body: IdentityUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided to update.")

    ensure_user_bundle_exists(user.username)
    v = validate_change(updates, "edit_identity", user.username, run_llm=False)
    if not v["can_apply"]:
        messages = [e["message"] for e in v["deterministic"]["errors"]]
        raise HTTPException(status_code=400, detail="; ".join(messages))
    r = apply_change(updates, "edit_identity", v, user.username)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    if user.id not in _PROFILE_STORE:
        _PROFILE_STORE[user.id] = _default_profile(user.id, user.username)
    profile = _PROFILE_STORE[user.id]
    profile["identity"] = _real_identity(user.username)
    profile["onboarding_complete"] = all(profile["identity"].values())
    return profile


class SkillsUpdate(BaseModel):
    skills: list[dict[str, Any]]


@router.patch("/skills")
def update_skills(
    body: SkillsUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.id not in _PROFILE_STORE:
        _PROFILE_STORE[user.id] = _default_profile(user.id, user.username)
    _PROFILE_STORE[user.id]["skills"] = body.skills
    return _PROFILE_STORE[user.id]


class RoleFamiliesUpdate(BaseModel):
    role_families: list[str]


@router.patch("/role-families")
def update_role_families(
    body: RoleFamiliesUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.id not in _PROFILE_STORE:
        _PROFILE_STORE[user.id] = _default_profile(user.id, user.username)
    _PROFILE_STORE[user.id]["role_families"] = body.role_families
    return _PROFILE_STORE[user.id]


@router.get("/persona-groups")
def get_persona_groups(user: User = Depends(get_current_user)):
    """
    This user's real, already-authored persona groups (role_families.yaml's
    per-family persona_group field) — not the fake role-families PATCH
    endpoint above (an unrelated, not-really-wired _PROFILE_STORE dict).
    Needed so Stage 3's start page can offer a real selector instead of a
    hardcoded list that would only ever have matched one user
    (internal design notes (not in this public copy) §4). One persona_group can
    span several role families; grouped here so the frontend shows one
    entry per persona_group, not one per family.
    """
    from pipeline.config_loader import load_all_configs

    configs = load_all_configs(user.username)
    families = configs.get("role_families", {})
    groups: dict[str, list[str]] = {}
    for name, value in families.items():
        if not isinstance(value, dict) or "type" not in value:
            continue  # meta config blocks, not real family entries
        persona_group = value.get("persona_group")
        if not persona_group:
            continue
        groups.setdefault(persona_group, []).append(name)
    return {
        "persona_groups": [
            {"persona_group": pg, "role_families": names}
            for pg, names in groups.items()
        ]
    }


@router.get("/chapters")
def get_chapters_list(user: User = Depends(get_current_user)):
    """
    This user's real chapters (id, label, fact_pool, bullet_pool) — needed
    by the gap-response "Add evidence" form's chapter picker. fact_pool is
    the value that must be sent back on submission, not id: master_update_applier.py's
    _resolve_section_key() routes add_fact entries by matching fact_pool
    against a chapter's own fact_pool field, not by chapter id.
    """
    from pipeline.inventory import get_chapters

    chapters = get_chapters(user_id=user.username)
    return {
        "chapters": [
            {
                "id": c.get("id"),
                "label": c.get("label"),
                "fact_pool": c.get("fact_pool"),
                "bullet_pool": c.get("bullet_pool"),
            }
            for c in chapters
        ]
    }


@router.get("/themes")
def get_themes(user: User = Depends(get_current_user)):
    """
    This user's own existing theme vocabulary (from their real bullets) —
    exposed so the Facts tab's manual theme-correction UI can nudge
    toward reuse the same way 2A's AI-drafting prompt already does.
    Found missing during a post-Phase-2 audit (2026-08-03): the
    "theme-vocabulary-reuse discipline applies symmetrically to
    corrections, not just new adds" requirement from the converged
    design never actually reached the manual correction UI — only the
    AI-drafting prompt got it. Reuses the exact same lookup
    self_serve_draft.py's draft prompt already uses, not a second
    implementation of "find this user's themes."
    """
    from pipeline.self_serve_draft import _get_candidate_themes
    return {"themes": _get_candidate_themes(user.username)}


@router.get("/facts")
def get_facts(user: User = Depends(get_current_user)):
    """
    This user's real facts, read-only, grouped by chapter. Editing is
    deferred to the self-serve profile agent (Phase 2) — a second raw-edit
    path here would just be superseded once that ships.

    Grouped via get_chapters()'s real per-user label/fact_pool fields, not
    a hardcoded section-label map — the Bullets tab's SECTION_LABELS dict
    (frontend/src/pages/Profile.tsx) is exactly that hardcoded pattern,
    Joe's own 3 pool names only, silently falling back to the raw key for
    any other user. Not copying it here.

    Includes retired facts (2E, 2026-08-04), each flagged via `retired` —
    otherwise a retired fact would vanish from this tab entirely with no
    way to find it to restore. Mirrors GET /profile/bullets, which already
    reads raw and includes `status` today. Callers that need "build
    something new" material (the bullet/skill drafting pickers) filter
    retired facts back out client-side — this response is a management
    view, not a generation-time read.
    """
    from pipeline.inventory import get_chapters, get_facts_by_pool

    chapters = get_chapters(user_id=user.username)
    sections = []
    for chapter in chapters:
        fact_pool = chapter.get("fact_pool")
        if not fact_pool:
            continue
        facts = get_facts_by_pool(fact_pool, user_id=user.username, include_retired=True)
        if not facts:
            continue
        sections.append({
            "section": fact_pool,
            "label": chapter.get("label", fact_pool),
            "facts": [
                {
                    "id": f.get("id", ""),
                    "title": f.get("title", ""),
                    "verified_facts": f.get("verified_facts", []),
                    "mechanism_arc": f.get("mechanism_arc", ""),
                    "narrative_anchor": f.get("narrative_anchor", ""),
                    "themes": f.get("themes", []),
                    "theme_rationale": f.get("theme_rationale", {}),
                    "retired": f.get("status") == "retired",
                }
                for f in facts
            ],
        })
    return {"sections": sections}


def _slugify_fact_id(title: str) -> str:
    import re as _re
    import secrets
    base = _re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "fact"
    return f"fact_{base}_{secrets.token_hex(3)}"


class FactDraftRequest(BaseModel):
    raw_input: str
    chapter_fact_pool: str
    gap_context: str = ""


@router.post("/facts/draft")
def draft_fact(body: FactDraftRequest, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A). Drafts a structured fact from
    the user's raw free-text idea in one model call — draft only, writes
    nothing. The frontend shows this back for accept (POST /facts) or
    "try again with more detail" (call this again).
    """
    from pipeline.inventory import get_chapters
    from pipeline.self_serve_draft import draft_fact as run_draft

    if not body.raw_input.strip():
        raise HTTPException(status_code=400, detail="raw_input is required.")

    chapters = get_chapters(user_id=user.username)
    chapter = next((c for c in chapters if c.get("fact_pool") == body.chapter_fact_pool), None)
    if not chapter:
        raise HTTPException(status_code=400, detail="Unknown chapter_fact_pool.")

    try:
        draft = run_draft(
            body.raw_input.strip(),
            chapter.get("label", body.chapter_fact_pool),
            gap_context=body.gap_context,
            user_id=user.username,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Drafting failed: {e}")

    return draft


class FactAccept(BaseModel):
    title: str
    verified_facts: list[str]
    verified_metrics: list[str] = []
    mechanism_arc: str = ""
    narrative_anchor: str = ""
    themes: list[str] = []
    theme_rationale: dict[str, str] = {}
    chapter_fact_pool: str
    force: bool = False
    # Provenance (internal design notes (not in this public copy), Section 3I) — the JD
    # requirement/question this answers, if drafted from a gap answer; null for
    # free-form Profile-tab entries. Distinguishes the two at write time, which
    # nothing did before this — both went through the identical endpoint.
    gap_context: Optional[str] = None


@router.post("/facts")
def add_fact_from_draft(body: FactAccept, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A) — the "accept" step. Takes a
    (possibly user-edited) draft and writes it through the real add_fact
    validated path — same trust model as every other write in this app,
    no new review mechanism for AI-drafted content specifically.
    """
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    entry = {
        "id": _slugify_fact_id(body.title),
        "title": body.title,
        "fact_pool": body.chapter_fact_pool,
        "verified_facts": body.verified_facts,
        "verified_metrics": body.verified_metrics,
        "mechanism_arc": body.mechanism_arc,
        "narrative_anchor": body.narrative_anchor,
        "themes": body.themes,
        "theme_rationale": body.theme_rationale,
        "gap_context": body.gap_context,
    }

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "add_fact", user.username, run_llm=True)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "add_fact", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {"success": True, "id": entry["id"]}


class SkillDraftRequest(BaseModel):
    raw_input: str
    linked_fact_id: Optional[str] = None
    gap_context: str = ""


@router.post("/skills/draft")
def draft_skill_endpoint(body: SkillDraftRequest, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A-skills). Drafts a structured
    skill from the user's raw free-text idea in one model call — draft
    only, writes nothing. Unlike facts/bullets, skills are not
    chapter-scoped (confirmed against skills_pool.yaml — no real entry
    has a chapter/fact_pool field), so there's no chapter picker here.
    gap_context (2A-gap-seeded) threads the JD requirement through when
    this draft comes from a gap answer — empty string for the Profile
    tab's free-form entry point, unchanged from before.
    """
    from pipeline.self_serve_draft import draft_skill as run_draft

    if not body.raw_input.strip():
        raise HTTPException(status_code=400, detail="raw_input is required.")

    try:
        draft = run_draft(
            body.raw_input.strip(),
            linked_fact_id=body.linked_fact_id,
            gap_context=body.gap_context,
            user_id=user.username,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Drafting failed: {e}")

    return draft


class SkillFromBulletRequest(BaseModel):
    title: str
    bullet: str
    source_facts: list[str] = []


@router.post("/skills/from-bullet")
def draft_skill_from_bullet(body: SkillFromBulletRequest, user: User = Depends(get_current_user)):
    """
    Near-miss bullet -> skill-variant offer (internal design notes (not in this public copy),
    Section 3G) — explicit trigger only (the visibility panel's button), never
    automatic. Reuses draft_skill() entirely rather than a separate drafting
    path: a near-miss bullet's own title+text *is* real, already-grounded
    narrative content (it scored well enough to nearly make the cut), so it
    feeds in as the raw input directly, same shape as any other skill draft.

    evidence_level is force-set to "strong" here, deterministically, not
    left to the model's fresh classification — same reasoning
    resume_safe/active already get computed server-side rather than
    self-reported: the source bullet's evidence strength shouldn't be
    reclassified independently just because it's being compressed into a
    different format. Evidentiary strength and page-space are separate
    axes (this is the whole point of Section 3G) — a bullet that lost a
    space competition isn't evidentially weaker for having lost it.

    linked_fact_id: the bullet's first source_facts entry, if any — grounds
    the skill's justification in the same fact(s) the bullet already cited,
    not a fresh, ungrounded claim.
    """
    from pipeline.self_serve_draft import draft_skill as run_draft

    if not body.bullet.strip():
        raise HTTPException(status_code=400, detail="bullet text is required.")

    try:
        draft = run_draft(
            f"{body.title}: {body.bullet}".strip(": "),
            linked_fact_id=body.source_facts[0] if body.source_facts else None,
            user_id=user.username,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Drafting failed: {e}")

    # Override, not trust — see the docstring above. Also clear any
    # upgrade_questions the model proposed against its own (pre-override)
    # classification, which would otherwise contradict the forced "strong".
    draft["evidence_level"] = "strong"
    draft["upgrade_questions"] = []

    return draft


class SkillAccept(BaseModel):
    display_phrase: str
    skill_type: str
    tags: list[str] = []
    evidence_level: str
    justification: str = ""
    force: bool = False
    # Provenance (internal design notes (not in this public copy), Section 3I) — same
    # field/reasoning as FactAccept.gap_context above.
    gap_context: Optional[str] = None


@router.post("/skills")
def add_skill_from_draft(body: SkillAccept, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A-skills) — the "accept" step.
    resume_safe/active are deliberately computed here, not taken from the
    model or the client: a `light`-evidence skill still gets saved (real
    ATS-keyword value even unproven) but routed to the existing
    "Developing" bucket (resume_safe=False) rather than claimed on the
    resume outright — one deterministic source of truth instead of a
    second, independently-fallible self-reported field. linked_fact_id
    isn't persisted: skills_pool.yaml's real schema (see its header
    comment) has no fact-linking field, so the link's only effect is
    already folded into `justification`'s text by the draft step.
    """
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    entry = {
        "display_phrase": body.display_phrase,
        "user_id": user.username,
        "skill_type": body.skill_type,
        "tags": body.tags,
        "resume_safe": body.evidence_level != "light",
        "active": True,
        "entry_origin": "self_serve_ai_draft",
        "claim_status": "verified",
        "evidence_level": body.evidence_level,
        "justification": body.justification,
        "gap_context": body.gap_context,
    }

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "add_skill", user.username, run_llm=True)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "add_skill", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {"success": True, "display_phrase": entry["display_phrase"], "resume_safe": entry["resume_safe"]}


class FactCorrection(BaseModel):
    title: Optional[str] = None
    verified_facts: Optional[list[str]] = None
    mechanism_arc: Optional[str] = None
    narrative_anchor: Optional[str] = None
    themes: Optional[list[str]] = None
    new_theme_reasons: dict[str, str] = {}
    retired: Optional[bool] = None
    force: bool = False


@router.patch("/facts/{fact_id}")
def correct_fact(
    fact_id: str,
    body: FactCorrection,
    user: User = Depends(get_current_user),
):
    """
    Self-Serve Profile Agent Phase 2 (2B/2C). Direct field correction on
    an existing fact through the real `edit_fact` write path — the user
    already knows the specific change, no AI drafting involved (that's
    2A, for genuinely new facts).

    Only fields actually present in the request are changed; everything
    else on the record (avoid, claim_risk, narrative_anchor_strength,
    etc.) passes through untouched. `themes` corrections maintain
    `theme_rationale` atomically (2C): a theme removed from `themes`
    loses its rationale entry, a theme added gets one (from
    `new_theme_reasons` if the caller supplied it, else the default
    placeholder "User edited"), and every untouched theme keeps its
    original reason exactly as it was.

    Both LLM-advisory issues and the deterministic `fact_has_dependents`
    warning gate on the same acknowledge/force flow — Joe's framing
    that dependency awareness is the actual safety mechanism here, not
    an optional footnote.

    `retired` (2E, 2026-08-04): a reversible soft-retire, not a hard
    delete — sets/clears the `status` field that `_is_active()` already
    checks everywhere real generation reads facts. Restoring a retired
    fact needs `include_retired=True` on both lookups below, or the
    lookup that's supposed to find it would filter it out first. A pure
    retire/restore toggle (no other field in the same request) skips the
    LLM-advisory pass (`run_llm=False`) — unchanged content re-validated
    against contradiction/scope/duplicate checks is wasted latency and a
    spurious-confirm risk; the deterministic `fact_has_dependents` warning
    still runs regardless, since it's part of the always-on deterministic
    pass, not the LLM-advisory one.
    """
    from pipeline.inventory import get_fact_by_id, get_fact_pool_for_id
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    existing = get_fact_by_id(fact_id, user_id=user.username, include_retired=True)
    if not existing:
        raise HTTPException(status_code=404, detail="Fact not found")

    fact_pool = get_fact_pool_for_id(fact_id, user_id=user.username, include_retired=True)
    if not fact_pool:
        raise HTTPException(status_code=500, detail="Could not resolve this fact's pool")

    entry = dict(existing)
    entry["fact_pool"] = fact_pool

    substantive_change = any([
        body.title is not None, body.verified_facts is not None,
        body.mechanism_arc is not None, body.narrative_anchor is not None,
        body.themes is not None,
    ])

    if body.title is not None:
        entry["title"] = body.title
    if body.verified_facts is not None:
        entry["verified_facts"] = body.verified_facts
    if body.mechanism_arc is not None:
        entry["mechanism_arc"] = body.mechanism_arc
    if body.narrative_anchor is not None:
        entry["narrative_anchor"] = body.narrative_anchor

    if body.retired is True:
        entry["status"] = "retired"
    elif body.retired is False:
        entry.pop("status", None)

    if body.themes is not None:
        old_themes = set(entry.get("themes", []))
        new_themes = set(body.themes)
        rationale = dict(entry.get("theme_rationale", {}))
        for removed in old_themes - new_themes:
            rationale.pop(removed, None)
        # Covers both a genuinely new theme and a pre-existing theme that
        # predates theme_rationale existing at all (none of Phase 1's 27
        # backfilled facts have it yet) — either way, every theme in the
        # new set needs an entry or _check_theme_rationale_consistency
        # would reject the write.
        for theme in new_themes:
            if theme not in rationale:
                rationale[theme] = body.new_theme_reasons.get(theme, "User edited")
        entry["themes"] = body.themes
        entry["theme_rationale"] = rationale

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "edit_fact", user.username, run_llm=substantive_change)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    dependent_warnings = v["deterministic"]["warnings"]
    llm_issues = v["llm_advisory"]["issues"]
    if (v["requires_acknowledgment"] or dependent_warnings) and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": llm_issues,
            "warnings": dependent_warnings,
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in llm_issues}

    r = apply_change(entry, "edit_fact", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {
        "success": True,
        "id": fact_id,
        "themes": entry.get("themes", []),
        "theme_rationale": entry.get("theme_rationale", {}),
        "retired": entry.get("status") == "retired",
    }


class SkillCorrection(BaseModel):
    skill_type: Optional[str] = None
    active: Optional[bool] = None
    resume_safe: Optional[bool] = None
    force: bool = False


@router.patch("/skills/{display_phrase}")
def correct_skill(
    display_phrase: str,
    body: SkillCorrection,
    user: User = Depends(get_current_user),
):
    """
    Self-Serve Profile Agent Phase 2 (2B). `edit_skill` had zero live
    callers anywhere before this (checked directly) — same gap as
    `edit_bullet` had. `_apply_skill` matches and replaces by
    `display_phrase`, which it also treats as the new value — so unlike
    facts/bullets (which track an `old_id` to support renaming), this
    write path can't rename the phrase itself, only correct the other
    fields. Renaming would need a real change to `_apply_skill`, out of
    scope here — this endpoint only exposes what the write path actually
    supports today.
    """
    from pipeline.config_loader import load_all_configs
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    skills = load_all_configs(user_id=user.username)["skills_pool"].get("skills", [])
    existing = next((s for s in skills if s.get("display_phrase") == display_phrase), None)
    if not existing:
        raise HTTPException(status_code=404, detail="Skill not found")

    entry = dict(existing)
    substantive_change = body.skill_type is not None
    if body.skill_type is not None:
        entry["skill_type"] = body.skill_type
    if body.active is not None:
        entry["active"] = body.active
    if body.resume_safe is not None:
        entry["resume_safe"] = body.resume_safe

    # active/resume_safe are visibility flags, not substantive content —
    # same reasoning as facts/bullets' retire toggle (2E, 2026-08-04):
    # skip the LLM-advisory pass when nothing but those changed.
    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "edit_skill", user.username, run_llm=substantive_change)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "edit_skill", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {"success": True, "display_phrase": display_phrase, "skill_type": entry.get("skill_type"),
            "active": entry.get("active"), "resume_safe": entry.get("resume_safe")}


@router.get("/skills-catalog")
def get_skills_catalog(user: User = Depends(get_current_user)):
    """
    Found blank for the second user (2026-08-02, real sit-down): this read
    master_inventory.yaml's tools_and_skills.safe_to_claim/developing —
    the same stale, pre-Phase-2 legacy field several other reads already
    moved off of (internal design notes (not in this public copy) row 75). the second user's real
    profile (Phase-2-era, built directly against skills_pool.yaml) has
    no tools_and_skills key at all, so this always returned empty for
    that user — a wrong-field-read bug, not a data gap; their real skills exist
    and are already used correctly by resume_writer.py::build_skills_section.
    Fixed to read skills_pool.yaml the same way, grouped by skill_type
    (domain/method/tool — the only real grouping field either user's
    file actually has, no separate "category" string exists).

    Each skill now carries its own `active` flag (2E, 2026-08-04) — the
    "Developing" bucket already conflated two different reasons a skill
    lands there (light-evidence, via `resume_safe`, vs. deliberately
    retired, via `active`) into one flat string list with no way to tell
    them apart; a retire/restore action needs to know which one it's
    looking at. Not splitting "Developing" into a third bucket here —
    that's a real display-taxonomy decision beyond what's scoped for
    this pass, just making sure the retire toggle can work correctly
    regardless of which bucket a skill currently renders in.
    """
    from pipeline.config_loader import load_all_configs
    skills = load_all_configs(user_id=user.username)["skills_pool"].get("skills", [])

    _TYPE_LABELS = {"domain": "Domain", "method": "Method", "tool": "Tool", "technical": "Technical"}
    by_type: dict[str, list[dict]] = {}
    developing: list[dict] = []
    for s in skills:
        phrase = s.get("display_phrase", "")
        if not phrase:
            continue
        item = {"display_phrase": phrase, "active": s.get("active", True)}
        if s.get("active", True) and s.get("resume_safe", True):
            label = _TYPE_LABELS.get(s.get("skill_type"), "Other")
            by_type.setdefault(label, []).append(item)
        else:
            developing.append(item)

    categories = [
        {"category": label, "tools": tools, "status": "safe"}
        for label, tools in by_type.items()
    ]
    if developing:
        categories.append({"category": "Developing", "tools": developing, "status": "developing"})
    return {"categories": categories}


@router.get("/skills/status")
def get_skills_status(user: User = Depends(get_current_user)):
    """
    Visibility panel (internal design notes (not in this public copy), Section 3H) —
    skills tab. A separate, purpose-built read from `get_skills_catalog`
    above rather than a shared/reused shape: that endpoint serves the
    Profile page's editing UI and groups by skill_type; this one needs
    `evidence_level` surfaced directly (the signal that actually explains
    why a skill shows as active vs. Developing, and — once Section 3C
    ships — whether it can affect gap coverage at all). Reflects live
    skills_pool.yaml state, not a frozen draft snapshot, since skills
    aren't part of any one application's draft_json.
    """
    from pipeline.config_loader import load_all_configs
    skills = load_all_configs(user_id=user.username)["skills_pool"].get("skills", [])

    return {
        "skills": [
            {
                "display_phrase": s.get("display_phrase", ""),
                "skill_type": s.get("skill_type"),
                "evidence_level": s.get("evidence_level"),
                "active": s.get("active", True),
                "resume_safe": s.get("resume_safe", True),
                "justification": s.get("justification"),
            }
            for s in skills
            if s.get("display_phrase")
        ]
    }


@router.get("/bullets")
def get_bullets(user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2B): reads real inventory data
    directly — no more in-memory overrides. `original_bullet` is a real
    field on the bullet record, set once on the first real edit
    (see override_bullet below), so "overridden" and "original" now
    reflect durable state instead of a per-process dict that used to be
    wiped on every server restart.
    """
    inv = _load_inventory(user.username)
    raw = inv.get("resume_bullets", {})
    sections = []
    for section_key, items in raw.items():
        bullets = []
        for b in (items or []):
            bid = b.get("id", "")
            current = b.get("bullet", "")
            original = b.get("original_bullet", current)
            bullets.append({
                "id": bid,
                "title": b.get("title", bid),
                "bullet": current,
                "original": original,
                "status": b.get("status", "active"),
                "overridden": current != original,
            })
        sections.append({"section": section_key, "bullets": bullets})
    return {"sections": sections}


class BulletOverride(BaseModel):
    text: str
    retired: Optional[bool] = None
    force: bool = False


@router.patch("/bullets/{bullet_id}")
def override_bullet(
    bullet_id: str,
    body: BulletOverride,
    user: User = Depends(get_current_user),
):
    """
    Self-Serve Profile Agent Phase 2 (2B). Rewritten from an in-memory-only
    `_PROFILE_STORE` dict (no backup, no change_log entry, wiped on every
    server restart — found live during the Phase 2 design pass) onto the
    real validated `edit_bullet` write path every other correction in this
    app already uses.

    Empty `text` means "reset to original" — writes the bullet back to
    its stored `original_bullet` value. A non-empty `text` that differs
    from the current bullet is a real edit: `original_bullet` is captured
    once, on the first edit only, and never touched again on subsequent
    edits (so repeated corrections don't lose the true original).

    `retired` (2E, 2026-08-04): reversible soft-retire, same convention
    as facts — sets/clears `status`, which `_is_active()` already
    respects everywhere bullets are read for real generation. Restoring
    needs `include_retired=True` on both lookups below. No dependency
    check needed here (unlike facts) — nothing structurally cites a
    bullet by id. A pure retired-only toggle (bullet text unchanged)
    skips the LLM-advisory pass, same reasoning as facts.
    """
    from pipeline.inventory import get_bullet_by_id, get_bullet_pool_for_id
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    existing = get_bullet_by_id(bullet_id, user_id=user.username, include_retired=True)
    if not existing:
        raise HTTPException(status_code=404, detail="Bullet not found")

    bullet_pool = get_bullet_pool_for_id(bullet_id, user_id=user.username)
    if not bullet_pool:
        raise HTTPException(status_code=500, detail="Could not resolve this bullet's pool")

    entry = dict(existing)
    entry["bullet_pool"] = bullet_pool

    new_text = body.text.strip()
    substantive_change = False
    if not new_text:
        reset_value = entry.get("original_bullet", entry.get("bullet", ""))
        substantive_change = reset_value != entry.get("bullet", "")
        entry["bullet"] = reset_value
    elif new_text != entry.get("bullet", ""):
        entry.setdefault("original_bullet", existing.get("bullet", ""))
        entry["bullet"] = new_text
        substantive_change = True
    # else: submitted text matches current text — no real change, still validate/apply so the response shape is consistent

    if body.retired is True:
        entry["status"] = "retired"
    elif body.retired is False:
        entry.pop("status", None)

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "edit_bullet", user.username, run_llm=substantive_change)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "edit_bullet", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {
        "id": bullet_id,
        "text": entry["bullet"],
        "original": entry.get("original_bullet", entry["bullet"]),
        "overridden": entry["bullet"] != entry.get("original_bullet", entry["bullet"]),
        "retired": entry.get("status") == "retired",
        "success": True,
    }


def _slugify_bullet_id(title: str) -> str:
    import re as _re
    import secrets
    base = _re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "bullet"
    return f"bullet_{base}_{secrets.token_hex(3)}"


class BulletDraftRequest(BaseModel):
    fact_ids: list[str]
    chapter_bullet_pool: str


@router.post("/bullets/draft")
def draft_bullet_endpoint(body: BulletDraftRequest, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A-bullets). Drafts a bullet
    synthesized from 1+ existing facts — draft only, writes nothing.
    Runs the cheap deterministic theme-overlap pre-check before the
    model call (only meaningful with 2+ facts); the model's own
    coherence judgment (coherence_concern in the response) is the real
    check — the pre-check found empirically to be necessary but not
    sufficient on its own (two genuinely unrelated real facts shared one
    generic theme tag and passed the pre-check, but were correctly
    caught by the model).
    """
    from pipeline.inventory import get_chapters
    from pipeline.self_serve_draft import draft_bullet as run_draft, check_theme_overlap

    if not body.fact_ids:
        raise HTTPException(status_code=400, detail="At least one fact_id is required.")

    chapters = get_chapters(user_id=user.username)
    chapter = next((c for c in chapters if c.get("bullet_pool") == body.chapter_bullet_pool), None)
    if not chapter:
        raise HTTPException(status_code=400, detail="Unknown chapter_bullet_pool.")

    theme_overlap_warning = None
    if not check_theme_overlap(body.fact_ids, user_id=user.username):
        theme_overlap_warning = "These facts don't share any themes — this may not combine into one coherent bullet."

    try:
        draft = run_draft(body.fact_ids, chapter.get("label", body.chapter_bullet_pool), user_id=user.username)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Drafting failed: {e}")

    if theme_overlap_warning:
        draft["theme_overlap_warning"] = theme_overlap_warning
    return draft


class BulletAccept(BaseModel):
    title: str
    bullet: str
    fact_ids: list[str]
    themes: list[str] = []
    theme_rationale: dict[str, str] = {}
    metrics: list[str] = []
    chapter_bullet_pool: str
    force: bool = False


@router.post("/bullets")
def add_bullet_from_draft(body: BulletAccept, user: User = Depends(get_current_user)):
    """
    Self-Serve Profile Agent Phase 2 (2A-bullets) — the "accept" step.
    Takes a (possibly user-edited) draft and writes it through the real
    add_bullet validated path, source_facts set to exactly the fact ids
    the user selected (not re-inferred) — same trust model as every
    other write in this app.
    """
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    entry = {
        "id": _slugify_bullet_id(body.title),
        "title": body.title,
        "bullet": body.bullet,
        "bullet_pool": body.chapter_bullet_pool,
        "source_facts": body.fact_ids,
        "themes": body.themes,
        "theme_rationale": body.theme_rationale,
        "metrics": body.metrics,
        "pinned": False,
    }

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "add_bullet", user.username, run_llm=True)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "add_bullet", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {"success": True, "id": entry["id"]}


# ==============================================================================
# NARRATIVE ARC SYNTHESIS (2026-08-05) — "Story Arcs". Cover-letter-only,
# never read by resume generation. See internal design notes (not in this public copy)'s "Narrative Arc
# Synthesis for Cover Letters" for the full design, and
# pipeline/self_serve_draft.py::draft_arc for the drafting mechanics.
# ==============================================================================

@router.get("/arcs")
def get_arcs(user: User = Depends(get_current_user)):
    """
    This user's real story arcs, read-only, grouped by chapter — same
    shape as GET /profile/facts (chapter label + list), not a raw
    pool-keyed dump like GET /profile/bullets, since arcs are stored as a
    flat top-level list keyed by chapter_id, not per-chapter pools.
    Includes retired arcs, each flagged via `retired`, same convention as
    facts/bullets — a management view, not a generation-time read.
    """
    from pipeline.inventory import get_chapters, get_arcs_by_chapter

    chapters = get_chapters(user_id=user.username)
    sections = []
    for chapter in chapters:
        chapter_id = chapter.get("id")
        if not chapter_id:
            continue
        arcs = get_arcs_by_chapter(chapter_id, user_id=user.username, include_retired=True)
        if not arcs:
            continue
        sections.append({
            "section": chapter_id,
            "label": chapter.get("label", chapter_id),
            "arcs": [
                {
                    "id": a.get("id", ""),
                    "title": a.get("title", ""),
                    "connective_synthesis": a.get("connective_synthesis", ""),
                    "source_facts": a.get("source_facts", []),
                    "themes": a.get("themes", []),
                    "theme_rationale": a.get("theme_rationale", {}),
                    "metrics": a.get("metrics", []),
                    "retired": a.get("status") == "retired",
                }
                for a in arcs
            ],
        })
    return {"sections": sections}


class ArcDraftRequest(BaseModel):
    fact_ids: list[str]
    chapter_id: str


@router.post("/arcs/draft")
def draft_arc_endpoint(body: ArcDraftRequest, user: User = Depends(get_current_user)):
    """
    Drafts a story arc synthesized from 2+ existing facts within one
    chapter — draft only, writes nothing. Same theme-overlap pre-check
    bullets get before the model's own coherence judgment
    (coherence_concern in the response) — the real check.
    """
    from pipeline.inventory import get_chapters
    from pipeline.self_serve_draft import draft_arc as run_draft, check_theme_overlap

    if len(body.fact_ids) < 2:
        raise HTTPException(status_code=400, detail="At least 2 fact_ids are required for an arc.")

    chapters = get_chapters(user_id=user.username)
    chapter = next((c for c in chapters if c.get("id") == body.chapter_id), None)
    if not chapter:
        raise HTTPException(status_code=400, detail="Unknown chapter_id.")

    theme_overlap_warning = None
    if not check_theme_overlap(body.fact_ids, user_id=user.username):
        theme_overlap_warning = "These facts don't share any themes — this may not combine into one coherent arc."

    try:
        draft = run_draft(body.fact_ids, chapter.get("label", body.chapter_id), user_id=user.username)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Drafting failed: {e}")

    if theme_overlap_warning:
        draft["theme_overlap_warning"] = theme_overlap_warning
    return draft


def _slugify_arc_id(title: str) -> str:
    import re as _re
    import secrets
    base = _re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "arc"
    return f"arc_{base}_{secrets.token_hex(3)}"


class ArcAccept(BaseModel):
    title: str
    connective_synthesis: str
    fact_ids: list[str]
    chapter_id: str
    source_evidence: list[dict] = []
    themes: list[str] = []
    theme_rationale: dict[str, str] = {}
    metrics: list[str] = []
    force: bool = False


@router.post("/arcs")
def add_arc_from_draft(body: ArcAccept, user: User = Depends(get_current_user)):
    """
    The "accept" step. Takes a (possibly user-edited) draft and writes it
    through the real add_arc validated path, source_facts set to exactly
    the fact ids the user selected — same trust model as every other
    write in this app.
    """
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    entry = {
        "id": _slugify_arc_id(body.title),
        "title": body.title,
        "connective_synthesis": body.connective_synthesis,
        "chapter_id": body.chapter_id,
        "source_facts": body.fact_ids,
        "source_evidence": body.source_evidence,
        "themes": body.themes,
        "theme_rationale": body.theme_rationale,
        "metrics": body.metrics,
    }

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "add_arc", user.username, run_llm=True)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    if v["requires_acknowledgment"] and not body.force:
        return {
            "success": False,
            "can_apply": True,
            "requires_acknowledgment": True,
            "issues": v["llm_advisory"]["issues"],
        }

    overrides = {}
    if body.force:
        overrides = {i.get("type"): True for i in v["llm_advisory"].get("issues", [])}

    r = apply_change(entry, "add_arc", v, user.username, overrides=overrides)
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {"success": True, "id": entry["id"]}


class ArcOverride(BaseModel):
    retired: bool


@router.patch("/arcs/{arc_id}")
def override_arc(arc_id: str, body: ArcOverride, user: User = Depends(get_current_user)):
    """
    Retire/restore only (2E-style soft-retire, same convention as
    facts/bullets/skills) — no inline text-edit path here, since editing
    an arc's synthesis wasn't part of the converged scope; retire and
    re-draft is the supported correction path for now. A pure status
    toggle, so no LLM advisory pass — same reasoning as a bullet's
    retired-only toggle.
    """
    from pipeline.inventory import get_arc_by_id
    from pipeline.master_update_applier import ensure_user_bundle_exists, validate_change, apply_change

    existing = get_arc_by_id(arc_id, user_id=user.username, include_retired=True)
    if not existing:
        raise HTTPException(status_code=404, detail="Arc not found")

    entry = dict(existing)
    if body.retired:
        entry["status"] = "retired"
    else:
        entry.pop("status", None)

    ensure_user_bundle_exists(user.username)
    v = validate_change(entry, "edit_arc", user.username, run_llm=False)
    if not v["can_apply"]:
        return {"success": False, "can_apply": False, "errors": v["deterministic"]["errors"]}

    r = apply_change(entry, "edit_arc", v, user.username, overrides={})
    if not r["success"]:
        raise HTTPException(status_code=500, detail=r["error"])

    return {
        "id": arc_id,
        "retired": entry.get("status") == "retired",
        "success": True,
    }
