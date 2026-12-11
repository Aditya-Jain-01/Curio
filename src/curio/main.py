from fastapi import FastAPI

from curio.books.router import router as books_router
from curio.saved_items.router import router as saved_items_router


app = FastAPI()
app.include_router(books_router)
app.include_router(saved_items_router)
