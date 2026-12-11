# CURIO

**A multimodal digital memory palace for the things you save.**

CURIO is a planned personal knowledge organization application that preserves screenshots, videos and web links, extracts useful information and makes the original content easy to rediscover. Instead of manually sorting screenshots into folders, users can browse intelligent collections or search by meaning.

## Example

Save several screenshots recommending the same novel. CURIO aims to show one canonical book record linked to every original screenshot. Ask for the exam question with a particular diagram and retrieve the original image, not just a text answer.

## Planned architecture

Python/FastAPI, PostgreSQL and pgvector, LlamaIndex, OCR, optional visual understanding, video frame sampling and a React interface. Structured lookup handles exact filters; semantic retrieval handles fuzzy recollection. Audio transcription is not in the current scope.

## Project status

The FastAPI prototype accepts PNG uploads, lists saved items, and retrieves their metadata and original images. With Neon configured, it stores metadata in PostgreSQL and images in Object Storage. New database-backed uploads use SHA-256 to detect exact duplicates.

Run `uv run fastapi dev api.py` for local storage. To use Neon, configure `DATABASE_URL`, the bucket credentials, and `CURIO_STORAGE_BUCKET` in `.env`, then run:

```powershell
uv run --env-file .env python -m curio.database
uv run --env-file .env fastapi dev api.py
```

## Project layout

- `api.py` is the development entry point. `src/curio/main.py` assembles the FastAPI app.
- `src/curio/books/` contains the book lookup. `src/curio/saved_items/` contains the upload and retrieval routes, response schema, and storage behavior.
- `src/curio/migrations/` contains the numbered PostgreSQL migrations.
- `scripts/` contains the learning experiments and manual checks. `fixtures/` contains their sample JSON data.

Run learning scripts from the project root, for example `uv run python scripts/find_book.py "James Dyson"`.

## Documentation

The local project docs are in `docs/`, including the project specification, architecture, and implementation roadmap.

## Evaluation

Planned measurements include extraction accuracy, entity matching, retrieval quality, grounding, latency and inference cost. Results will be published only after reproducible runs.
