# pipeline/pdf_renderer.py
# HTML/CSS -> PDF resume and cover-letter renderer, via WeasyPrint.
#
# Replaces pipeline/docx_renderer.py (2026-08-06, cloud migration). The
# DOCX renderer's page-fit check depended on docx2pdf, which drives real
# Microsoft Word via COM automation — Windows/Mac-only, cannot run on a
# Linux server. This renderer produces a PDF directly; there is no DOCX
# intermediate step, and no dependency on Word being installed anywhere.
#
# Fonts are embedded directly via CSS @font-face from real font files
# bundled in assets/fonts/ (not relying on whatever happens to be
# installed on the machine that renders the PDF — the bug that produced
# Calibri-substitution in the old DOCX output).
#
# Output path : outputs/{application_id}/resume_draft_v{n}.pdf
# Sidecar     : outputs/{application_id}/render_metadata.json
#
# Layout intent mirrors presentation_spec_v1 / clinical_clean_v1 exactly
# as pipeline/docx_renderer.py implemented them — this file is a rendering
# *engine* swap, not a redesign. See pipeline/resume_styles.py for the
# ResumeStyle field definitions this module reads.

import html
import json
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.inventory import _load_inventory as load_inventory
from pipeline.resume_styles import (
    ResumeStyle,
    RESUME_STYLE_PRESETS,
    DEFAULT_STYLE_PRESET_NAME,
    resolve_style_preset,
    get_user_default_style_name,
    resolve_bullet_joiner,
)

FONTS_DIR = Path(__file__).parent.parent / "assets" / "fonts"


# ==============================================================================
# ACTIVE STYLE
# ==============================================================================
# Same ContextVar-based pattern docx_renderer.py used, unchanged: real
# pipeline runs execute on background threading.Thread instances
# (api/routers/pipeline.py), so two different users' documents can render
# concurrently in the same process — a plain module global would let one
# render's style bleed into another's mid-build.
_active_style: ContextVar[ResumeStyle] = ContextVar(
    "_active_style", default=RESUME_STYLE_PRESETS[DEFAULT_STYLE_PRESET_NAME]
)


def resolve_effective_style_name(user_id: str | None, override: str | None) -> str:
    """Resolution order: explicit per-request override > this user's saved
    default (resume_config.yaml) > the global default preset. A bad or
    unknown name at any tier falls through to the next tier rather than
    erroring, since a stale preset name should never block rendering."""
    if override and override != "auto" and override in RESUME_STYLE_PRESETS:
        return override
    user_default = get_user_default_style_name(user_id)
    if user_default and user_default in RESUME_STYLE_PRESETS:
        return user_default
    return DEFAULT_STYLE_PRESET_NAME


def activate_style(user_id: str | None, override: str | None) -> ResumeStyle:
    """Resolve and set the active style for the render about to happen.
    Returns the resolved ResumeStyle so the caller can populate RenderMetadata."""
    style = resolve_style_preset(resolve_effective_style_name(user_id, override))
    _active_style.set(style)
    return style


PROFILE_PLACEHOLDER = (
    "[Profile generation failed for this draft. "
    "First sentence: operator identity, years of experience, and domain. "
    "Second sentence: 3-4 specific strengths matched to this role and role family. "
    "Target: 30-45 words, no em dashes, no generic filler.]"
)


def _build_contact_line(identity: dict) -> str:
    """Header contact line from this user's own identity fields — never a
    hardcoded person's info. Skips whichever fields are absent rather than
    fabricating placeholder text."""
    parts = [identity.get(f, "") for f in ("location", "email", "phone", "linkedin")]
    return "  |  ".join(p for p in parts if p)


def _build_clean_contact_lines(identity: dict) -> list[str]:
    """Stacked contact lines for the "clean" header: phone, email, location,
    then LinkedIn as a short label rather than the raw URL. Skips whichever
    fields are absent rather than fabricating them."""
    lines = []
    for f in ("phone", "email", "location"):
        value = identity.get(f, "")
        if value:
            lines.append(value)
    if identity.get("linkedin"):
        lines.append("LinkedIn")
    return lines


# ==============================================================================
# CONTENT SOURCE SELECTION
# ==============================================================================

