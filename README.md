# CURIO

**A multimodal digital memory palace for the things you save.**

Curio is a personal knowledge agent for finding and understanding saved material. It preserves original images, notes, and links. Today, image search uses OCR text. The planned agent uses an LLM to interpret natural-language queries and ground results in saved evidence, with vision for matches based on image content.

## Example

Ask Curio to find the screenshot recommending a novel or the exam question with a diagram you remember. Both are examples of the same image retrieval workflow. A match should let you reopen the original.

## Architecture

Requests flow from the library frontend to a FastAPI controller, then to the business logic and data access layers. PostgreSQL stores records and evidence, and Object Storage or the local filesystem holds the original images. The backend layers share one FastAPI application.

- Route modules parse HTTP requests, call services and translate results into HTTP responses.
- Services own rules and workflows such as duplicate detection, library search and image processing.
- Data access modules own SQL, object-storage calls and filesystem reads and writes.

## Planned capabilities

CURIO’s frontend uses Next.js with React and JavaScript, semantic HTML in JSX, and vanilla CSS. Python with FastAPI is the primary backend stack.

Planned capabilities include pgvector, LlamaIndex, OCR, optional visual understanding, and video frame sampling. Structured lookup handles exact filters, while semantic retrieval handles fuzzy recollection. Audio transcription is outside the current scope.

## Configure an AI provider

Curio’s provider layer accepts any endpoint that implements OpenAI Chat Completions. Install it with `uv sync --extra ai-compatible`, then add these settings to your local `.env`.

```dotenv
CURIO_CHAT_PROVIDER=openai-compatible
CURIO_LLM_BASE_URL=https://your-provider.example/v1
CURIO_LLM_API_KEY=your-provider-key
CURIO_LLM_MODEL=your-provider-model-id
```

For a native provider such as Anthropic, install `uv sync --extra ai-native` and use `CURIO_CHAT_PROVIDER=langchain`, `CURIO_CHAT_MODEL_PROVIDER=anthropic`, `CURIO_CHAT_MODEL`, and `ANTHROPIC_API_KEY`. Other native providers require the corresponding LangChain integration and its own credential settings.

When running a command that uses an adapter, pass its extra and load your local settings with `uv run --extra ai-compatible --env-file .env` or `uv run --extra ai-native --env-file .env`. The current item reader’s Ask feature still uses local keyword matching. The provider settings are for the upcoming agent workflow.

## Project status

The FastAPI prototype accepts PNG uploads, lists saved items, and retrieves their metadata and original images. With Neon configured, it stores metadata in PostgreSQL and images in Object Storage. New database-backed uploads use SHA-256 to detect exact duplicates.

