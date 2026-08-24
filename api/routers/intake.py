from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from api.auth import get_current_user
from api.database import get_db
from api.models import Application, User

router = APIRouter(prefix="/api/intake", tags=["intake"])


class ExtractRequest(BaseModel):
    jd_text: str
    filename: Optional[str] = None


@router.post("/extract")
def extract_fields(
    body: ExtractRequest,
    user: User = Depends(get_current_user),
):
    """Dry-run field extraction — returns fields for review, does not save."""
    from pipeline.jd_intake_extractor import extract_jd_intake_fields
    try:
        fields = extract_jd_intake_fields(body.jd_text, filename=body.filename, user_id=user.username)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {
        "company_name": fields.company_name.value,
        "company_confidence": fields.company_name.confidence,
        "job_title": fields.job_title.value,
        "job_title_confidence": fields.job_title.confidence,
        "role_family": fields.role_family.value,
        "salary_min": fields.salary.salary_min,
        "salary_max": fields.salary.salary_max,
        "salary_source": fields.salary.salary_source,
        "salary_confidence": fields.salary.confidence,
        "cover_letter_required": fields.cover_letter_required.value,
    }


class SingleIntakeRequest(BaseModel):
    company_name: str
    job_title: str
    job_description: str
    role_family: Optional[str] = None
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_source: Optional[str] = "unknown"
    cover_letter_required: bool = False
    notes: Optional[str] = None


@router.post("/single", status_code=201)
def intake_single(
    body: SingleIntakeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Same company_name+job_title dedup intake_bulk already has —
    # missing here was a real inconsistency (a pasted JD had no
    # protection a bulk-uploaded one already got), not an intentional
    # difference. Needed so Stage 3's "JD I've already applied to"
    # reference case works the same whether the user pastes or uploads
    # (internal design notes (not in this public copy) §4.1).
    existing = db.query(Application).filter(
        Application.user_id == user.id,
        Application.company_name == body.company_name,
        Application.job_title == body.job_title,
    ).first()
    if existing:
        return {
            "id": existing.id,
            "company_name": existing.company_name,
            "job_title": existing.job_title,
            "duplicate": True,
        }

    app = Application(
        user_id=user.id,
        company_name=body.company_name,
        job_title=body.job_title,
        job_description=body.job_description,
        role_family=body.role_family,
        salary_min=body.salary_min,
        salary_max=body.salary_max,
        salary_source=body.salary_source,
        cover_letter_required=body.cover_letter_required,
        notes=body.notes,
        status="intake_complete",
        next_step="jd_parse",
    )
    db.add(app)
    db.commit()
    db.refresh(app)
    return {"id": app.id, "company_name": app.company_name, "job_title": app.job_title, "duplicate": False}


@router.post("/bulk")
async def intake_bulk(
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Bulk PDF/DOCX/TXT intake. Each file is processed independently —
    a failure on one file does not affect the rest.
    """
    from pipeline.jd_extractor import extract_jd_text
    from pipeline.jd_intake_extractor import extract_jd_intake_fields
    import io

    succeeded = []
    needs_review = []
    failed = []

    def _parse_filename(filename: str) -> tuple[str | None, str | None]:
        """Extract company and job title from filename conventions like
        'Company - Title.pdf' or 'Company_Title.pdf'."""
        import os
        stem = os.path.splitext(filename)[0].strip()
        for sep in [" - ", " – ", " | ", " — "]:
            if sep in stem:
                parts = stem.split(sep, 1)
                return parts[0].strip() or None, parts[1].strip() or None
        # Single token — can't split, return as job title only
        return None, stem or None

    for f in files:
        try:
            content = await f.read()
            file_like = io.BytesIO(content)
            file_like.name = f.filename

            extraction = extract_jd_text(file_like)
            fields = extract_jd_intake_fields(extraction.text, filename=f.filename, user_id=user.username)

            company = fields.company_name.value
            title = fields.job_title.value

            # Filename fallback: if LLM missed company or title, parse the filename
            if not company or not title:
                fn_company, fn_title = _parse_filename(f.filename)
                if not company:
                    company = fn_company
                if not title:
                    title = fn_title

            if not company or not title:
                needs_review.append({
                    "filename": f.filename,
                    "text": extraction.text[:2000],
                    "company_name": company,
                    "job_title": title,
                })
                continue

            # Duplicate check — skip if same user already has this company+title
            existing = db.query(Application).filter(
                Application.user_id == user.id,
                Application.company_name == company,
                Application.job_title == title,
            ).first()
            if existing:
                succeeded.append({
                    "filename": f.filename,
                    "id": existing.id,
                    "company_name": existing.company_name,
                    "job_title": existing.job_title,
                    "salary_min": existing.salary_min,
                    "salary_max": existing.salary_max,
                    "salary_source": existing.salary_source,
                    "duplicate": True,
                })
                continue

            app = Application(
                user_id=user.id,
                company_name=company,
                job_title=title,
                job_description=extraction.text,
                role_family=fields.role_family.value if fields.role_family.value else None,
                salary_min=fields.salary.salary_min,
                salary_max=fields.salary.salary_max,
                salary_source=fields.salary.salary_source,
                status="intake_complete",
                next_step="jd_parse",
            )
            db.add(app)
            db.commit()
            db.refresh(app)

            succeeded.append({
                "filename": f.filename,
                "id": app.id,
                "company_name": app.company_name,
                "job_title": app.job_title,
                "salary_min": app.salary_min,
                "salary_max": app.salary_max,
                "salary_source": app.salary_source,
            })

        except Exception as e:
            failed.append({"filename": f.filename, "error": str(e)})

    return {"succeeded": succeeded, "needs_review": needs_review, "failed": failed}
