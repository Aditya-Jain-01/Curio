from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.config import LIBRARY_PATH
from backend.controllers.books import router as books_router
from backend.controllers.saved_items import router as saved_items_router


app = FastAPI()
app.include_router(books_router)
app.include_router(saved_items_router)
app.mount("/library", StaticFiles(directory=LIBRARY_PATH, html=True), name="library")
