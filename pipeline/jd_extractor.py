# pipeline/jd_extractor.py
# Extracts JD text from an uploaded file (PDF, DOCX, or plain text) for the
# intake dashboard. Deterministic file-format handling only — no model
# calls. Structured field extraction (company, title, requirements) stays
# with parse_jd downstream; this module's only job is getting raw JD text
# out of whatever file format it arrived in.
#
# Extraction quality varies a lot by source (clean text-based PDF vs.
# multi-column layout vs. scanned image), so the result is always treated
# as a starting point for Joe to review and edit, never auto-submitted.

from dataclasses import dataclass


@dataclass
class JDExtractionResult:
    text: str
    word_count: int
    char_count: int
    warnings: list[str]


def extract_jd_text(uploaded_file) -> JDExtractionResult:
    """
    uploaded_file: a Streamlit UploadedFile (has .name and .read()/.getvalue()).
    Dispatches by file extension. Raises ValueError for unsupported formats —
    caller should catch and show a clean message rather than a traceback.
    """
    name = uploaded_file.name.lower()

    if name.endswith(".txt"):
        text = _extract_txt(uploaded_file)
    elif name.endswith(".pdf"):
        text = _extract_pdf(uploaded_file)
    elif name.endswith(".docx"):
        text = _extract_docx(uploaded_file)
    else:
        raise ValueError(
            f"Unsupported file type: {uploaded_file.name}. "
            "Upload a .pdf, .docx, or .txt file, or paste the JD text directly."
        )

    warnings = _check_extraction_quality(text)

    return JDExtractionResult(
        text=text,
        word_count=len(text.split()),
        char_count=len(text),
        warnings=warnings,
    )


def _extract_txt(uploaded_file) -> str:
    raw = uploaded_file.getvalue()
    return raw.decode("utf-8", errors="replace")


def _extract_pdf(uploaded_file) -> str:
    import fitz  # PyMuPDF
    raw = uploaded_file.getvalue()
    doc = fitz.open(stream=raw, filetype="pdf")
    pages = [page.get_text() for page in doc]
    doc.close()
    return "\n".join(pages)


def _extract_docx(uploaded_file) -> str:
    from docx import Document
    import io
    doc = Document(io.BytesIO(uploaded_file.getvalue()))
    return "\n".join(p.text for p in doc.paragraphs)


def _check_extraction_quality(text: str) -> list[str]:
    """
    Soft heuristics only — flag likely-bad extraction so Joe checks before
    submitting, not a reliable classifier. False positives are expected on
    unusual layouts (heavy bullet formatting, tables); false negatives are
    expected on subtly garbled text. The real safety net is that the
    extracted text stays editable, not this check.
    """
    warnings = []
    stripped = text.strip()

    if len(stripped) < 50:
        warnings.append(
            "Extracted text is very short. If this is a scanned or "
            "image-only PDF, there may be no readable text layer — "
            "paste the JD manually or upload a text-based PDF/DOCX instead."
        )
        return warnings

    whitespace_ratio = sum(1 for c in stripped if c.isspace()) / len(stripped)
    if whitespace_ratio < 0.05:
        warnings.append(
            "Extracted text has unusually few spaces/line breaks for its "
            "length — this can happen with garbled PDF extraction. Review "
            "the text below carefully before submitting."
        )

    return warnings
