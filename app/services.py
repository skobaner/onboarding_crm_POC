from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from openai import OpenAI
import requests
from bs4 import BeautifulSoup

from .db import db_connect, init_db, utc_now_iso
from .pdf_parser import ParsedCompany, parse_corporate_directory_pdf

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.chrome.service import Service as ChromeService
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait
    from webdriver_manager.chrome import ChromeDriverManager

    SELENIUM_AVAILABLE = True
except Exception:
    SELENIUM_AVAILABLE = False

ALLOWED_TRANSITIONS = {
    "cold": {"prospect", "rejected"},
    "prospect": {"outreach_email_sent", "rejected"},
    "outreach_email_sent": {"outreach_response_received", "rejected"},
    "outreach_response_received": {"crm_contacted", "crm_meeting", "rejected"},
    "crm_contacted": {"crm_meeting", "rejected"},
    "crm_meeting": {"crm_demo", "rejected"},
    "crm_demo": {"crm_offer", "rejected"},
    "crm_offer": {"customer", "rejected"},
    "customer": set(),
    "rejected": set(),
}

DEFAULT_DRAFT_MODEL = os.getenv("OUTREACH_DRAFT_MODEL", "gpt-4.1-mini")
DEFAULT_DRAFT_TONE = "concise-professional"
DEFAULT_DRAFT_WORD_LIMIT = 120
DEFAULT_DRAFT_CTA = "Are you open to a 10-minute phone call next week?"

SENDER_NAME = "Ismail Naous"
SENDER_TITLE = "Business Associate"
SENDER_COMPANY = "Heitech Software Solutions"

OFFER_BULLETS = [
    "AI-powered solutions for SMEs to optimize operations, automate workflows, and accelerate growth and efficiency.",
    "Custom AI solutions for automation, efficiency, business insights, integration, and model fine-tuning.",
    "AI-accelerated custom software development with full IP ownership and no per-seat pricing.",
    "Integration and workflow automation to streamline manual processes and reduce operational overhead.",
    "Fractional CAIO/CTO support for AI strategy, governance, risk, and team enablement.",
]

ALLOWED_CLAIMS = [
    "HeitechSoft delivers AI-powered solutions designed for SMEs.",
    "HeitechSoft provides integration and automation services including workflow automation and system integration.",
    "HeitechSoft offers fractional CAIO/CTO services.",
    "HeitechSoft has operated since 2004.",
    "HeitechSoft positions AI-accelerated software development with full IP ownership and no per-seat pricing.",
]


def _stable_float(key: str, min_value: float, max_value: float) -> float:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    n = int(digest, 16) / 0xFFFFFFFF
    return min_value + (max_value - min_value) * n


