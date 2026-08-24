import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import get_db
from api.models import Application, Draft, TrackerCard, User
from pipeline.config_loader import get_role_family_names

router = APIRouter(prefix="/api/applications", tags=["applications"])


@router.get("/")
def list_applications(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    apps = (
        db.query(Application)
        .filter(Application.user_id == user.id)
        .order_by(Application.created_at.desc())
        .all()
    )

    # Pull fit_category from resume draft v1 for each app in one query
    app_ids = [a.id for a in apps]
    drafts = (
        db.query(Draft)
        .filter(
            Draft.application_id.in_(app_ids),
            Draft.draft_type == "resume",
            Draft.draft_version == 1,
        )
        .all()
    )
    fit_category_by_app: dict[int, str | None] = {}
    for d in drafts:
        try:
            payload = json.loads(d.draft_json or "{}")
            fit_category_by_app[d.application_id] = payload.get("fit_scores", {}).get("fit_category")
        except Exception:
            pass

    return [
        {
            "id": a.id,
            "company_name": a.company_name,
            "job_title": a.job_title,
            "role_family": a.role_family,
            "salary_min": a.salary_min,
            "salary_max": a.salary_max,
            "salary_source": a.salary_source,
            "status": a.status,
            "next_step": a.next_step,
            "cover_letter_required": a.cover_letter_required,
            "output_folder": a.output_folder,
            "fit_category": fit_category_by_app.get(a.id),
            "created_at": a.created_at.isoformat(),
            "updated_at": a.updated_at.isoformat(),
        }
        for a in apps
    ]


@router.get("/{app_id}")
def get_application(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    a = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not a:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Application not found")
    return {
        "id": a.id,
        "company_name": a.company_name,
        "job_title": a.job_title,
        "role_family": a.role_family,
        "salary_min": a.salary_min,
        "salary_max": a.salary_max,
        "salary_source": a.salary_source,
        "job_description": a.job_description,
        "status": a.status,
        "next_step": a.next_step,
        "cover_letter_required": a.cover_letter_required,
        "notes": a.notes,
        "output_folder": a.output_folder,
        "dismissed_gap_requirements": a.dismissed_gap_requirements,
        "created_at": a.created_at.isoformat(),
        "updated_at": a.updated_at.isoformat(),
    }


class StatusUpdate(BaseModel):
    status: str


class RoleFamilyUpdate(BaseModel):
    role_family: str


@router.patch("/{app_id}/role-family")
def update_role_family(
    app_id: int,
    body: RoleFamilyUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    valid_role_families = get_role_family_names(user_id=user.username)
    if body.role_family not in valid_role_families:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid role_family. Valid values: {sorted(valid_role_families)}",
        )
    a = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not a:
        raise HTTPException(status_code=404, detail="Application not found")
    a.role_family = body.role_family
    db.commit()
    db.refresh(a)
    return {"id": a.id, "role_family": a.role_family}


@router.patch("/{app_id}/status")
def update_status(
    app_id: int,
    body: StatusUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    a = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not a:
        raise HTTPException(status_code=404, detail="Application not found")
    a.status = body.status
    # Auto-create tracker card on submit if one doesn't exist
    if body.status == "submitted":
        existing = db.query(TrackerCard).filter(
            TrackerCard.application_id == app_id, TrackerCard.user_id == user.id
        ).first()
        if not existing:
            card = TrackerCard(
                user_id=user.id,
                application_id=app_id,
                company_name=a.company_name,
                job_title=a.job_title,
                salary_min=a.salary_min,
                salary_max=a.salary_max,
                salary_source=a.salary_source,
                applied_date=datetime.now(timezone.utc),
                funnel_status="applied",
            )
            db.add(card)
    db.commit()
    db.refresh(a)
    return {"id": a.id, "status": a.status}


@router.get("/{app_id}/pdfs")
def list_pdfs(
    app_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    a = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not a:
        raise HTTPException(status_code=404, detail="Application not found")
    if not a.output_folder:
        return []
    folder = Path(a.output_folder)
    if not folder.exists():
        return []
    return [
        {"name": f.name, "size": f.stat().st_size}
        for f in sorted(folder.glob("*.pdf"))
    ]


@router.get("/{app_id}/pdfs/{filename}")
def download_pdf(
    app_id: int,
    filename: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    a = db.query(Application).filter(
        Application.id == app_id, Application.user_id == user.id
    ).first()
    if not a or not a.output_folder:
        raise HTTPException(status_code=404, detail="Not found")
    path = Path(a.output_folder) / filename
    # Prevent path traversal
    if not path.resolve().is_relative_to(Path(a.output_folder).resolve()):
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path=str(path), media_type="application/pdf", filename=filename)
