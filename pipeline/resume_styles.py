# pipeline/resume_styles.py
# Named visual style presets for resume/cover-letter rendering
# (pipeline/pdf_renderer.py, formerly pipeline/docx_renderer.py before the
# 2026-08-06 cloud migration's rendering-engine swap). Introduced 2026-08-01
# so a second user can have her own document format instead of Joe's.
#
# Resolution order (see resolve_effective_style_name in pdf_renderer.py):
#   1. Explicit per-request override (frontend "Format" selector)
#   2. This user's own saved default (resume_config.yaml's format_preset key)
#   3. DEFAULT_STYLE_PRESET_NAME (today's look — presentation_spec_v1)
#
# "presentation_spec_v1"'s field values are the exact constants this file
# replaces (2026-06-24 Affinity Publisher spec) — kept byte-identical so
# nothing changes for any user who never picks a different format.

from dataclasses import dataclass


@dataclass(frozen=True)
class ResumeStyle:
    name: str
    # "banner": full-bleed dark header band, centered content (today's look).
    # "clean": no band, left-aligned accent-color name/rule, two-column
    #          header on the resume (contact + profile side by side).
    header_style: str = "banner"

    font_name: str = "Open Sans"
    font_name_display: str = "Montserrat Black"
    font_size_name: int = 30
    font_size_section: int = 12
    font_size_role: int = 10
    font_size_body: int = 10
    font_size_contact: int = 9

    color_header_band_bg: str = "2F2F2F"
    color_page_bg: str = "F2F2F2"
    color_name: str = "FFFFFF"
    color_contact: str = "FFFFFF"
    color_section_header: str = "444444"
    color_role_header: str = "222222"
    color_body_text: str = "333333"
    color_rule_on_band: str = "FFFFFF"
    color_rule_section: str = "999999"

    header_band_name_space_before: int = 12
    header_band_name_space_after: int = 0
    header_band_rule_space_after: int = 4
    header_band_contact_space_after: int = 2
    space_after_header_band: int = 3

    margin_top: float = 0.0
    margin_bottom: float = 0.25
    margin_left: float = 0.5
    margin_right: float = 0.5

    # Bullet rendering: bold "Label: elaboration" (today's default) vs. a
    # plain sentence using only the bullet's own text, no label at all.
    # A pure rendering choice — both label and text already exist as
    # separate fields on every bullet, for every user; this only decides
    # whether the label is shown.
    bullet_show_label: bool = True
    # How label and text are joined at render time when bullet_show_label
    # is True. "colon" is today's "Label: body". "inline" joins with a
    # single space and no colon — Joe's v2 bold-lead-clause format
    # (the resume format spec (removed from this public copy)), where the label is a full
    # grammatical clause flowing into the rest of the sentence, not a
    # category tag. A separate explicit field rather than a silent
    # redefinition of what bullet_show_label means for existing users.
    bullet_label_join: str = "colon"
    # Bullet length budget shape. "label_body_split" is today's default —
    # label capped separately (bullet_label_max_words in FORMAT_CONTRACT)
    # from body (bullet_body_max_words/chars) — sized for a short category
    # tag, not a full clause. "unified" replaces that with one combined
    # label+body budget (bullet_unified_max_words/chars below), for a
    # format where the bolded portion is itself a full sentence clause.
    # See the resume format spec (removed from this public copy).
    bullet_length_shape: str = "label_body_split"
    bullet_unified_max_words: int = 32
    bullet_unified_max_chars: int = 210
    # Thin divider rules between sections (today's default) vs. none —
    # whitespace + header color alone separating sections.
    show_section_dividers: bool = True

    line_height: float = 1.25
    bullet_gap_pt: float = 0.0

    # Render-time trim loop target page count (pipeline/nodes.py). Default 1
    # matches today's behavior exactly for every existing user — this was a
    # single, global, unconditional target with no per-user concept until
    # this field existed (the resume format spec (removed from this public copy)). Round 4
    # of that spec found 14-15 bullets already fit 1 page in the common
    # case, so this is a safety valve for JDs that legitimately pull in more
    # high-scoring content than fits at 1 page — not a redesign of the
    # default page budget.
    page_target: int = 1


PRESENTATION_SPEC_V1 = ResumeStyle(name="presentation_spec_v1")