def _clean_text(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    return value.encode("utf-8", errors="ignore").decode("utf-8").strip()


def _draft_fallback(company_name: str, company_desc: str) -> dict[str, str]:
    subject = f"Idea to streamline operations at {company_name}"
    opener = f"I noticed {company_name} appears focused on {company_desc[:90].rstrip('.')}. " if company_desc else f"I noticed {company_name} is scaling its operations. "
    body = (
        f"{opener}"
        "At Heitech Software Solutions, we help SMEs automate workflows, reduce manual overhead, and build AI-enabled systems they fully own. "
        "We typically start with one high-friction process and map a practical automation path tied to measurable efficiency gains. "
        f"{DEFAULT_DRAFT_CTA}\n\n"
        f"{SENDER_NAME}\n{SENDER_TITLE}\n{SENDER_COMPANY}"
    )
    return {"subject": subject[:68], "body": body}


def _generate_draft_with_llm(company_name: str, company_description: str, tone: str = DEFAULT_DRAFT_TONE) -> dict[str, str]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return _draft_fallback(company_name, company_description)

    prompt = {
        "company_name": company_name,
        "company_description": company_description or "",
        "what_we_do": OFFER_BULLETS,
        "allowed_claims_only": ALLOWED_CLAIMS,
        "tone": tone,
        "word_limit": DEFAULT_DRAFT_WORD_LIMIT,
        "cta": DEFAULT_DRAFT_CTA,
        "sender": {"name": SENDER_NAME, "title": SENDER_TITLE, "company": SENDER_COMPANY},
        "instructions": [
            "Generate one outreach email draft with subject and body.",
            "Use only provided company description and allowed claims.",
            "Do not fabricate facts, logos, or metrics.",
            "Body must be concise and include exactly one CTA.",
            "Return strict JSON: {\"subject\":\"...\",\"body\":\"...\"}.",
        ],
    }

    client = OpenAI(api_key=api_key)
    try:
        response = client.chat.completions.create(
            model=DEFAULT_DRAFT_MODEL,
            messages=[
                {"role": "system", "content": "You are an expert B2B SDR copywriter. Return only valid JSON."},
                {"role": "user", "content": json.dumps(prompt)},
            ],
            temperature=0.4,
            max_tokens=450,
        )
        content = (response.choices[0].message.content or "").strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.startswith("json"):
                content = content[4:].strip()
        parsed = json.loads(content)
        subject = _clean_text(parsed.get("subject", "")) or f"Quick idea for {company_name}"
        body = _clean_text(parsed.get("body", "")) or _draft_fallback(company_name, company_description)["body"]
        return {"subject": subject[:120], "body": body}
    except Exception:
        return _draft_fallback(company_name, company_description)


def _normalize_website_url(website: str) -> str:
    url = (website or "").strip()
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    if not parsed.netloc:
        return ""
    return url


def _candidate_urls(website: str) -> list[str]:
    raw = (website or "").strip()
    if not raw:
        return []
    if raw.startswith("https://"):
        return [raw, "http://" + raw[len("https://") :]]
    if raw.startswith("http://"):
        return [raw, "https://" + raw[len("http://") :]]
    return [f"https://{raw}", f"http://{raw}"]


def _extract_largest_text_block(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav", "form"]):
        tag.decompose()

    candidates: list[str] = []
    for tag in soup.find_all(["main", "article", "section", "div", "p"]):
        text = " ".join(tag.stripped_strings)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 120:
            continue

        links_text = " ".join(a.get_text(" ", strip=True) for a in tag.find_all("a"))
        link_ratio = (len(links_text) / len(text)) if text else 0
        if link_ratio > 0.35:
            continue

        if len(re.findall(r"[A-Za-z]", text)) < 80:
            continue
        candidates.append(text)

    if not candidates:
        body_text = " ".join(soup.get_text(" ", strip=True).split())
        return body_text[:1200].strip()

    # User requested: largest chunk of text in one HTML tag.
    return max(candidates, key=len)[:1200].strip()


def extract_website_enrichment(website: str, timeout_seconds: int = 20, retries: int = 2) -> dict[str, str | None]:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; CRMEnricher/1.0; +https://example.local)",
        "Accept": "text/html,application/xhtml+xml",
    }
    last_error = "unknown_error"
    urls = _candidate_urls(website)
    if not urls:
        return {"status": "skipped", "description": None, "source": "website", "url": None, "error": "missing_website"}

    for url in urls:
        for attempt in range(retries + 1):
            try:
                resp = requests.get(url, headers=headers, timeout=timeout_seconds, allow_redirects=True)
                if resp.status_code >= 400:
                    last_error = f"http_{resp.status_code}"
                    continue
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" not in ctype:
                    last_error = "non_html_content"
                    continue
                desc = _extract_largest_text_block(resp.text)
                if desc and len(desc) >= 80:
                    return {
                        "status": "success",
                        "description": desc,
                        "source": "website",
                        "url": str(resp.url or url),
                        "error": None,
                    }
                last_error = "weak_description"
            except requests.Timeout:
                last_error = "timeout"
            except requests.ConnectionError:
                last_error = "connection_error"
            except requests.RequestException:
                last_error = "request_error"

            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))

    # Browser-render fallback for JS-heavy pages.
    base_url = _normalize_website_url(website)
    selenium_desc = _extract_website_description_selenium(base_url, timeout_seconds)
    if selenium_desc:
        return {
            "status": "success",
            "description": selenium_desc,
            "source": "selenium",
            "url": base_url,
            "error": None,
        }
    return {"status": "failed", "description": None, "source": "website", "url": base_url, "error": last_error}


