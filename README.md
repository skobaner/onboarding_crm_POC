# Onboarding CRM POC (Backend First)

Local Python backend for:
- ETL import from directory PDF into `companies`
- Prospect enrichment batch (website text extraction + selenium fallback)
- Prospect scoring and ranked dashboard
- Outreach batch + inbox refresh simulation
- LLM-based tailored outreach draft generation for selected companies
- CRM funnel transitions + transaction log
- Scrape job progress tracking for frontend polling

## Stack
- FastAPI
- SQLite
- `pypdf` parser (heuristic extraction)

## Data model

### `companies`
- `id`
- `source_company_id`
- `name`
- `category`
- `employee_count`
- `contact_name`
- `contact_title`
- `address`, `city`, `province`, `postal_code`
- `phone`, `fax`, `website`, `email`
- `company_info` (raw text blob from source)
- `description` (filled by scrape job)
- `description_source`, `description_url`
- `enrichment_status`, `enrichment_error`, `enriched_at`
- `score`
- `state`
- timestamps

### `transactions`
- `id`
- `company_id`
- `from_state`, `to_state`
- `event_type`
- `metadata`
- timestamp

### `scrape_jobs`
- `id`
- `status`
- `total`, `processed`, `success`, `failed`
- `started_at`, `finished_at`

### `outreach_drafts`
- `id`
- `company_id`
- `subject`, `body`
- `tone`, `cta`, `model`
- `input_summary`
- `created_at`

## Funnel states
- `cold`
- `prospect`
- `outreach_email_sent`
- `outreach_response_received`
- `crm_contacted`
- `crm_meeting`
- `crm_demo`
- `crm_offer`
- `customer`
- `rejected`

## Run

```bash
cd /Users/serankobaner/onboarding_crm_POC
python3 -m uvicorn app.main:app --reload
```

## Environment Variables

Create `.env` from the example and set your API key once:

```bash
cd /Users/serankobaner/onboarding_crm_POC
cp .env.example .env
```

`OPENAI_API_KEY` will then be loaded automatically via `python-dotenv`.

Frontend:
```bash
open http://127.0.0.1:8000/ui
```

## Test

```bash
cd /Users/serankobaner/onboarding_crm_POC
python3 -m unittest discover -s tests -v
```

## API flow (backend)

1. Import PDF into prospects:
```bash
curl -X POST 'http://127.0.0.1:8000/etl/import'
```

2. List prospects:
```bash
curl 'http://127.0.0.1:8000/companies?state=prospect&limit=20'
```

List cold leads:
```bash
curl 'http://127.0.0.1:8000/companies?state=cold&limit=20'
```

3. Scrape batch (fills `description`):
```bash
curl -X POST 'http://127.0.0.1:8000/prospects/scrape-batch' \
  -H 'Content-Type: application/json' \
  -d '{"company_ids":[1,2,3]}'
```

Create async scrape job (recommended for frontend):
```bash
curl -X POST 'http://127.0.0.1:8000/scrape-jobs' \
  -H 'Content-Type: application/json' \
  -d '{"company_ids":[1,2,3]}'
```

Poll one job:
```bash
curl 'http://127.0.0.1:8000/scrape-jobs/1'
```

List latest jobs:
```bash
curl 'http://127.0.0.1:8000/scrape-jobs?limit=20'
```

Draft tailored outreach emails for selected companies:
```bash
curl -X POST 'http://127.0.0.1:8000/outreach/draft-emails' \
  -H 'Content-Type: application/json' \
  -d '{
    "company_ids":[1,2,3],
    "tone":"concise-professional",
    "cta":"Are you open to a 10-minute phone call next week?"
  }'
```

Get latest draft for one company:
```bash
curl 'http://127.0.0.1:8000/outreach/drafts/1'
```

4. Score prospects:
```bash
curl -X POST 'http://127.0.0.1:8000/prospects/score' \
  -H 'Content-Type: application/json' \
  -d '{"company_ids":[1,2,3]}'
```

5. View ranked dashboard:
```bash
curl 'http://127.0.0.1:8000/dashboard/prospects?limit=25'
```

6. Create outreach batch:
```bash
curl -X POST 'http://127.0.0.1:8000/outreach/batch' \
  -H 'Content-Type: application/json' \
  -d '{"company_ids":[1,2,3]}'
```

7. Refresh inbox (simulated response detection):
```bash
curl -X POST 'http://127.0.0.1:8000/outreach/refresh-inbox?max_updates=20'
```

8. Move through CRM funnel manually:
```bash
curl -X POST 'http://127.0.0.1:8000/companies/1/move-state' \
  -H 'Content-Type: application/json' \
  -d '{"to_state":"crm_contacted","event_type":"manual_transition"}'
```

## Notes
- PDF parsing is heuristic and will need additional cleanup rules as you validate rows.
- Website enrichment uses plain HTTP fetch first, then Selenium fallback if enabled.
- Draft generation uses `OPENAI_API_KEY` + model from `OUTREACH_DRAFT_MODEL` (default `gpt-4.1-mini`); if missing key, fallback template drafts are produced.