For the Next.js library and its capture dialog, start with the PostgreSQL-backed [Docker Compose setup](#run-locally-with-docker-compose). For separate local services, PostgreSQL is required for capture batches, including notes and links. The local filesystem can still hold originals.

For Neon, configure `DATABASE_URL`, the bucket credentials, and `CURIO_STORAGE_BUCKET` in `.env`. Apply the schema before starting the server on a new database.

```powershell
uv run --env-file .env python -m backend.data_access.database
uv run --env-file .env fastapi dev
```

With FastAPI running, install and start the Next.js library from a second terminal using Node.js 20.9 or newer.

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open [the Next.js library](http://127.0.0.1:3000) to upload and process screenshots, review suggested titles and descriptions, and assign categories. Search accepts words or phrases across saved items, including OCR text. Apply the schema with the database command above before using PostgreSQL-backed features. Set `CURIO_API_ORIGIN` before starting or building Next.js if FastAPI runs somewhere other than `http://127.0.0.1:8000`. In `frontend/`, run `npm test` for the JavaScript tests and `npm run build` for the production frontend build. Run `uv build` from the repository root to package the Python backend.

For standalone PNG storage, run `uv run fastapi dev` from the project root without database or bucket settings and open the [legacy FastAPI library](http://127.0.0.1:8000/library/). This workflow saves and reopens local PNGs. OCR and the Next.js capture dialog require PostgreSQL.

## Run locally with Docker Compose

With Docker running in Linux container mode, start the stack from the project root.

```powershell
docker compose up --build
```

Open [the Compose library](http://127.0.0.1:3000). Compose starts its own PostgreSQL database, applies the migrations on FastAPI startup, and publishes only the frontend on localhost. Named volumes keep the database, uploaded originals, and PaddleOCR model cache across restarts. The first build and the first OCR run download dependencies and models. This local stack uses its own storage and database credentials.

If port 3000 is in use, set `$env:CURIO_WEB_PORT = '3107'` before starting and open port 3107 instead. Stop the stack with `docker compose stop` to keep its data.

For a deployment behind HTTPS, set `CURIO_PUBLIC_MODE=1` and a strong `CURIO_ACCESS_PASSWORD` in the backend environment. Public mode requires the password at startup. API requests use HTTP Basic authentication with username `curio`. Configure the HTTPS gateway to protect the frontend and forward the `Authorization` header on `/api` requests. Keep PostgreSQL and the backend's plain HTTP port private. The health and readiness probes are exempt from authentication.

For a smoke test, upload a PNG with a visible byline, click **Process image**, and open the original. Run `docker compose restart` and open it again. On a Linux Docker engine using cgroup v2, `docker compose exec -T backend cat /sys/fs/cgroup/memory.peak` reports the backend container’s peak memory in bytes since it started.

### Automatic descriptions

Compose starts the enrichment worker with the API. New notes and PNGs can receive descriptions from their saved text or OCR while the original is already available in the library. With no local model configured, CURIO uses a short excerpt from that evidence. A heading or description you enter takes precedence over background results.

To use a local Ollama model, set `CURIO_OLLAMA_MODEL` to a model already installed on your Ollama server, then run `docker compose up --build`. Compose uses `http://host.docker.internal:11434` by default. Set `CURIO_OLLAMA_URL` if your local server is reachable from the backend container at another address. [Ollama Chat API](https://docs.ollama.com/api/chat)

New links retain their original URL and recognized source type. Fetching article text and video captions is a follow-up to the note and image workflow.

### Try Groq with synthetic examples

Preview the three fictional inputs with `node backend/scripts/evaluate_groq_enrichment.mjs`. The preview runs offline. For a live experiment, set `GROQ_API_KEY` and `GROQ_MODEL` in your ignored `.env` file and choose a chat model that supports JSON output. Then run:

```powershell
node --env-file=.env backend/scripts/evaluate_groq_enrichment.mjs --live
```

The script sends only its built-in fictional examples. Adding a Groq key does not connect Groq to the app or its background worker. [Groq API documentation](https://console.groq.com/docs/openai)

## Project layout

- `backend/main.py` assembles the FastAPI app.
- `frontend/` contains the Next.js library, npm dependencies, and JavaScript tests. `frontend/legacy/` contains the static M1 library that FastAPI serves at `/library/`.
- `backend/controllers/` contains HTTP routes and response schemas.
- `backend/business_logic/` contains book lookup, saved-item workflows, OCR and author extraction.
- `backend/data_access/` contains PostgreSQL, object storage, local file access and the SQL migrations.
- `backend/scripts/` contains learning experiments and manual backend tools. The book extraction example lives in `backend/scripts/examples/book_extraction/`.
- Existing book titles and authors linked to saved images remain searchable through general Search. The result opens the saved item.

Run these commands from the project root:

```powershell
uv run --env-file .env python -m backend.scripts.check_db
uv run --env-file .env python -m backend.scripts.search_saved_items "workshop diagram"
```

## Documentation

The local project docs are in `docs/`, including the project specification, architecture, and implementation roadmap.

## Evaluation

Planned measurements include extraction accuracy, entity matching, retrieval quality, grounding, latency and inference cost. Results will be published only after reproducible runs.