def extract_website_description(website: str, timeout_seconds: int = 15) -> str | None:
    # Backward-compatible helper used in tests and scripts.
    result = extract_website_enrichment(website, timeout_seconds=timeout_seconds)
    return result.get("description")


def _extract_website_description_selenium(url: str, timeout_seconds: int = 20) -> str | None:
    # Optional browser fallback for JS-heavy pages.
    if not SELENIUM_AVAILABLE:
        return None
    if os.getenv("ENABLE_SELENIUM_FALLBACK", "1") != "1":
        return None

    options = ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1920,1080")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 13_0) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )

    driver = None
    try:
        service = ChromeService(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)
        driver.set_page_load_timeout(timeout_seconds)
        driver.get(url)
        WebDriverWait(driver, timeout_seconds).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        time.sleep(1.5)
        html = driver.page_source or ""
        desc = _extract_largest_text_block(html)
        return desc if desc and len(desc) >= 80 else None
    except Exception:
        return None
    finally:
        if driver:
            driver.quit()


def create_scrape_job(company_ids: list[int], db_path: str | None = None) -> dict[str, Any]:
    now = utc_now_iso()
    with db_connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO scrape_jobs (status, total, processed, success, failed, started_at, finished_at)
            VALUES ('queued', ?, 0, 0, 0, ?, NULL)
            """,
            (len(company_ids), now),
        )
        job_id = cur.lastrowid
    return {"job_id": job_id, "status": "queued", "total": len(company_ids)}


def get_scrape_job(job_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    with db_connect(db_path) as conn:
        row = conn.execute("SELECT * FROM scrape_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def list_scrape_jobs(limit: int = 20, db_path: str | None = None) -> list[dict[str, Any]]:
    with db_connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM scrape_jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def import_pdf_to_companies(pdf_path: str, db_path: str | None = None) -> dict[str, int]:
    init_db(db_path)
    entries = parse_corporate_directory_pdf(pdf_path)
    inserted = 0
    updated = 0

    with db_connect(db_path) as conn:
        for entry in entries:
            entry = ParsedCompany(
                name=_clean_text(entry.name),
                category=_clean_text(entry.category),
                employee_count=entry.employee_count,
                contact_name=_clean_text(entry.contact_name),
                contact_title=_clean_text(entry.contact_title),
                address=_clean_text(entry.address),
                city=_clean_text(entry.city),
                province=_clean_text(entry.province),
                postal_code=_clean_text(entry.postal_code),
                phone=_clean_text(entry.phone),
                fax=_clean_text(entry.fax),
                website=_clean_text(entry.website),
                email=_clean_text(entry.email),
                company_info=_clean_text(entry.company_info),
            )
            stable_key = "|".join(
                [
                    (entry.name or "").lower().strip(),
                    (entry.category or "").lower().strip(),
                    str(entry.employee_count or ""),
                    (entry.city or "").lower().strip(),
                    (entry.address or "").lower().strip(),
                    (entry.phone or "").lower().strip(),
                    (entry.website or "").lower().strip(),
                    (entry.email or "").lower().strip(),
                ]
            )
            stable_key_bytes = stable_key.encode("utf-8", errors="ignore")
            source_company_id = "DIR-" + hashlib.sha1(stable_key_bytes).hexdigest()[:12].upper()
            now = utc_now_iso()
            payload = asdict(entry)
            cur = conn.execute(
                "SELECT id FROM companies WHERE source_company_id = ?",
                (source_company_id,),
            )
            existing = cur.fetchone()

            if existing:
                conn.execute(
                    """
                    UPDATE companies
                    SET name = ?, category = ?, employee_count = ?, contact_name = ?,
                        contact_title = ?, address = ?, city = ?, province = ?,
                        postal_code = ?, phone = ?, fax = ?, website = ?, email = ?,
                        company_info = ?, updated_at = ?
                    WHERE source_company_id = ?
                    """,
                    (
                        entry.name,
                        entry.category,
                        entry.employee_count,
                        entry.contact_name,
                        entry.contact_title,
                        entry.address,
                        entry.city,
                        entry.province,
                        entry.postal_code,
                        entry.phone,
                        entry.fax,
                        entry.website,
                        entry.email,
                        entry.company_info,
                        now,
                        source_company_id,
                    ),
                )
                updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO companies (
                        source_company_id, name, category, employee_count, contact_name,
                        contact_title, address, city, province, postal_code, phone,
                        fax, website, email, company_info, description, score, state,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 'cold', ?, ?)
                    """,
                    (
                        source_company_id,
                        entry.name,
                        entry.category,
                        entry.employee_count,
                        entry.contact_name,
                        entry.contact_title,
                        entry.address,
                        entry.city,
                        entry.province,
                        entry.postal_code,
                        entry.phone,
                        entry.fax,
                        entry.website,
                        entry.email,
                        entry.company_info,
                        now,
                        now,
                    ),
                )
                inserted += 1

                company_id = conn.execute(
                    "SELECT id FROM companies WHERE source_company_id = ?",
                    (source_company_id,),
                ).fetchone()[0]
                conn.execute(
                    """
                    INSERT INTO transactions (company_id, from_state, to_state, event_type, metadata, created_at)
                    VALUES (?, NULL, 'cold', 'etl_import', ?, ?)
                    """,
                    (company_id, json.dumps(payload), now),
                )

    return {"total": len(entries), "inserted": inserted, "updated": updated}