# Calibration draft, revised 2026-08-07 after measuring two of the second user's real
# reference resumes directly (PyMuPDF span-level extraction of margins,
# font sizes, colors, and line spacing — not a visual approximation). Font
# is a free substitute (see the font-comparison work, 2026-08-07) since her
# real documents use a commercial font that isn't licensed for automated embedding.
# Every numeric/color value below is a measured value from those PDFs,
# consistent across both — not a guess. font_name_display was "Montserrat
# ExtraBold" — not a real installed weight, so Word faked it via a
# synthetic bold+italic slant never intended. "Montserrat Black" is the
# same font name presentation_spec_v1 already uses successfully (display
# font choice is unrelated to that font substitution — TODO once a
# substitute is picked, font_name below should follow).
CLINICAL_CLEAN_V1 = ResumeStyle(
    name="clinical_clean_v1",
    header_style="clean",
    font_name="Open Sans",
    font_name_display="Montserrat Black",
    font_size_name=19,
    font_size_section=10,
    font_size_contact=8,
    margin_top=0.25,
    margin_left=0.75,
    margin_right=0.75,
    color_page_bg="FFFFFF",
    color_name="1A5C71",
    color_section_header="367DA2",
    color_role_header="367DA2",
    color_body_text="000000",
    color_rule_on_band="8FB9C7",
    color_rule_section="CCCCCC",
    color_contact="606060",
    bullet_show_label=False,
    show_section_dividers=False,
    line_height=1.3,
    bullet_gap_pt=4.0,
)

# Joe's v2 bold-lead-clause format (the resume format spec (removed from this public copy)).
# Identical to presentation_spec_v1 in every visual respect (fonts, colors,
# margins) — only the bullet shape differs. Registered here so it's a
# resolvable preset name, but NOT anyone's active default yet: no user's
# resume_config.yaml sets format_preset to this name, so it has zero effect
# on any real output until that config change happens as its own separate,
# explicitly-approved step. presentation_spec_v1 itself is deliberately
# left untouched, byte-identical to before — creating a new preset instead
# of mutating v1's fields is what keeps every other/future user on that
# preset defaulted to today's behavior with zero risk of silently
# inheriting Joe's format.
PRESENTATION_SPEC_V2 = ResumeStyle(
    name="presentation_spec_v2",
    bullet_label_join="inline",
    bullet_length_shape="unified",
    # 2, not 1 (2026-08-10, Joe's explicit call): the 1-page squish isn't
    # broken, it's correctly enforcing a rule he no longer wants applied
    # unconditionally — real high-value content (e.g. the MDMP/AI-planning
    # bullets) was losing the trim-loop's score-based cut not because it's
    # weak, but because the page budget forced a cut at all. Scoped to this
    # preset only — the second user and any future user on presentation_spec_v1 or
    # clinical_clean_v1 keep the unconditional 1-page default untouched.
    page_target=2,
    # Spend part of that freed-up page budget on breathing room, not just
    # more content (2026-08-10, Joe's explicit call) — bullets read as one
    # dense block at bullet_gap_pt=0 inherited from the base class.
    bullet_gap_pt=6.0,
    line_height=1.35,
)

# Spacing-only variant of presentation_spec_v1 (2026-08-17, Joe's explicit
# call) — same breathing-room values he already chose for v2
# (bullet_gap_pt=6.0, line_height=1.35, see that preset's own comment above),
# but keeping v1's colon-join bullet shape and 1-page target rather than
# pulling in v2's inline-join/unified-length-budget/2-page changes, which
# are separate decisions this one wasn't asking to revisit. Same
# registered-but-not-anyone's-default pattern as v2's own introduction —
# presentation_spec_v1 itself stays byte-identical, untouched.
PRESENTATION_SPEC_V1_SPACED = ResumeStyle(
    name="presentation_spec_v1_spaced",
    bullet_gap_pt=3.0,
    line_height=1.30,
)

RESUME_STYLE_PRESETS: dict[str, ResumeStyle] = {
    PRESENTATION_SPEC_V1.name: PRESENTATION_SPEC_V1,
    CLINICAL_CLEAN_V1.name: CLINICAL_CLEAN_V1,
    PRESENTATION_SPEC_V2.name: PRESENTATION_SPEC_V2,
    PRESENTATION_SPEC_V1_SPACED.name: PRESENTATION_SPEC_V1_SPACED,
}

DEFAULT_STYLE_PRESET_NAME = PRESENTATION_SPEC_V1.name


