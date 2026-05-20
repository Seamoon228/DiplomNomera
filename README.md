# Fuel Type Resolver (MVP)

MVP service for:

1. receiving recognized car plate number from camera/OCR,
2. looking up fuel type with DB cache-first strategy,
3. parsing external source only when record is missing or stale,
4. storing history of recognition events.

## Flow

- `POST /recognize-event`
  - normalize plate
  - check cache (`vehicles`)
  - if stale/missing -> parse source website
  - save/update in DB
  - save event in `recognition_events`
  - return `fuel_type`

## Quick start

1. Create and activate virtual env.
2. Install deps:

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m playwright install chrome
```

OCR (optional heavy deps) is included in `requirements.txt` via PaddleOCR/PaddlePaddle.
First OCR call may take time (model init); next calls are much faster.

3. Create `.env` from `.env.example`.
4. On first run the app creates `data/app.db` and folders automatically (DB is **not** stored in git).
5. Run API:

```bash
uvicorn app.main:app --reload --port 8000
```

Open docs: <http://127.0.0.1:8000/docs>

**Полная документация API (рус.):** [docs/API.md](docs/API.md)

## Main endpoints

- `GET /health`
- `POST /recognize-event`
- `GET /vehicle/{plate}`
- `POST /recheck/run_due?limit=100`

## Recheck policy

- success (`ok`) -> next recheck in 30 days
- unknown/not_found -> next recheck in 7 days
- parse error -> retry in 1 day

Configure via env:

- `TTL_OK_DAYS`
- `TTL_UNKNOWN_DAYS`
- `TTL_ERROR_DAYS`

Scheduled refresh runs by cron from `RECHECK_CRON` (UTC), default: daily at 03:00.

## Debug console app (watch folder)

Create images in `WATCH_DIR` (default: `./data/inbox`).
For quick testing you can name files like `У277НА797.jpg` or `P066OT790.png` (MVP OCR reads plate from filename).

Run watcher:

```bash
python -m app.cli watch
```

Process one image:

```bash
python -m app.cli ingest "path/to/У277НА797.jpg"
```

Clear DB (debug):

```bash
python -m app.cli clear-db
```

## Fresh machine / Git clone

- Commit: code + `.env.example` + empty `data/inbox` structure (see `data/README.md`).
- Do **not** commit: `data/app.db`, photos, `data/pw-profile`, `.env`.
- After clone: `pip install -r requirements.txt`, copy `.env`, run `python run_gui.py` — database appears empty and ready.

## Important note

Parser first tries lightweight HTTP extraction. If site responds with anti-bot/slow dynamic content,
it falls back to Playwright (real browser rendering, Chrome channel).

`unknown`/`not_found` cached records are rechecked on next request, so stale unknown values do not block fresh parsing.

## Parser tuning

For slow pages you can increase retries and delay in `.env`:

- `PARSER_ATTEMPTS=5`
- `PARSER_DELAY_SECONDS=4`
- `PARSER_TIMEOUT_SECONDS=45`
