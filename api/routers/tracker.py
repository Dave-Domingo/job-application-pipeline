from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import get_current_user
from api.database import get_db
from api.models import Note, TrackerCard, User

router = APIRouter(prefix="/api/tracker", tags=["tracker"])

VALID_STATUSES = {"applied", "screening", "interview", "offer", "rejected", "stagnant", "archived"}
STAGNANT_DAYS = 14
# Only cards stuck in "applied" go stagnant — others have active movement or terminal outcomes
STAGNANT_ELIGIBLE = {"applied"}


def _card_dict(card: TrackerCard) -> dict:
    return {
        "id": card.id,
        "application_id": card.application_id,
        "company_name": card.company_name,
        "job_title": card.job_title,
        "salary_min": card.salary_min,
        "salary_max": card.salary_max,
        "salary_source": card.salary_source,
        "funnel_status": card.funnel_status,
        "applied_date": card.applied_date.isoformat() if card.applied_date else None,
        "updated_at": card.updated_at.isoformat(),
        "notes": [{"id": n.id, "body": n.body, "created_at": n.created_at.isoformat()}
                  for n in card.notes],
    }


def _promote_stagnant(cards: list[TrackerCard], db: Session) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=STAGNANT_DAYS)
    changed = False
    for card in cards:
        if card.funnel_status not in STAGNANT_ELIGIBLE:
            continue
        updated = card.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if updated < cutoff:
            card.funnel_status = "stagnant"
            changed = True
    if changed:
        db.commit()


@router.get("/")
def list_cards(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cards = db.query(TrackerCard).filter(TrackerCard.user_id == user.id).all()
    _promote_stagnant(cards, db)
    return [_card_dict(c) for c in cards]


class CreateCardRequest(BaseModel):
    company_name: str
    job_title: str
    application_id: Optional[int] = None
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_source: Optional[str] = None
    applied_date: Optional[datetime] = None


@router.post("/", status_code=201)
def create_card(
    body: CreateCardRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    card = TrackerCard(
        user_id=user.id,
        application_id=body.application_id,
        company_name=body.company_name,
        job_title=body.job_title,
        salary_min=body.salary_min,
        salary_max=body.salary_max,
        salary_source=body.salary_source,
        applied_date=body.applied_date or datetime.now(timezone.utc),
        funnel_status="applied",
    )
    db.add(card)
    db.commit()
    db.refresh(card)
    return _card_dict(card)


class UpdateStatusRequest(BaseModel):
    funnel_status: str


@router.patch("/{card_id}/status")
def update_status(
    card_id: int,
    body: UpdateStatusRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body.funnel_status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of: {VALID_STATUSES}")
    card = db.query(TrackerCard).filter(
        TrackerCard.id == card_id, TrackerCard.user_id == user.id
    ).first()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    card.funnel_status = body.funnel_status
    db.commit()
    db.refresh(card)
    return _card_dict(card)


class AddNoteRequest(BaseModel):
    body: str


@router.post("/{card_id}/notes", status_code=201)
def add_note(
    card_id: int,
    body: AddNoteRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    card = db.query(TrackerCard).filter(
        TrackerCard.id == card_id, TrackerCard.user_id == user.id
    ).first()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    note = Note(card_id=card_id, body=body.body)
    db.add(note)
    db.commit()
    db.refresh(note)
    return {"id": note.id, "body": note.body, "created_at": note.created_at.isoformat()}