def select_content_source(draft3: dict) -> tuple[dict, str]:
    """Return the best available candidate-facing resume content and a label
    recording which source was used. Priority: final_content (V2, not yet
    built) > draft2_content.draft1_content (V1, current path) > empty."""
    if draft3.get("final_content"):
        return draft3["final_content"], "draft3_final_content"
    draft1 = draft3.get("draft2_content", {}).get("draft1_content", {})
    if draft1:
        return draft1, "draft1_content_via_draft3"
    return {}, "empty_fallback"


def split_bullet(full_bullet: str) -> tuple[str, str]:
    """Split a full bullet string on the first colon. Returns (label, text).
    Falls back to (full_bullet, "") if no colon."""
    if ":" in full_bullet:
        idx = full_bullet.index(":")
        return full_bullet[:idx].strip(), full_bullet[idx + 1:].strip()
    return full_bullet.strip(), ""


def _e(text) -> str:
    """HTML-escape any candidate-facing or user-entered text before it goes
    into the template — names, bullets, employer names, etc. can contain
    &, <, > characters that would otherwise corrupt the markup."""
    return html.escape(str(text or ""), quote=False)


# ==============================================================================
# CSS
# ==============================================================================

def _font_face_css() -> str:
    """@font-face rules pointing at real, bundled font files (assets/fonts/)
    via file:// URIs — embedded directly rather than relying on whatever
    happens to be installed on the machine that renders the PDF. This is
    what actually fixes the font-substitution bug the old DOCX renderer
    hit (Open Sans / Montserrat Black declared but not installed, silently
    rendered as Calibri)."""
    open_sans_reg = (FONTS_DIR / "OpenSans-Regular.ttf").as_uri()
    open_sans_bold = (FONTS_DIR / "OpenSans-Bold.ttf").as_uri()
    montserrat_black = (FONTS_DIR / "Montserrat-Black.ttf").as_uri()
    return f"""
    @font-face {{
        font-family: "Open Sans";
        src: url("{open_sans_reg}");
        font-weight: 400;
        font-style: normal;
    }}
    @font-face {{
        font-family: "Open Sans";
        src: url("{open_sans_bold}");
        font-weight: 700;
        font-style: normal;
    }}
    @font-face {{
        font-family: "Montserrat Black";
        src: url("{montserrat_black}");
        font-weight: 900;
        font-style: normal;
    }}
    """


