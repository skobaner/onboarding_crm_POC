from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

DB_PATH = os.getenv("CRM_DB_PATH", "./crm.db")


def utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def get_conn(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_connect(db_path: str | None = None):
    conn = get_conn(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    with db_connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS companies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_company_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                category TEXT,
                employee_count INTEGER,
                contact_name TEXT,
                contact_title TEXT,
                address TEXT,
                city TEXT,
                province TEXT,
                postal_code TEXT,
                phone TEXT,
                fax TEXT,
                website TEXT,
                email TEXT,
                company_info TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                description_source TEXT,
                description_url TEXT,
                enrichment_status TEXT NOT NULL DEFAULT 'skipped',
                enrichment_error TEXT,
                enriched_at TEXT,
                latest_draft_subject TEXT,
                latest_draft_body TEXT,
                latest_draft_model TEXT,
                latest_draft_tone TEXT,
                latest_draft_cta TEXT,
                drafted_at TEXT,
                score REAL NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'cold',
                last_scraped_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                event_type TEXT NOT NULL,
                metadata TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(company_id) REFERENCES companies(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS scrape_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL,
                total INTEGER NOT NULL DEFAULT 0,
                processed INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS outreach_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                tone TEXT NOT NULL,
                cta TEXT NOT NULL,
                model TEXT NOT NULL,
                input_summary TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(company_id) REFERENCES companies(id) ON DELETE CASCADE
            );
            """
        )

        # Lightweight migrations for existing DBs.
        existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(companies)").fetchall()}
        if "description_source" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN description_source TEXT")
        if "description_url" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN description_url TEXT")
        if "enrichment_status" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN enrichment_status TEXT NOT NULL DEFAULT 'skipped'")
        if "enrichment_error" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN enrichment_error TEXT")
        if "enriched_at" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN enriched_at TEXT")
        if "latest_draft_subject" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN latest_draft_subject TEXT")
        if "latest_draft_body" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN latest_draft_body TEXT")
        if "latest_draft_model" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN latest_draft_model TEXT")
        if "latest_draft_tone" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN latest_draft_tone TEXT")
        if "latest_draft_cta" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN latest_draft_cta TEXT")
        if "drafted_at" not in existing_cols:
            conn.execute("ALTER TABLE companies ADD COLUMN drafted_at TEXT")

        # Normalize lifecycle: unprocessed leads should start as cold.
        conn.execute(
            """
            UPDATE companies
            SET state = 'cold'
            WHERE state = 'prospect' AND (enriched_at IS NULL OR TRIM(enriched_at) = '')
            """
        )
