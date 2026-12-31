from fastapi import APIRouter, HTTPException

from backend.business_logic import retrieval
from backend.controllers.schemas import (
    ResourceFilterRequest,
    ResourceFilterResponse,
    SearchRequest,
    SearchResponse,
)
from backend.data_access import database


router = APIRouter(prefix="/v2")


@router.post("/search", response_model=SearchResponse)
def hybrid_search(payload: SearchRequest):
    if not database.is_configured():
        raise HTTPException(status_code=503, detail="Database required for search")
    try:
        return retrieval.search(payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/resources/filter", response_model=ResourceFilterResponse)
def filter_resources(payload: ResourceFilterRequest):
    if not database.is_configured():
        raise HTTPException(status_code=503, detail="Database required for filtering resources")
    try:
        return retrieval.filter_resources(payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