def _base_css(style: ResumeStyle) -> str:
    """Page setup + typography + color tokens driven entirely by the active
    ResumeStyle — the same font/size/color/margin/spacing fields
    docx_renderer.py read, now emitted as CSS instead of OOXML."""
    return f"""
    {_font_face_css()}

    @page {{
        size: letter;
        margin: 0;
        background: #{style.color_page_bg};
    }}

    * {{ box-sizing: border-box; }}

    body {{
        margin: 0;
        padding-top: {style.margin_top}in;
        font-family: "{style.font_name}", sans-serif;
        font-size: {style.font_size_body}pt;
        color: #{style.color_body_text};
        line-height: {style.line_height};
    }}

    .band {{
        width: 100%;
        background: #{style.color_header_band_bg};
        padding: 0 {style.margin_right}in 0 {style.margin_left}in;
    }}

    .content {{
        padding: 0 {style.margin_right}in {style.margin_bottom}in {style.margin_left}in;
    }}

    p, div {{ margin: 0; padding: 0; }}

    .display-font {{ font-family: "Montserrat Black", sans-serif; font-weight: 900; }}
    .bold {{ font-weight: 700; }}

    .section-header {{
        text-align: {"center" if style.header_style == "banner" else "left"};
        text-transform: uppercase;
        font-size: {style.font_size_section}pt;
        color: #{style.color_section_header};
        font-family: "Montserrat Black", sans-serif;
        font-weight: 900;
        margin-top: 4pt;
        margin-bottom: 1pt;
    }}

    .section-divider {{
        border-bottom: 0.5pt solid #{style.color_rule_section};
        margin-top: 2pt;
        margin-bottom: 0;
    }}

    .role-header {{
        display: flex;
        justify-content: space-between;
        font-size: {style.font_size_role}pt;
        font-weight: 700;
        color: #{style.color_role_header};
        margin-top: 2pt;
        margin-bottom: 2pt;
    }}

    .employer-line {{
        font-size: {style.font_size_role}pt;
        font-weight: 700;
        color: #{style.color_role_header};
        margin-bottom: 2pt;
    }}

    /* Real <ul>/<li> markers, not a literal bullet character in the text
       flow — found during container verification (2026-08-07) that
       embedding "&bull;&nbsp;&nbsp;" as text meant the subsetted font's
       ToUnicode mapping came out wrong for those specific characters:
       displayed correctly on the page, but extracted as garbage by any
       text-layer reader (copy-paste, an ATS parser). List markers aren't
       part of that same text-extraction path. */
    .bullet-list {{
        list-style-type: disc;
        list-style-position: outside;
        margin: 0;
        padding-left: 0.25in;
    }}
    .bullet-list li {{
        font-size: {style.font_size_body}pt;
        color: #{style.color_body_text};
        margin: 0 0 {style.bullet_gap_pt}pt 0;
        padding: 0;
    }}
    .bullet-list li::marker {{ color: #{style.color_body_text}; }}

    .skills {{
        list-style-type: disc;
        list-style-position: outside;
        column-count: 2;
        column-gap: 0.4in;
        font-size: {style.font_size_body}pt;
        color: #{style.color_body_text};
        width: 90%;
        margin: 0 auto;
        padding-left: 0.25in;
    }}
    .skills li {{ break-inside: avoid; margin: 0; padding: 0; }}
    .skills li::marker {{ color: #{style.color_body_text}; }}

    .contact-line {{
        text-align: center;
        font-size: {style.font_size_contact}pt;
        color: #{style.color_contact};
    }}

    .clean-name {{
        font-size: {style.font_size_name}pt;
        font-family: "Montserrat Black", sans-serif;
        font-weight: 900;
        color: #{style.color_name};
        text-transform: uppercase;
        margin-bottom: 4pt;
    }}

    .clean-rule {{
        border-bottom: 1pt solid #{style.color_rule_on_band};
        margin-bottom: 8pt;
    }}

    .clean-contact-block {{ display: flex; }}
    /* min-width: 0 overrides flexbox's default min-width: auto — without
    it, an unbreakable string (an email/URL with no natural wrap point)
    longer than 26% of the content width overflows its column into the
    profile text next to it instead of wrapping, regardless of whose data
    it is. Found live 2026-08-17: one user's longer email overflowed into the
    profile column; a shorter real email on another account happened to fit, masking
    this as a real latent bug rather than something specific to one user's data. */
    .clean-contact-col {{ width: 26%; min-width: 0; overflow-wrap: break-word; }}
    .clean-profile-col {{ width: 74%; font-size: {style.font_size_body}pt; color: #{style.color_body_text}; }}
    .clean-contact-line {{ font-size: {style.font_size_contact}pt; color: #{style.color_contact}; margin-bottom: 2pt; }}
    """


# ==============================================================================
# HTML FRAGMENT BUILDERS
# ==============================================================================

def _render_header_band(name_text: str, contact_text: str, style: ResumeStyle) -> str:
    """Full-width dark header band (presentation spec v1): candidate name,
    a thin rule, then a centered contact line. The band's own <div> spans
    the full page width via zero page margins (see @page in _base_css) —
    its content is padded to the style's left/right margins so text
    doesn't sit flush against the page edge, while the background color
    itself bleeds edge to edge."""
    return f"""
    <div class="band">
        <div style="text-align:center; padding-top:{style.header_band_name_space_before}pt; padding-bottom:{style.header_band_name_space_after}pt;">
            <span class="display-font" style="font-size:{style.font_size_name}pt; color:#{style.color_name};">{_e(name_text)}</span>
        </div>
        <div style="border-bottom:2pt solid #{style.color_rule_on_band}; margin-bottom:{style.header_band_rule_space_after}pt;"></div>
        <div class="contact-line" style="padding-bottom:{style.header_band_contact_space_after}pt;">{_e(contact_text)}</div>
    </div>
    <div style="padding-bottom:{style.space_after_header_band}pt;"></div>
    """


