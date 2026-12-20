import os
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.business_logic import enrichment
from backend.config import LIBRARY_PATH
from backend.controllers.automation import router as automation_router
from backend.controllers.books import router as books_router
from backend.controllers.capture import router as capture_router
from backend.controllers.folders import router as folders_router
from backend.controllers.saved_items import router as saved_items_router


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    if os.environ.get("CURIO_ENRICHMENT_ENABLED") == "1":
        Thread(target=enrichment.run, args=(stop,), name="curio-enrichment", daemon=True).start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(lifespan=lifespan)
app.include_router(automation_router)
app.include_router(books_router)
app.include_router(capture_router)
app.include_router(folders_router)
app.include_router(saved_items_router)
app.mount("/library", StaticFiles(directory=LIBRARY_PATH, html=True), name="library")
