# Claude PDF Metadata API

Lightweight FastAPI service for PDF OCR + one metadata JSON record per document using **Claude Vision / Claude API**.

No RabbitMQ. No MongoDB. No Docker. No local AI models. Only Python + Claude API + local JSON job files.

## Quick start (local)

```bash
cd /path/to/claude-document-ocr
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# set ANTHROPIC_API_KEY=...
# optional: API_KEY=your-api-secret

# IMPORTANT: one Uvicorn worker only (avoids duplicate job processing)
uvicorn main:app --host 127.0.0.1 --port 5005 --workers 1
```

Open UI: http://127.0.0.1:5005/  
Open Swagger: http://127.0.0.1:5005/docs

Set `API_KEY` in `.env`, then unlock the MetaFile sidebar with the same key.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/metadata` | Upload PDF → OCR + metadata (202) |
| GET | `/api/metadata/{job_id}` | Status / final metadata |
| POST | `/api/ocr` | OCR only |
| GET | `/api/ocr/{job_id}` | OCR text by page |
| POST | `/api/retry/{job_id}` | Resume/retry failed pages |
| GET | `/api/health` | Health |

Auth (optional): send header `X-API-Key: <API_KEY>` when `API_KEY` is set in `.env`.

### Upload example

```bash
curl -X POST "http://127.0.0.1:5005/api/metadata" \
  -H "X-API-Key: YOUR_API_KEY" \
  -F "file=@./sample.pdf" \
  -F "folder_name=Revenue"
```

### Poll status

```bash
curl "http://127.0.0.1:5005/api/metadata/JOB_ID" \
  -H "X-API-Key: YOUR_API_KEY"
```

## How it works

1. Upload PDF → validate → save under `storage/uploads/{job_id}/`
2. Job JSON written to `storage/jobs/{job_id}.json`
3. In-process `asyncio.Queue` worker OCRs pages with Claude Vision
4. Page checkpoints saved (resume-safe)
5. After OCR, Claude builds **one** metadata object (11 fields)
6. Result available via GET status endpoint

## Metadata fields (exact)

```json
{
  "Department Name": null,
  "Sub Department Name": null,
  "Folder Name": null,
  "FILE NAME": null,
  "File No": null,
  "Keyword": null,
  "Year": null,
  "additional key words": null,
  "Category Name": null,
  "Page No": null,
  "RECORD NO": null
}
```

## Tests (mocked Claude — no paid calls)

```bash
source .venv/bin/activate
pytest -q
```

## AWS EC2 Ubuntu deploy (PM2)

Full steps: see **[EC2.md](EC2.md)**.

```bash
git clone https://github.com/GhoshC01/claude_metadata.git
cd claude_metadata
bash deploy/ec2-setup.sh
nano .env   # set ANTHROPIC_API_KEY (+ optional API_KEY)
pm2 restart claude-pdf-metadata
```

Update later: `bash deploy/ec2-update.sh`

PM2 runs **one** Uvicorn worker on `0.0.0.0:5005`. Optional Nginx: `deploy/nginx.example.conf`.

## Postman

Import `postman/Claude_PDF_Metadata.postman_collection.json`.

## Project layout

```
main.py
config.py
routes/
services/
schemas/
prompts/
storage/
tests/
requirements.txt
.env.example
ecosystem.config.js
deploy/nginx.example.conf
```
