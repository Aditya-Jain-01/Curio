from fastapi import APIRouter, HTTPException

from backend.data_access import database


router = APIRouter()


@router.get("/healthz")
def health():
    return {"status": "ok"}


@router.get("/readyz")
def readiness():
    if not database.ping():
        raise HTTPException(503, "Database is unavailable")
    return {"status": "ready"}
