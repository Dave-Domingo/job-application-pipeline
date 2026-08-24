from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import create_access_token, get_current_user, verify_password
from api.database import get_db
from api.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])


# Self-registration was removed 2026-08-06 (cloud migration) — the app
# spends real API credits (Anthropic/OpenAI/Gemini) on every use, so open
# signup would let any stranger who finds the URL run up real charges.
# Accounts are created directly by Joe instead: scripts/create_user.py.
# See internal design notes (not in this public copy)'s security section.


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    user_id: int


@router.post("/login", response_model=TokenResponse)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == form.username).first()
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )
    token = create_access_token(user.id, user.username)
    return TokenResponse(access_token=token, username=user.username, user_id=user.id)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"user_id": user.id, "username": user.username, "email": user.email}
