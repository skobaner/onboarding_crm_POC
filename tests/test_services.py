import os
import tempfile
import unittest
from unittest.mock import patch

from app.db import db_connect, init_db
from app.pdf_parser import ParsedCompany
from app.services import (
    _extract_largest_text_block,
    create_outreach_drafts,
    create_scrape_job,
    create_outreach_batch,
    get_scrape_job,
    import_pdf_to_companies,
    list_scrape_jobs,
    list_companies,
    move_company_state,
    refresh_inbox_responses,
    run_scoring,
    run_scrape_batch,
)


def sample_entries() -> list[ParsedCompany]:
    return [
        ParsedCompany(
            name="Acme Analytics Inc.",
            category="Business Consultants",
            employee_count=10,
            contact_name="Jane Doe",
            contact_title="CEO",
            address="100 King St",
            city="Kitchener",
            province="ON",
            postal_code="N2G 1A3",
            phone="519-111-1111",
            fax=None,
            website="acme.com",
            email="hello@acme.com",
            company_info="acme-info",
        ),
        ParsedCompany(
            name="Beacon Logistics",
            category="Logistics",
            employee_count=6,
            contact_name="Bob Doe",
            contact_title="Owner",
            address="200 King St",
            city="Waterloo",
            province="ON",
            postal_code="N2J 1P2",
            phone="519-222-2222",
            fax=None,
            website="beacon.com",
            email="team@beacon.com",
            company_info="beacon-info",
        ),
    ]


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        init_db(self.db_path)

    def tearDown(self) -> None:
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    @patch("app.services.parse_corporate_directory_pdf", side_effect=lambda _: sample_entries())
    def test_etl_import_insert_and_update(self, _mock_parser) -> None:
        first = import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        second = import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        self.assertEqual(first["inserted"], 2)
        self.assertEqual(second["updated"], 2)

    @patch("app.services.parse_corporate_directory_pdf", side_effect=lambda _: sample_entries())
    @patch(
        "app.services.extract_website_enrichment",
        return_value={"status": "success", "description": "X" * 200, "source": "website", "url": "https://acme.com", "error": None},
    )
    def test_scrape_score_and_outreach_flow(self, _mock_extract, _mock_parser) -> None:
        import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        companies = list_companies(db_path=self.db_path)
        ids = [c["id"] for c in companies]

        scrape = run_scrape_batch(ids, db_path=self.db_path)
        self.assertEqual(scrape["updated"], 2)

        score = run_scoring(ids, db_path=self.db_path)
        self.assertEqual(score["updated"], 2)

        outreach = create_outreach_batch(ids, db_path=self.db_path)
        self.assertEqual(outreach["moved"], 2)

        inbox = refresh_inbox_responses(db_path=self.db_path, max_updates=10)
        self.assertGreaterEqual(inbox["moved"], 0)

    @patch("app.services.parse_corporate_directory_pdf", side_effect=lambda _: sample_entries())
    @patch(
        "app.services.extract_website_enrichment",
        return_value={"status": "success", "description": "X" * 200, "source": "website", "url": "https://acme.com", "error": None},
    )
    def test_state_machine_rejects_invalid_transition(self, _mock_extract, _mock_parser) -> None:
        import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        company_id = list_companies(db_path=self.db_path)[0]["id"]

        with self.assertRaises(ValueError):
            move_company_state(company_id, "crm_offer", "bad_jump", db_path=self.db_path)

        run_scrape_batch([company_id], db_path=self.db_path)
        ok = move_company_state(company_id, "outreach_email_sent", "outreach", db_path=self.db_path)
        self.assertEqual(ok["to_state"], "outreach_email_sent")

        with db_connect(self.db_path) as conn:
            events = conn.execute(
                "SELECT COUNT(*) FROM transactions WHERE company_id = ?",
                (company_id,),
            ).fetchone()[0]
        self.assertGreaterEqual(events, 2)

    def test_extract_largest_text_block_prefers_biggest_single_tag(self) -> None:
        html = """
        <html><body>
          <div>Short text.</div>
          <section>
            This is a long company description block that explains what the company does,
            who it serves, and how it operates across multiple markets with a clear value proposition.
            It includes substantial narrative content in a single HTML element.
          </section>
          <p>Another smaller paragraph here.</p>
        </body></html>
        """
        text = _extract_largest_text_block(html)
        self.assertIn("long company description block", text)

    @patch("app.services.parse_corporate_directory_pdf", side_effect=lambda _: sample_entries())
    @patch(
        "app.services.extract_website_enrichment",
        return_value={
            "status": "success",
            "description": "Extracted company website description. " * 5,
            "source": "website",
            "url": "https://example.com",
            "error": None,
        },
    )
    def test_scrape_batch_uses_website_description(self, _mock_extract, _mock_parser) -> None:
        import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        ids = [c["id"] for c in list_companies(db_path=self.db_path)]
        res = run_scrape_batch(ids, db_path=self.db_path)
        self.assertEqual(res["updated"], 2)

        rows = list_companies(db_path=self.db_path)
        for row in rows:
            self.assertIn("Extracted company website description", row["description"])
            self.assertEqual(row["enrichment_status"], "success")
            self.assertEqual(row["description_source"], "website")
            self.assertEqual(row["description_url"], "https://example.com")

    def test_scrape_jobs_lifecycle(self) -> None:
        job = create_scrape_job([1, 2, 3], db_path=self.db_path)
        self.assertEqual(job["status"], "queued")
        loaded = get_scrape_job(job["job_id"], db_path=self.db_path)
        self.assertIsNotNone(loaded)
        latest = list_scrape_jobs(limit=5, db_path=self.db_path)
        self.assertGreaterEqual(len(latest), 1)

    @patch("app.services.parse_corporate_directory_pdf", side_effect=lambda _: sample_entries())
    @patch("app.services._generate_draft_with_llm", return_value={"subject": "Test Subject", "body": "Test Body"})
    def test_create_outreach_drafts(self, _mock_draft, _mock_parser) -> None:
        import_pdf_to_companies("dummy.pdf", db_path=self.db_path)
        ids = [c["id"] for c in list_companies(db_path=self.db_path)]
        res = create_outreach_drafts(ids, db_path=self.db_path)
        self.assertEqual(res["created"], 2)
        rows = list_companies(db_path=self.db_path)
        for row in rows:
            self.assertEqual(row["latest_draft_subject"], "Test Subject")
            self.assertEqual(row["latest_draft_body"], "Test Body")


if __name__ == "__main__":
    unittest.main()