def _render_header_clean(name_text: str, identity: dict, style: ResumeStyle, right_text: str | None = None) -> str:
    """No-band header ("clean"): bold accent-color name, a thin accent
    rule, then the contact block. If right_text is given (the resume's
    profile summary), renders a two-column block below the rule (contact
    left, profile right) — otherwise the contact block alone, full width
    (used by the cover letter, which has no profile text to place beside
    it)."""
    contact_lines = _build_clean_contact_lines(identity)
    contact_html = "".join(f'<div class="clean-contact-line">{_e(line)}</div>' for line in contact_lines)

    parts = [
        f'<div class="clean-name">{_e(name_text)}</div>',
        '<div class="clean-rule"></div>',
    ]
    if right_text:
        parts.append(f"""
        <div class="clean-contact-block">
            <div class="clean-contact-col">{contact_html}</div>
            <div class="clean-profile-col">{_e(right_text)}</div>
        </div>
        """)
    else:
        parts.append(contact_html)

    return "".join(parts) + f'<div style="padding-bottom:{style.space_after_header_band}pt;"></div>'


def _render_section_header(text: str) -> str:
    return f'<div class="section-header">{_e(text.upper())}</div>'


def _render_section_divider(style: ResumeStyle) -> str:
    if not style.show_section_dividers:
        return ""
    return '<div class="section-divider"></div>'


def _render_role_header(role_title: str, date_range: str) -> str:
    if date_range:
        return f"""
        <div class="role-header">
            <span>{_e(role_title)}</span>
            <span>{_e(date_range)}</span>
        </div>
        """
    return f'<div class="role-header"><span>{_e(role_title)}</span></div>'


def _render_employer_line(employer: str) -> str:
    return f'<div class="employer-line">{_e(employer)}</div>'


def _render_bullet(label: str, text: str, style: ResumeStyle, label_source: str = "") -> str:
    """Returns a single <li> — callers are responsible for wrapping a
    group of these in <ul class="bullet-list">...</ul>.

    label_source distinguishes a real authored clause ("explicit"/"colon")
    from a "title_fallback" substitution (the bullet's internal
    inventory-organization title, standing in because no real label
    exists yet). Inline join is only safe for a real clause — a
    title-fallback label is a category tag, not a grammatical clause, so
    joining it directly into the sentence reads as broken regardless of
    which style is active, and is forced back to colon join instead.
    Unknown/missing label_source (e.g. the rare full_bullet-only fallback
    path) is treated as safe-default: use the style's normal join,
    matching behavior before this distinction existed.

    Join logic (inline vs colon, title-fallback override) lives in
    resume_styles.resolve_bullet_joiner() — the same function
    build_bullet_draft() uses for full_bullet, so what gets checked
    (em-dash, forbidden-tool scans) matches what actually renders here."""
    if style.bullet_show_label and label:
        joiner = resolve_bullet_joiner(style, label_source, text)
        return f'<li><span class="bold">{_e(label)}</span>{joiner}{_e(text)}</li>'
    return f'<li>{_e(text or label)}</li>'


def _render_education(education_block: dict) -> str:
    """Reads institution/degree/years directly from inventory — a fixed,
    non-JD-dependent fact with no reason to round-trip through a flattened
    draft-content string first. institution/degree/years each support
    multiple schools via "; "-separated values (found 2026-08-07: the second user's
    real inventory stores multiple schools this way, which the old single
    " / "-joined-string approach rendered as one garbled line — it only
    ever handled exactly one institution).

    One institution + a known year: right-aligned date via flex, matching
    the original single-institution layout exactly (Joe's real format).
    Anything else (multiple institutions, or no year) renders as a real
    bulleted list, "Institution — Degree", matching the second user's real reference
    resumes (which show no graduation years at all)."""
    institutions = [s.strip() for s in (education_block.get("institution") or "").split(";") if s.strip()]
    degrees      = [s.strip() for s in (education_block.get("degree") or "").split(";") if s.strip()]
    years        = [s.strip() for s in (education_block.get("years") or "").split(";") if s.strip()]

    if not institutions:
        return "<div>[Education not available]</div>"

    entries = [
        (inst, degrees[i] if i < len(degrees) else "", years[i] if i < len(years) else "")
        for i, inst in enumerate(institutions)
    ]

    if len(entries) == 1 and entries[0][2]:
        inst, degree, year = entries[0]
        label = f"{inst} / {degree}" if degree else inst
        return f"""
        <div style="display:flex; justify-content:space-between;">
            <span>{_e(label)}</span>
            <span class="bold">{_e(year)}</span>
        </div>
        """

    items = []
    for inst, degree, year in entries:
        line = f"{inst} — {degree}" if degree else inst
        if year:
            line += f" ({year})"
        items.append(f"<li>{_e(line)}</li>")
    return f'<ul class="bullet-list">{"".join(items)}</ul>'