def list_companies(state: str | None = None, limit: int = 100, offset: int = 0, db_path: str | None = None) -> list[dict[str, Any]]:
    q = "SELECT * FROM companies"
    params: list[Any] = []
    if state:
        q += " WHERE state = ?"
        params.append(state)
    q += " ORDER BY id LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with db_connect(db_path) as conn:
        rows = conn.execute(q, tuple(params)).fetchall()
        return [dict(row) for row in rows]


def move_company_state(company_id: int, to_state: str, event_type: str, metadata: dict[str, Any] | None = None, db_path: str | None = None) -> dict[str, Any]:
    metadata = metadata or {}
    now = utc_now_iso()

    with db_connect(db_path) as conn:
        row = conn.execute("SELECT state FROM companies WHERE id = ?", (company_id,)).fetchone()
        if not row:
            raise ValueError(f"company {company_id} not found")

        from_state = row[0]
        allowed = ALLOWED_TRANSITIONS.get(from_state, set())
        if to_state not in allowed:
            raise ValueError(f"invalid transition: {from_state} -> {to_state}")

        conn.execute(
            "UPDATE companies SET state = ?, updated_at = ? WHERE id = ?",
            (to_state, now, company_id),
        )
        conn.execute(
            """
            INSERT INTO transactions (company_id, from_state, to_state, event_type, metadata, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, from_state, to_state, event_type, json.dumps(metadata), now),
        )

    return {"company_id": company_id, "from_state": from_state, "to_state": to_state}


def run_scrape_batch(company_ids: list[int], db_path: str | None = None, job_id: int | None = None) -> dict[str, Any]:
    if not company_ids:
        return {"requested": 0, "updated": 0, "success": 0, "failed": 0, "skipped": 0, "company_ids": []}

    updated_ids: list[int] = []
    success_count = 0
    failed_count = 0
    skipped_count = 0
    min_quality_len = 120

    if job_id is not None:
        with db_connect(db_path) as conn:
            conn.execute(
                "UPDATE scrape_jobs SET status = 'running', total = ?, processed = 0, success = 0, failed = 0, finished_at = NULL WHERE id = ?",
                (len(company_ids), job_id),
            )

    try:
        with db_connect(db_path) as conn:
            rows = conn.execute(
                f"SELECT id, name, category, website, description FROM companies WHERE id IN ({','.join('?' for _ in company_ids)})",
                tuple(company_ids),
            ).fetchall()

            now = utc_now_iso()
            for idx, row in enumerate(rows, start=1):
                website = row["website"] or ""
                existing_desc = row["description"] or ""
                result = extract_website_enrichment(website)

                status = str(result.get("status") or "failed")
                desc = (result.get("description") or "").strip()
                source = result.get("source")
                desc_url = result.get("url")
                error = result.get("error")

                if status == "success" and len(desc) >= min_quality_len:
                    final_desc = desc
                    success_count += 1
                elif status == "success" and len(desc) < min_quality_len:
                    final_desc = existing_desc
                    status = "skipped"
                    error = "weak_description"
                    skipped_count += 1
                else:
                    final_desc = existing_desc
                    if status == "skipped":
                        skipped_count += 1
                    else:
                        failed_count += 1

                conn.execute(
                    """
                    UPDATE companies
                    SET description = ?, description_source = ?, description_url = ?,
                        enrichment_status = ?, enrichment_error = ?, enriched_at = ?,
                        state = CASE WHEN state = 'cold' THEN 'prospect' ELSE state END,
                        last_scraped_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (final_desc, source, desc_url, status, error, now, now, now, row["id"]),
                )
                updated_ids.append(row["id"])

                if job_id is not None:
                    conn.execute(
                        "UPDATE scrape_jobs SET processed = ?, success = ?, failed = ? WHERE id = ?",
                        (idx, success_count, failed_count, job_id),
                    )
    except Exception as exc:
        if job_id is not None:
            with db_connect(db_path) as conn:
                conn.execute(
                    "UPDATE scrape_jobs SET status = 'failed', processed = ?, success = ?, failed = ?, finished_at = ? WHERE id = ?",
                    (len(updated_ids), success_count, failed_count + 1, utc_now_iso(), job_id),
                )
        raise exc

    if job_id is not None:
        with db_connect(db_path) as conn:
            conn.execute(
                "UPDATE scrape_jobs SET status = 'completed', processed = ?, success = ?, failed = ?, finished_at = ? WHERE id = ?",
                (len(updated_ids), success_count, failed_count, utc_now_iso(), job_id),
            )

    return {
        "requested": len(company_ids),
        "updated": len(updated_ids),
        "success": success_count,
        "failed": failed_count,
        "skipped": skipped_count,
        "company_ids": updated_ids,
    }


