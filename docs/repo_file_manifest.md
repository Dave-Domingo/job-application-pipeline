# Repo File Manifest
# Job Application Pipeline — Joe Whitfield
# Last updated: 2026-08-24
# Purpose: Map of every significant file/directory in the repo, for anyone
# browsing this codebase on GitHub. Do not paste full source code here —
# brief descriptions only.

---

## How the pieces fit together

The live app is **React (`frontend/`) + FastAPI (`api/`)**, started via
`start.bat` / `start.ps1` (`uvicorn api.main:app` + the Vite dev server).
`api/` calls into `pipeline/` for all actual pipeline logic; `pipeline/`
never talks to the frontend directly. `prompts/` holds the LLM prompt
templates each pipeline node sends to a model; `config/` holds
global (shared-across-users) settings; each user's own data lives under
`users/{user_id}/` (not present in this public copy — see `examples/`
for two complete, fully synthetic example accounts instead).

An earlier CLI batch workflow and a Streamlit dashboard preceded the
React/FastAPI app; both are retired and not included in this public copy.

---

## Root

| File | Purpose |
|---|---|
| README.md | Project overview, run instructions |
| main.py | Entry point (see `start.bat`/`start.ps1` for the actual launch sequence) |
| pyproject.toml / uv.lock | Python project definition and locked dependencies |
| .env.example | Template for required API keys and config, with stub_mode notes |
| .gitignore / .dockerignore | Excludes `.env`, `node_modules`, `dist`, local DB files, etc. |
| Dockerfile / docker-compose.yml / docker-compose.dev.yml / Caddyfile | Containerized deployment config |
| start.bat / start.ps1 | Launches the FastAPI backend and Vite frontend together |

---

## api/

FastAPI backend. `main.py` is the app entry point; `auth.py` and
`database.py` handle authentication and the SQLite connection.
`routers/` holds one file per resource area:

| File | Purpose |
|---|---|
| routers/pipeline.py | Runs the pipeline against a job application, node by node |
| routers/applications.py | CRUD + status for job applications |
| routers/intake.py | Job/JD intake endpoints |
| routers/profile.py | Reads/writes a user's inventory (facts, bullets, skills, chapters) |
| routers/agentic_chat.py | The conversational self-serve onboarding/schematic-building flow |
| routers/auth_router.py | Registration/login |
| routers/tracker.py | Application tracker board endpoints |

---

## pipeline/

Core pipeline logic — one module per node or shared utility. Node modules
take an `ApplicationPacket` (`packet.py`) and return an updated one.
`paths.py` and `config_loader.py` resolve every user-scoped and global
file path; no other module should hardcode a path. Grouped roughly by
stage:

**Intake / scoring:** `jd_parser.py`, `jd_extractor.py`,
`jd_intake_extractor.py`, `fit_scorer.py`

**Retrieval / inventory:** `retriever.py`, `inventory.py`,
`inventory_validator.py`, `embedder.py`

**Resume generation:** `resume_writer.py`, `resume_styles.py`,
`profile_generator.py`, `gap_analyzer.py`, `clarification_gate.py`,
`draft2_generator.py`, `independent_reviewer.py`, `reconciler.py`,
`audit_resume.py`, `pdf_renderer.py`

**Cover letter generation:** `cover_letter_writer.py`,
`cover_letter_branch.py`, `cover_letter_planning.py`,
`cover_letter_validation.py`, `opening_builder.py`, `company_research.py`,
`source_evidence.py`

**Custom answers:** `custom_question_writer.py`, `custom_answer_validation.py`

**Onboarding / self-serve:** `onboarding_promotion.py`,
`schematic_promotion.py`, `self_serve_draft.py`, `agentic_chat_driver.py`

**Orchestration / shared:** `nodes.py` (calls every node in sequence),
`db.py` (all SQLite CRUD), `packet.py`, `schemas.py`, `paths.py`,
`config_loader.py`, `model_caller.py`, `json_repair.py`, `exceptions.py`,
`master_update_applier.py`, `review_assembler.py`

---

## prompts/

LLM prompt templates — one file per model call the pipeline makes. Each
file's own header comment states which node calls it and what model it's
written for. Includes resume/cover-letter generation and review prompts,
the agentic self-serve onboarding prompts (`agentic_chat_*`,
`self_serve_draft_*`), and research prompts (`company_research.md`,
`salutation_research.md`).

---

## config/

Global (shared-across-every-user) settings, loaded by
`pipeline/config_loader.py`. Anything that reflects one person's own
judgment calls (role families, forbidden claims, skills) lives per-user
under `users/{user_id}/inventory/` instead — see that file's own header
comment for why.

| File | Purpose |
|---|---|
| models.yaml | Model assignment per pipeline node |
| scoring_rules.yaml | Fit-score weights, salary-band structure, location modifiers |
| coverage_keywords.yaml | Generic JD-concept → keyword synonyms for requirement-coverage matching |
| requirement_theme_map.yaml | Generic JD-concept → theme-category map for retrieval scoring |
| resume_config.yaml | Chapter weighting/slot constraints per role family |

---

## users/ (not present in this public copy) / examples/

In the live app, each user's data lives under `users/{user_id}/` —
inventory, forbidden claims, role families, skills pool, personal
schematics. That directory doesn't exist in this public copy (no real
user accounts are included). `examples/` holds two complete, fully
synthetic example accounts (`joe_whitfield/`, `jane_bellamy/`) with the
same structure, so the data model is visible without any real user's data.

---

## frontend/

React + TypeScript app (Vite). `src/pages/` holds one component per major
screen (Applications, Profile, agentic chat, onboarding flows); `src/api/`
holds the typed API client; `src/components/` holds shared UI pieces;
`src/types/` holds shared TypeScript types mirroring the backend's
Pydantic schemas.

---

## scripts/

Diagnostic and setup utilities, run directly with `python scripts/X.py`.
`init_db.py` and `create_user.py` are setup; `check_*.py` scripts each
inspect one piece of pipeline output (parsed JD, draft, audit report,
review package, etc.) without needing the frontend running.
`scripts/migrations/` holds one-off DB schema migrations, applied in order.

---

## tests/

Automated tests, including the AI-branch classification suite
(`test_ai_branch.py`) and a fixture directory for model-integration
readiness checks.

---

## docs/

| File | Purpose |
|---|---|
| repo_file_manifest.md | This file. |
| cover_letter_construction_schematic.md | The authoritative methodology the cover-letter prompts implement — thesis derivation, proof-plan structure, spine framework. Referenced directly by `prompts/cover_letter_planner.md`. |

Internal build-process documentation (feature specs, migration plans,
design subspecs) is intentionally not included in this public copy — it
documents how features were built, not how the live pipeline behaves, and
isn't needed to understand or run the app.