def _render_licenses(licenses: list[str]) -> str:
    items = "".join(f'<li>{_e(lic)}</li>' for lic in licenses)
    return f'<ul class="bullet-list">{items}</ul>'


def _render_skills(skills: list[str]) -> str:
    items = "".join(f'<li>{_e(s)}</li>' for s in skills)
    return f'<ul class="skills">{items}</ul>'


# ==============================================================================
# RENDER METADATA
# ==============================================================================

_DEFAULT_STYLE = RESUME_STYLE_PRESETS[DEFAULT_STYLE_PRESET_NAME]


@dataclass
class RenderMetadata:
    file_path: str = ""
    render_method: str = "weasyprint_html_v1"
    layout_preset: str = _DEFAULT_STYLE.name
    font_name: str = _DEFAULT_STYLE.font_name
    font_size_name_pt: int = _DEFAULT_STYLE.font_size_name
    font_size_role_pt: int = _DEFAULT_STYLE.font_size_role
    font_size_body_pt: int = _DEFAULT_STYLE.font_size_body
    font_size_section_pt: int = _DEFAULT_STYLE.font_size_section
    font_size_contact_pt: int = _DEFAULT_STYLE.font_size_contact
    margin_top_in: float = _DEFAULT_STYLE.margin_top
    margin_bottom_in: float = _DEFAULT_STYLE.margin_bottom
    margin_left_in: float = _DEFAULT_STYLE.margin_left
    margin_right_in: float = _DEFAULT_STYLE.margin_right
    content_source: str = ""
    profile_placeholder: bool = False
    layout_not_final: bool = False
    total_bullets_rendered: int = 0
    page_count: int = 0
    trim_applied: bool = False
    skills_trimmed: int = 0
    bullets_trimmed: int = 0
    trim_hit_floor: bool = False
    layout_warnings: list = field(default_factory=list)
    missing_contact_fields: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "file_path":                self.file_path,
            "render_method":            self.render_method,
            "layout_preset":            self.layout_preset,
            "font_name":                self.font_name,
            "font_size_name_pt":        self.font_size_name_pt,
            "font_size_role_pt":        self.font_size_role_pt,
            "font_size_body_pt":        self.font_size_body_pt,
            "font_size_section_pt":     self.font_size_section_pt,
            "font_size_contact_pt":     self.font_size_contact_pt,
            "margin_top_in":            self.margin_top_in,
            "margin_bottom_in":         self.margin_bottom_in,
            "margin_left_in":           self.margin_left_in,
            "margin_right_in":          self.margin_right_in,
            "content_source":           self.content_source,
            "profile_placeholder":      self.profile_placeholder,
            "layout_not_final":         self.layout_not_final,
            "total_bullets_rendered":   self.total_bullets_rendered,
            "page_count":               self.page_count,
            "trim_applied":             self.trim_applied,
            "skills_trimmed":           self.skills_trimmed,
            "bullets_trimmed":          self.bullets_trimmed,
            "trim_hit_floor":           self.trim_hit_floor,
            "layout_warnings":          self.layout_warnings,
            "missing_contact_fields":   self.missing_contact_fields,
        }


# ==============================================================================
# PAGE OVERFLOW DETECTION
# ==============================================================================

def get_body_line_height_pt(style: "ResumeStyle | None" = None) -> int:
    return (style or _active_style.get()).font_size_body


def check_page_overflow(pdf_path: str) -> tuple[int, float]:
    """Measure overflow directly on the already-rendered PDF via pymupdf —
    same measurement logic docx_renderer.py used, minus the docx2pdf
    conversion step, since WeasyPrint already produced the final PDF
    directly. Returns (page_count, overflow_height_pts): the height of all
    text content on page 2 (0.0 if page_count == 1). Caller classifies trim
    severity against the actually-used style's body line height."""
    import fitz  # pymupdf

    doc = fitz.open(pdf_path)
    try:
        page_count = len(doc)
        overflow_height = 0.0
        if page_count >= 2:
            page2 = doc[1]
            blocks = page2.get_text("blocks")
            if blocks:
                top    = min(b[1] for b in blocks)
                bottom = max(b[3] for b in blocks)
                overflow_height = bottom - top
        return page_count, overflow_height
    finally:
        doc.close()


