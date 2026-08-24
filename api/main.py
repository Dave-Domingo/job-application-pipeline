# Explicit .env loading — this used to be an implicit side effect of
# importing litellm (litellm/__init__.py calls load_dotenv() itself), which
# only worked because litellm happened to get imported before anything read
# an env var. That's fragile (breaks if import order ever changes, and a
# container deploy has no .env file at all — see internal design notes (not in this public copy)'s
# secrets section) and it has to run before api.auth's module-level
# JWT_SECRET_KEY check, so it's the very first thing this file does.
from dotenv import load_dotenv
load_dotenv()

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from api.database import Base, engine
from api.routers import agentic_chat, applications, auth_router, intake, pipeline, profile, tracker

app = FastAPI(title="Job Pipeline API", version="0.1.0")

origins = os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(applications.router)
app.include_router(intake.router)
app.include_router(tracker.router)
app.include_router(profile.router)
app.include_router(pipeline.router)
app.include_router(agentic_chat.router)


@app.on_event("startup")
def create_tables():
    Base.metadata.create_all(bind=engine)
    # SQLite column migrations — create_all won't add columns to existing tables
    with engine.connect() as conn:
        existing = [row[1] for row in conn.execute(
            __import__("sqlalchemy").text("PRAGMA table_info(applications)")
        )]
        if "custom_questions" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN custom_questions TEXT"
            ))
            conn.commit()
        if "date_found" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN date_found DATETIME"
            ))
            conn.commit()
        if "output_folder" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN output_folder VARCHAR(512)"
            ))
            conn.commit()
        if "company_signal_type" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN company_signal_type VARCHAR(64)"
            ))
            conn.commit()
        if "company_signal_text" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN company_signal_text TEXT"
            ))
            conn.commit()
        if "company_signal_source" not in existing:
            conn.execute(__import__("sqlalchemy").text(
                "ALTER TABLE applications ADD COLUMN company_signal_source VARCHAR(256)"
            ))
            conn.commit()


@app.get("/health")
def health():
    return {"status": "ok"}


# --- Frontend static files + SPA fallback ---
# Serves the built React app (frontend/dist/, produced by `npm run build`)
# from this same process/port — see internal design notes (not in this public copy) Section
# 3.2. Every real API route above lives under /api; this catch-all must
# stay registered last (FastAPI matches routes in registration order) so
# it never shadows them. Anything that isn't a real built file falls
# through to index.html, so client-side routes (React Router) work on
# direct navigation or a page refresh, not just in-app navigation — a
# plain static-file mount alone has no concept of that and would 404.
#
# Guarded by existence check: frontend/dist/ doesn't exist in native local
# dev (Vite's own dev server on :5173 serves the frontend there instead,
# proxying /api to this backend — see frontend/vite.config.ts), only after
# a real `npm run build` (always true inside the Docker image).
_FRONTEND_DIST = Path(__file__).parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    @app.get("/{full_path:path}")
    def serve_frontend(full_path: str):
        candidate = _FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_FRONTEND_DIST / "index.html")
