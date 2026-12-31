import os
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.utils import is_body_allowed_for_status_code
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from backend.business_logic import enrichment
from backend.config import LIBRARY_PATH
from backend.controllers.automation import router as automation_router
from backend.controllers.capture import router as capture_router
from backend.controllers.chat import router as chat_router
from backend.controllers.folders import resources_router, router as folders_router
from backend.controllers.memories import router as memories_router
from backend.controllers.saved_items import router as saved_items_router
from backend.controllers.search import router as search_router
from backend.controllers.system import router as system_router
from backend.controllers.uploads import router as uploads_router
from backend.data_access import database
from backend.observability import ApiMiddleware, RequestObservability, problem_response


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    worker = None
    database.init_pool()
    try:
        if os.environ.get("CURIO_ENRICHMENT_ENABLED") == "1":
            thread = Thread(target=enrichment.run, args=(stop,), name="curio-enrichment", daemon=True)
            thread.start()
            worker = thread
        yield
    finally:
        stop.set()
        if worker is not None:
            await run_in_threadpool(worker.join)
        database.close_pool()


access_password = os.environ.get("CURIO_ACCESS_PASSWORD") or None
if os.environ.get("CURIO_PUBLIC_MODE") == "1" and not access_password:
    raise RuntimeError("Set CURIO_ACCESS_PASSWORD before enabling CURIO_PUBLIC_MODE")

app = FastAPI(lifespan=lifespan)
app.add_middleware(
    ApiMiddleware,
    rate=float(os.environ.get("CURIO_RATE_LIMIT_RPS", "20")),
    burst=int(os.environ.get("CURIO_RATE_LIMIT_BURST", "60")),
    access_password=access_password,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip() for origin in os.environ.get("CURIO_CORS_ORIGINS", "").split(",") if origin.strip()
    ],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id", "Retry-After"],
)
app.add_middleware(RequestObservability)


@app.exception_handler(HTTPException)
async def http_problem(request, error):
    if not is_body_allowed_for_status_code(error.status_code):
        return Response(status_code=error.status_code, headers=error.headers)
    return problem_response(error.status_code, error.detail, error.headers)


@app.exception_handler(RequestValidationError)
async def validation_problem(request, error):
    details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
    return problem_response(422, details)


app.include_router(system_router)
app.include_router(automation_router)
app.include_router(uploads_router)
app.include_router(search_router)
app.include_router(chat_router)
app.include_router(capture_router)
app.include_router(folders_router)
app.include_router(resources_router)
app.include_router(memories_router)
app.include_router(saved_items_router)
app.mount("/library", StaticFiles(directory=LIBRARY_PATH, html=True), name="library")