def create_outreach_drafts(
    company_ids: list[int],
    db_path: str | None = None,
    tone: str = DEFAULT_DRAFT_TONE,
    cta: str = DEFAULT_DRAFT_CTA,
) -> dict[str, Any]:
    if not company_ids:
        return {"requested": 0, "created": 0, "company_ids": []}

    created = 0
    drafted_ids: list[int] = []
    now = utc_now_iso()

    with db_connect(db_path) as conn:
        rows = conn.execute(
            f"SELECT id, name, description FROM companies WHERE id IN ({','.join('?' for _ in company_ids)})",
            tuple(company_ids),
        ).fetchall()

        for row in rows:
            company_id = row["id"]
            name = row["name"] or "Company"
            description = row["description"] or ""
            draft = _generate_draft_with_llm(name, description, tone=tone)

            conn.execute(
                """
                INSERT INTO outreach_drafts (company_id, subject, body, tone, cta, model, input_summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    draft["subject"],
                    draft["body"],
                    tone,
                    cta,
                    DEFAULT_DRAFT_MODEL,
                    description[:700],
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE companies
                SET latest_draft_subject = ?, latest_draft_body = ?, latest_draft_model = ?,
                    latest_draft_tone = ?, latest_draft_cta = ?, drafted_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (draft["subject"], draft["body"], DEFAULT_DRAFT_MODEL, tone, cta, now, now, company_id),
            )
            created += 1
            drafted_ids.append(company_id)

    return {"requested": len(company_ids), "created": created, "company_ids": drafted_ids}


def get_company_latest_draft(company_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    with db_connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, company_id, subject, body, tone, cta, model, created_at
            FROM outreach_drafts
            WHERE company_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (company_id,),
        ).fetchone()
        return dict(row) if row else None


def run_scoring(company_ids: list[int] | None = None, db_path: str | None = None) -> dict[str, Any]:
    q = "SELECT id, name, category, employee_count, description FROM companies"
    params: tuple[Any, ...] = ()
    if company_ids:
        q += f" WHERE id IN ({','.join('?' for _ in company_ids)})"
        params = tuple(company_ids)

    updated = 0
    with db_connect(db_path) as conn:
        rows = conn.execute(q, params).fetchall()
        for row in rows:
            base = 25.0
            if row["employee_count"]:
                base += min(30.0, row["employee_count"] / 4)
            if row["description"]:
                base += 20.0
            if row["category"] and "Technology" in row["category"]:
                base += 5.0
            jitter = _stable_float(f"{row['id']}-{row['name']}", -5.0, 5.0)
            score = round(max(0.0, min(100.0, base + jitter)), 2)
            conn.execute("UPDATE companies SET score = ?, updated_at = ? WHERE id = ?", (score, utc_now_iso(), row["id"]))
            updated += 1

    return {"updated": updated}


def create_outreach_batch(company_ids: list[int], db_path: str | None = None) -> dict[str, Any]:
    if not company_ids:
        return {"requested": 0, "moved": 0, "company_ids": []}

    moved = []
    for cid in company_ids:
        try:
            moved.append(move_company_state(cid, "outreach_email_sent", "outreach_batch_create", db_path=db_path)["company_id"])
        except ValueError:
            continue
    return {"requested": len(company_ids), "moved": len(moved), "company_ids": moved}


def refresh_inbox_responses(db_path: str | None = None, max_updates: int = 20) -> dict[str, Any]:
    # Deterministic pseudo-response generation: ~35% of sent emails become responses.
    moved: list[int] = []
    with db_connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, name FROM companies WHERE state = 'outreach_email_sent' ORDER BY id"
        ).fetchall()

    for row in rows[:max_updates]:
        chance = _stable_float(f"response-{row['id']}-{row['name']}", 0.0, 1.0)
        if chance <= 0.35:
            move_company_state(row["id"], "outreach_response_received", "inbox_refresh", {"source": "simulated"}, db_path=db_path)
            moved.append(row["id"])

    return {"moved": len(moved), "company_ids": moved}


def top_prospects(limit: int = 25, db_path: str | None = None) -> list[dict[str, Any]]:
    with db_connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM companies
            WHERE state = 'prospect'
            ORDER BY score DESC, id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def list_customers(limit: int = 200, offset: int = 0, db_path: str | None = None) -> list[dict[str, Any]]:
    with db_connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                c.*,
                (
                    SELECT MAX(t.created_at)
                    FROM transactions t
                    WHERE t.company_id = c.id AND t.to_state = 'customer'
                ) AS customer_since
            FROM companies c
            WHERE c.state = 'customer'
            ORDER BY customer_since DESC, c.id ASC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [dict(row) for row in rows]


def seed_demo_companies(db_path: str | None = None) -> None:
    init_db(db_path)
    demo = [
        ParsedCompany(
            name="Acme Analytics Inc.",
            category="Business Consultants",
            employee_count=12,
            contact_name="Jane Doe",
            contact_title="CEO",
            address="100 King St",
            city="Kitchener",
            province="ON",
            postal_code="N2G 1A3",
            phone="519-111-1111",
            fax=None,
            website="acme-analytics.com",
            email="hello@acme-analytics.com",
            company_info="Acme Analytics Inc.",
        )
    ]
    path = Path("/tmp/demo_seed.pdf")
    path.write_text("placeholder", encoding="utf-8")
    with db_connect(db_path) as conn:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT OR IGNORE INTO companies (
                source_company_id, name, category, employee_count, contact_name,
                contact_title, address, city, province, postal_code, phone,
                fax, website, email, company_info, description, score, state,
                created_at, updated_at
            ) VALUES ('DIR-00001', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 'cold', ?, ?)
            """,
            (
                demo[0].name,
                demo[0].category,
                demo[0].employee_count,
                demo[0].contact_name,
                demo[0].contact_title,
                demo[0].address,
                demo[0].city,
                demo[0].province,
                demo[0].postal_code,
                demo[0].phone,
                demo[0].fax,
                demo[0].website,
                demo[0].email,
                demo[0].company_info,
                now,
                now,
            ),
        )
