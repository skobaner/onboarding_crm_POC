from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import init_db
from .services import (
    create_outreach_drafts,
    create_scrape_job,
    create_outreach_batch,
    get_company_latest_draft,
    get_scrape_job,
    import_pdf_to_companies,
    list_scrape_jobs,
    list_companies,
    list_customers,
    move_company_state,
    refresh_inbox_responses,
    run_scoring,
    run_scrape_batch,
    top_prospects,
)

DB_PATH = os.getenv("CRM_DB_PATH", "./crm.db")
DEFAULT_PDF = "data/Membership - Business Directory 2025-26.pdf"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Onboarding CRM POC", version="0.1.0")
if WEB_DIR.exists():
    app.mount("/ui", StaticFiles(directory=str(WEB_DIR), html=True), name="ui")


class BatchBody(BaseModel):
    company_ids: list[int] = Field(default_factory=list)


class MoveStateBody(BaseModel):
    to_state: str
    event_type: str = "manual_transition"
    metadata: dict[str, Any] = Field(default_factory=dict)


class DraftEmailsBody(BaseModel):
    company_ids: list[int] = Field(default_factory=list)
    tone: str = "concise-professional"
    cta: str = "Are you open to a 10-minute phone call next week?"


@app.on_event("startup")
def on_startup() -> None:
    init_db(DB_PATH)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/etl/import")
def etl_import(pdf_path: str = DEFAULT_PDF) -> dict[str, Any]:
    path = Path(pdf_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"pdf not found: {pdf_path}")
    return import_pdf_to_companies(str(path), db_path=DB_PATH)


@app.get("/companies")
def get_companies(state: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    return list_companies(state=state, limit=limit, offset=offset, db_path=DB_PATH)


@app.get("/customers")
def get_customers(limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
    return list_customers(limit=limit, offset=offset, db_path=DB_PATH)


@app.post("/prospects/scrape-batch")
def scrape_batch(body: BatchBody) -> dict[str, Any]:
    return run_scrape_batch(body.company_ids, db_path=DB_PATH)


@app.post("/scrape-jobs")
def create_new_scrape_job(body: BatchBody, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if not body.company_ids:
        raise HTTPException(status_code=400, detail="company_ids cannot be empty")
    job = create_scrape_job(body.company_ids, db_path=DB_PATH)
    background_tasks.add_task(run_scrape_batch, body.company_ids, DB_PATH, job["job_id"])
    return job


@app.get("/scrape-jobs")
def get_latest_scrape_jobs(limit: int = 20) -> list[dict[str, Any]]:
    return list_scrape_jobs(limit=limit, db_path=DB_PATH)


@app.get("/scrape-jobs/{job_id}")
def get_one_scrape_job(job_id: int) -> dict[str, Any]:
    job = get_scrape_job(job_id, db_path=DB_PATH)
    if not job:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    return job


@app.post("/prospects/score")
def score_batch(body: BatchBody) -> dict[str, Any]:
    ids = body.company_ids or None
    return run_scoring(ids, db_path=DB_PATH)


@app.get("/dashboard/prospects")
def prospects_dashboard(limit: int = 25) -> list[dict[str, Any]]:
    return top_prospects(limit=limit, db_path=DB_PATH)


@app.post("/outreach/batch")
def outreach_batch(body: BatchBody) -> dict[str, Any]:
    return create_outreach_batch(body.company_ids, db_path=DB_PATH)


@app.post("/outreach/refresh-inbox")
def outreach_refresh(max_updates: int = 20) -> dict[str, Any]:
    return refresh_inbox_responses(db_path=DB_PATH, max_updates=max_updates)


@app.post("/outreach/draft-emails")
def outreach_draft_emails(body: DraftEmailsBody) -> dict[str, Any]:
    return create_outreach_drafts(
        company_ids=body.company_ids,
        tone=body.tone,
        cta=body.cta,
        db_path=DB_PATH,
    )


@app.get("/outreach/drafts/{company_id}")
def outreach_latest_draft(company_id: int) -> dict[str, Any]:
    draft = get_company_latest_draft(company_id, db_path=DB_PATH)
    if not draft:
        raise HTTPException(status_code=404, detail=f"no draft found for company {company_id}")
    return draft


@app.post("/companies/{company_id}/move-state")
def company_move_state(company_id: int, body: MoveStateBody) -> dict[str, Any]:
    try:
        return move_company_state(
            company_id=company_id,
            to_state=body.to_state,
            event_type=body.event_type,
            metadata=body.metadata,
            db_path=DB_PATH,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