def resolve_style_preset(name: str | None) -> ResumeStyle:
    """Look up a preset by name; unknown or missing names fall back to
    the default so a bad/stale value never breaks rendering."""
    if name and name in RESUME_STYLE_PRESETS:
        return RESUME_STYLE_PRESETS[name]
    return RESUME_STYLE_PRESETS[DEFAULT_STYLE_PRESET_NAME]


def resolve_user_style_name(user_id: str | None) -> str:
    """This user's effective style preset name, with no per-request
    override tier — that concept only exists at render time
    (pdf_renderer.resolve_effective_style_name, for the frontend's Format
    selector). Used by pre-render stages (Draft 1 word-budget checks,
    Add-Bullet validation) that need to know a user's shape without a
    request-scoped override in play."""
    user_default = get_user_default_style_name(user_id)
    if user_default and user_default in RESUME_STYLE_PRESETS:
        return user_default
    return DEFAULT_STYLE_PRESET_NAME


def get_effective_style(user_id: str | None) -> ResumeStyle:
    """This user's effective ResumeStyle, with no per-request override."""
    return RESUME_STYLE_PRESETS[resolve_user_style_name(user_id)]


def resolve_bullet_joiner(style: ResumeStyle, label_source: str = "", body: str = "") -> str:
    """The single source of truth for what sits between a bullet's label
    and body. "inline" join is punctuation-aware: if body already starts
    with punctuation ("; drove a measurable improvement...", ", securing..." — the same shape
    as a real reference resume example), no separator is inserted, since
    the punctuation should hug the label directly. Otherwise (body starts
    straight into a word, e.g. "to build and ship...") a single space is
    inserted. Deciding this from body's actual leading character — rather
    than requiring callers to pre-encode a leading space in stored data —
    is deliberate: a real bug (2026-08-10) showed a body's leading space
    silently stripped by an unrelated .strip() call downstream
    (pdf_renderer's render loop trims both label and text), gluing label
    and body together with no space at all in the rendered PDF. Deciding
    the separator here, from body's content, is immune to any upstream
    whitespace handling. Colon join inserts ": " explicitly, since neither
    the colon-split nor title-fallback label carries that separator itself.

    label_source == "title_fallback" always forces colon join regardless
    of style.bullet_label_join — a title-fallback label substitutes the
    bullet's internal inventory-organization title (standing in because no
    real label exists yet), which is a category tag, not a grammatical
    clause; joining it directly into the sentence reads as broken
    regardless of which style is active. Unknown/missing label_source
    (e.g. a rare fallback path with no source info) is treated as
    safe-default: use the style's normal join, matching behavior before
    this distinction existed."""
    force_colon = label_source == "title_fallback"
    if style.bullet_label_join == "inline" and not force_colon:
        stripped = body.lstrip()
        if stripped and stripped[0] in ",;:.!?":
            return ""
        return " "
    return ": "


def join_label_body(label: str, body: str, style: ResumeStyle, label_source: str = "") -> str:
    """Combine a label and body into displayed text — used by
    build_bullet_draft() so full_bullet accurately reflects what
    downstream em-dash/forbidden-tool checks are scanning. Without this,
    build_bullet_draft() and _render_bullet() had already drifted:
    build_bullet_draft() hardcoded a colon regardless of style, so a v2
    bullet's full_bullet read "...decisions: ; formalized as..." — a
    colon and the body's own leading semicolon both present — while the
    render used the correct join."""
    if not label:
        return body
    return f"{label}{resolve_bullet_joiner(style, label_source, body)}{body}"


def get_user_default_style_name(user_id: str | None) -> str | None:
    """
    This user's saved default format preset, or None if they've never set
    one. Reads resume_config.yaml directly via get_user_config_path — the
    same real, working per-user-file pattern pipeline/retriever.py's
    _load_resume_config already uses for this exact file. Deliberately
    NOT read through pipeline/config_loader.py's load_all_configs(): that
    path never registered "resume_config" in PER_USER_CONFIG_NAMES, so it
    silently returns {} for every user — a real, separate, pre-existing
    bug (logged in internal design notes (not in this public copy)), not something to build new code on top of.
    """
    if not user_id:
        return None
    from pipeline.paths import get_user_config_path

    config_path = get_user_config_path(user_id, "resume_config")
    if not config_path.exists():
        return None
    try:
        import yaml
        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        return None
    return data.get("format_preset")