# ==============================================================================
# MAIN RENDER FUNCTION — RESUME
# ==============================================================================

def render_resume_pdf(
    draft3_dict: dict,
    application_id: str,
    company_name: str,
    job_title: str,
    output_base_path: Path = None,
    output_path: Path = None,
    *,
    user_id: str | None = None,
    style_preset: str | None = None,
    force_education_page_break: bool = False,
) -> RenderMetadata:
    """Render the resume to a .pdf file from the Draft 3 package. Reads the
    latest available candidate-facing content; pulls employer names, dates,
    and education from master_inventory.yaml. Does NOT rewrite, compress,
    or modify content.

    force_education_page_break: when True, Education (and everything after
    it — Licenses, Skills) starts on a fresh page with the header band
    repeated at the top, banner style only. Caller-driven, not automatic —
    pipeline/nodes.py's trim loop only sets this on a second, final render
    pass once it has already committed to a 2-page document (page_target
    > 1 and the content genuinely needs it), so a resume that fits on 1
    page is never forced to 2 just to give Education its own page (Joe,
    2026-08-10 — Skills was orphaning alone at the top of page 2 with no
    banner and no top margin, since @page has zero margin and the body's
    top padding only ever applies once, before the first page)."""
    if output_base_path is None:
        output_base_path = Path(__file__).parent.parent / "outputs"

    style = activate_style(user_id, style_preset)

    meta = RenderMetadata()
    meta.layout_preset         = style.name
    meta.font_name              = style.font_name
    meta.font_size_name_pt      = style.font_size_name
    meta.font_size_role_pt      = style.font_size_role
    meta.font_size_body_pt      = style.font_size_body
    meta.font_size_section_pt   = style.font_size_section
    meta.font_size_contact_pt   = style.font_size_contact
    meta.margin_top_in          = style.margin_top
    meta.margin_bottom_in       = style.margin_bottom
    meta.margin_left_in         = style.margin_left
    meta.margin_right_in        = style.margin_right

    content, source_label = select_content_source(draft3_dict)
    meta.content_source = source_label
    if source_label == "empty_fallback":
        meta.layout_warnings.append("Content source was empty. PDF is a skeleton only.")

    try:
        inv             = load_inventory(user_id)
        education_block = inv.get("education", {})
        licenses        = inv.get("licenses", []) or []
    except Exception as exc:
        meta.layout_warnings.append(f"Could not load inventory: {exc}")
        inv = {}
        education_block = {}
        licenses = []

    profile_text = (content.get("profile") or "").strip()
    if not profile_text:
        profile_text = PROFILE_PLACEHOLDER
        meta.profile_placeholder = True
        meta.layout_not_final    = True
        meta.layout_warnings.append(
            "Profile is a placeholder (~55-word realistic length used). "
            "Layout may shift after V2 profile generation."
        )

    out_dir = output_base_path / application_id
    out_dir.mkdir(parents=True, exist_ok=True)
    if output_path is not None:
        pdf_path = Path(output_path)
    else:
        existing_versions = [
            int(m.group(1))
            for f in out_dir.glob("resume_draft_v*.pdf")
            if (m := __import__("re").match(r"resume_draft_v(\d+)\.pdf$", f.name))
        ]
        next_version = max(existing_versions, default=0) + 1
        pdf_path = out_dir / f"resume_draft_v{next_version}.pdf"
    meta.file_path = str(pdf_path)

    # ===========================================================
    # BUILD HTML
    # ===========================================================
    identity = inv.get("identity", {})
    body_parts = []

    if style.header_style == "clean":
        body_parts.append('<div class="content">')
        body_parts.append(_render_header_clean(identity.get("name", ""), identity, style, right_text=profile_text))
    else:
        body_parts.append(_render_header_band(identity.get("name", ""), _build_contact_line(identity), style))
        body_parts.append('<div class="content">')
        body_parts.append(_render_section_header("Profile"))
        body_parts.append(f'<div style="margin-bottom:1pt;">{_e(profile_text)}</div>')
        body_parts.append(_render_section_divider(style))

    # --- Experience ---
    # "clean" header style matches the second user's real reference resumes, which
    # never label this section at all — job entries follow the profile
    # directly, distinguished by the bold/accent-colored role header alone.
    if style.header_style != "clean":
        body_parts.append(_render_section_header("Experience"))

    total_bullets = 0
    for section in content.get("experience_sections", []):
        role_title = section.get("role_title", "")
        date_range = section.get("date_range", "")
        body_parts.append(_render_role_header(role_title, date_range))

        employer = section.get("employer", "")
        if employer:
            body_parts.append(_render_employer_line(employer))

        bullets_html = []
        for bullet in section.get("bullets", []):
            label_text = bullet.get("label", "")
            body_text  = bullet.get("text", "")
            full       = bullet.get("full_bullet", "")
            label_source = bullet.get("label_source", "")

            if label_text and body_text:
                label, text = label_text.strip(), body_text.strip()
            elif full:
                label, text = split_bullet(full)
                label_source = ""  # this fallback split has no source info
            else:
                label, text = "", ""
                meta.layout_warnings.append(
                    f"Empty bullet in section '{role_title}' — check draft content."
                )

            bullets_html.append(_render_bullet(label, text, style, label_source))
            total_bullets += 1
        if bullets_html:
            body_parts.append(f'<ul class="bullet-list">{"".join(bullets_html)}</ul>')

    meta.total_bullets_rendered = total_bullets
    if total_bullets < 7:
        meta.layout_warnings.append(
            f"Unusually low bullet count: {total_bullets}. "
            f"Check draft content and audit results."
        )
    body_parts.append(_render_section_divider(style))

    # --- Education (and everything after it) starts a fresh page, banner
    # repeated, when the trim loop has already committed to 2 pages. Close
    # .content first — the band must sit outside it (full-bleed background,
    # not indented by content's left/right padding) exactly like page 1's
    # banner does, then reopen .content for Education itself. See
    # force_education_page_break's docstring above for why this is
    # caller-driven rather than an unconditional style default.
    if force_education_page_break and style.header_style != "clean":
        body_parts.append("</div>")  # close .content early
        body_parts.append('<div style="break-before: page;">')
        body_parts.append(_render_header_band(identity.get("name", ""), _build_contact_line(identity), style))
        body_parts.append("</div>")
        body_parts.append('<div class="content">')

    # --- Education ---
    body_parts.append(_render_section_header("Education"))
    if not education_block.get("institution"):
        meta.layout_warnings.append("Education text not found in inventory.")
    body_parts.append(_render_education(education_block))
    body_parts.append(_render_section_divider(style))

    # --- Licenses (only when non-empty) ---
    if licenses:
        body_parts.append(_render_section_header("Licenses"))
        body_parts.append(_render_licenses(licenses))
        body_parts.append(_render_section_divider(style))

    # --- Skills (last section — no trailing divider) ---
    body_parts.append(_render_section_header("Skills"))
    skills = content.get("skills", [])
    if skills:
        body_parts.append(_render_skills(skills))
    else:
        meta.layout_warnings.append("No skills found in content.")
        body_parts.append("<div>[Skills not available]</div>")

    body_parts.append("</div>")  # close .content

    html_doc = f"""<!DOCTYPE html>
    <html><head><meta charset="utf-8"><style>{_base_css(style)}</style></head>
    <body>{''.join(body_parts)}</body></html>"""

    # ===========================================================
    # RENDER TO PDF
    # ===========================================================
    import weasyprint
    weasyprint.HTML(string=html_doc).write_pdf(str(pdf_path))

    page_count, _ = check_page_overflow(str(pdf_path))
    meta.page_count = page_count

    meta_path = out_dir / "render_metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta.to_dict(), f, indent=2)

    return meta


