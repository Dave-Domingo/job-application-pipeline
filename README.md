# Job Application Pipeline

A job-search companion built for selective, hands-on use. It reads a job
posting, pulls relevant facts from the applicant's own verified history,
and drafts a resume shaped to that specific role, with hard limits on
what it's allowed to claim. Nothing it produces is ever auto-submitted.
Every output ends at a human review step, where the person applying can
inspect and override any selection before anything goes out.

> **A note on this copy:** this is a sanitized public version of a tool
> that's actively in use. The two example accounts under `examples/`
> (`joe_whitfield/`, `jane_bellamy/`) are fully synthetic, simplified
> stand-ins for its two use cases, built to show the data model and
> pipeline behavior without exposing either person's own career details.
> No user data or internal build-process documentation appears here.

## The core design decision

Every claim the pipeline can generate traces back to a structured personal
inventory — facts, metrics, bullets, and skills, each tagged with a
verified confidence level and safe phrasing. The LLM layer never invents;
it selects, ranks, and writes prose from what's already been verified.
Python owns retrieval, scoring, format rules, and claim boundaries; the
model layer owns language generation only. That split is enforced
structurally, not just by prompting — deterministic checks run after
every generation step and can force a regeneration pass.

The cover letter system is built around a versioned "construction
schematic" (`docs/cover_letter_construction_schematic.md`) that the
writing prompts implement directly: thesis derivation, proof-plan
structure, spine selection, word-budget calibration. It's the difference
between "ask an LLM to write a cover letter" and a system that can explain
*why* a specific sentence exists in a specific letter.

## What it actually does

1. **Parse & score** a job description against the user's inventory —
   deterministic keyword/requirement matching, no model call needed for
   the baseline pass.
2. **Retrieve & rank** the most relevant resume bullets and cover-letter
   source material, with hard/soft deduplication and per-chapter slot
   allocation.
3. **Generate a resume draft**, enforced against a strict format contract
   (bullet counts, word/character budgets, page-fit rules).
4. **Analyze gaps** between what the JD asks for and what the draft
   covers, and surface only the questions that actually need a human
   answer.
5. **Write a cover letter** from the construction schematic — a real
   thesis, two proof paragraphs from distinct career chapters, a gap
   bridge, a close — never a generic template fill.
6. **Answer custom application questions**, classified by type and
   answered against the same verified-fact boundaries.
7. **Independently review and audit** every draft before it reaches the
   human — structural checks, claim-boundary checks, forbidden-phrase
   checks — then assemble a single review package with an explicit
   readiness status.

A self-serve onboarding flow (an agentic chat interface) can build a new
user's entire inventory — chapters, facts, bullets, skills, and a personal
writing schematic — from raw materials like an existing resume or old
cover letters, with the same verification discipline as everything else
in the pipeline.

## What it doesn't do

This is built to remove repetitive drafting labor, not to replace the
parts of a job search that require the person doing it:

- **It doesn't fabricate or embellish facts.** Every claim traces back to
  something the user actually verified — the model can select and phrase,
  never invent.
- **It doesn't build a network, improve a user's actual qualifications, or
  decide which opportunities are worth pursuing.** That judgment stays
  with the person, on purpose.
- **It doesn't replace hand-tailoring a cover letter to a specific
  opportunity**, and it isn't meant to be run as a mass-application tool —
  it's designed around deliberate, per-application judgment, not volume.
- **It's only as good as what it's given.** Thin or vague source material
  produces thin or vague output; the self-serve onboarding agent exists
  partly to help sharpen facts and stories toward concrete, evidence-backed
  claims, but it can only work with what's actually there.

## Architecture

- **Frontend:** React + TypeScript (Vite)
- **Backend:** FastAPI, SQLite
- **LLM layer:** Claude Sonnet (writing), Gemini Flash/Flash-Lite (parsing,
  scoring, review), GPT-4o-mini (factual audit) — model assignment is
  config-driven per pipeline node (`config/models.yaml`), swappable
  without code changes
- **Data model:** every user's inventory, role families, forbidden claims,
  and personal writing schematic live under `users/{user_id}/` — nothing
  hardcoded to a single person.

See [`docs/repo_file_manifest.md`](docs/repo_file_manifest.md) for a full
map of the codebase.

## Running it locally

Requires Python 3.11+, Node, and API keys for Anthropic/OpenAI/Google
(see `.env.example`).

```powershell
# Copy the env template and add real API keys
copy .env.example .env

# Initialize the database
python scripts/init_db.py

# Start both the backend and frontend, and open the browser
.\start.bat
```

`start.bat` / `start.ps1` launch `uvicorn api.main:app` and the Vite dev
server together. An earlier CLI-only workflow and a Streamlit dashboard
predate the current React/FastAPI app; both are retired and not included
in this public copy.

## Diagnostics

```powershell
# Parse and score a JD without writing to the database
python scripts/check_parsed_jd.py

# Inspect any stage of a real application's pipeline output
python scripts/check_draft2.py --app <application_id>
python scripts/check_review.py --app <application_id>
python scripts/check_audit.py --app <application_id>
python scripts/check_cover_letter.py --app <application_id>
python scripts/check_review_package.py --app <application_id>
```