# ==============================================================================
# MAIN RENDER FUNCTION — COVER LETTER (prose)
# ==============================================================================

def render_cover_letter_pdf(
    cover_letter_dict: dict,
    application_id: str,
    company_name: str,
    job_title: str,
    output_base_path: Path,
    *,
    user_id: str | None = None,
    style_preset: str | None = None,
) -> dict:
    """Render the prose cover letter from final_cover_letter["letter_text"]
    directly to PDF. Returns a metadata dict with file_path and key
    quality fields."""
    style = activate_style(user_id, style_preset)

    out_dir = output_base_path / application_id
    out_dir.mkdir(parents=True, exist_ok=True)

    existing_versions = [
        int(m.group(1))
        for f in out_dir.glob("cover_letter_v*.pdf")
        if (m := __import__("re").match(r"cover_letter_v(\d+)\.pdf$", f.name))
    ]
    next_version = max(existing_versions, default=0) + 1
    pdf_path = out_dir / f"cover_letter_v{next_version}.pdf"

    letter_text = (cover_letter_dict.get("cover_letter_draft") or cover_letter_dict.get("letter_text", "")).strip()

    import re as _re
    letter_text = _re.sub(r'\n+[\w.+-]+@[\w.-]+\.\w+\s*$', '', letter_text).strip()

    try:
        identity = load_inventory(user_id).get("identity", {})
    except Exception:
        identity = {}

    title_html = f'<div style="text-align:center; margin-bottom:14pt;"><span class="display-font" style="font-size:{style.font_size_section}pt; color:#{style.color_section_header};">{_e(company_name)} - {_e(job_title)}</span></div>'

    salutation = cover_letter_dict.get("salutation")
    if not salutation:
        from pipeline.company_research import derive_team_label
        team_label = derive_team_label(job_title)
        salutation = f"Dear {company_name} {team_label} Team," if team_label else f"Dear {company_name} Hiring Team,"

    letter_body_parts = [f'<div style="margin-bottom:12pt;">{_e(salutation)}</div>']

    for para_text in letter_text.split("\n\n"):
        para_text = para_text.strip()
        if not para_text:
            continue
        lines = para_text.split("\n")
        if len(lines) == 1 or not any(l.startswith("- ") for l in lines):
            letter_body_parts.append(f'<div style="margin-bottom:10pt;">{_e(para_text)}</div>')
        else:
            # Group consecutive "- " lines into one real <ul>, same
            # ToUnicode-safe list-marker approach as the resume's bullets
            # (see the .bullet-list CSS comment) — flush whenever a
            # non-bullet line breaks the run, and at the end.
            pending_bullets: list[str] = []

            def flush_bullets():
                if pending_bullets:
                    letter_body_parts.append(f'<ul class="bullet-list">{"".join(pending_bullets)}</ul>')
                    pending_bullets.clear()

            for i, line in enumerate(lines):
                line = line.strip()
                if not line:
                    continue
                is_last = (i == len(lines) - 1)
                margin = "10pt" if is_last else "3pt"
                if line.startswith("- "):
                    pending_bullets.append(f'<li style="margin-bottom:{margin};">{_e(line[2:])}</li>')
                else:
                    flush_bullets()
                    letter_body_parts.append(f'<div style="margin-bottom:{margin};">{_e(line)}</div>')
            flush_bullets()

    # Closing signature — no email line, contact info already appears in
    # the header. Real per-user identity, never a hardcoded name.
    letter_body_parts.append('<div style="margin-bottom:4pt;"></div>')
    letter_body_parts.append('<div style="margin-bottom:2pt;">Sincerely,</div>')
    letter_body_parts.append('<div style="margin-bottom:2pt;"></div>')
    letter_body_parts.append(f'<div>{_e(identity.get("name", ""))}</div>')

    if style.header_style == "clean":
        header_html = _render_header_clean(identity.get("name", ""), identity, style)
        full_body = '<div class="content">' + header_html + title_html + "".join(letter_body_parts) + "</div>"
    else:
        # header_band already emits its own full-bleed markup; content
        # wrapper opens after it.
        band_html = _render_header_band(identity.get("name", ""), _build_contact_line(identity), style)
        full_body = band_html + '<div class="content">' + title_html + "".join(letter_body_parts) + "</div>"

    html_doc = f"""<!DOCTYPE html>
    <html><head><meta charset="utf-8"><style>{_base_css(style)}</style></head>
    <body>{full_body}</body></html>"""

    import weasyprint
    weasyprint.HTML(string=html_doc).write_pdf(str(pdf_path))

    meta = {
        "file_path": str(pdf_path),
        "application_id": application_id,
        "company_name": company_name,
        "job_title": job_title,
        "word_count": cover_letter_dict.get("word_count"),
        "spine_used": cover_letter_dict.get("spine_used"),
        "forbidden_phrase_check": cover_letter_dict.get("forbidden_phrase_check"),
        "elaboration_flag_count": len(cover_letter_dict.get("elaboration_flags", [])),
        "fact_gap_count": len(cover_letter_dict.get("fact_gaps", [])),
        "structural_symmetry_flag": cover_letter_dict.get("structural_symmetry_flag"),
    }

    meta_path = out_dir / "cover_letter_metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    return meta
