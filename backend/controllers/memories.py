from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.business_logic import memories
from backend.business_logic.memories import MemoryImmutableError, MemoryNotFoundError
from backend.business_logic.saved_items import DatabaseRequiredError


router = APIRouter(prefix="/v2/memories")

MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
ConceptName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class MemoryCreateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    content: MemoryText
    concept_id: UUID | None = Field(default=None, alias="conceptId")
    concept_name: ConceptName | None = Field(default=None, alias="conceptName")
    source_item_id: UUID | None = Field(default=None, alias="sourceItemId")
    source_segment_id: UUID | None = Field(default=None, alias="sourceSegmentId")
    infer: bool = True
    immutable: bool = False
    occurred_at: datetime | None = Field(default=None, alias="occurredAt")
    consolidate_ids: list[UUID] = Field(default_factory=list, alias="consolidateIds")


class MemoryUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    content: MemoryText | None = None
    concept_id: UUID | None = Field(default=None, alias="conceptId")
    occurred_at: datetime | None = Field(default=None, alias="occurredAt")


def _run(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except DatabaseRequiredError as error:
        raise HTTPException(503, str(error)) from error
    except MemoryNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except MemoryImmutableError as error:
        raise HTTPException(403, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("", status_code=201)
def create_memory(payload: MemoryCreateRequest):
    return _run(memories.create_memory, payload.model_dump(by_alias=True))


@router.get("/search")
def search_memories(
    q: str | None = None,
    query: str | None = None,
    expandQueries: bool = False,
    rerankCandidates: Annotated[int, Query(ge=1, le=100)] = memories.DEFAULT_RERANK_CANDIDATES,
    rerankThreshold: Annotated[float, Query(ge=0.0, le=1.0)] = memories.DEFAULT_RERANK_THRESHOLD,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    conceptId: UUID | None = None,
):
    text = (q if q is not None else query) or ""
    return _run(
        memories.search_memories,
        text,
        expand_queries=expandQueries,
        rerank_candidates=rerankCandidates,
        rerank_threshold=rerankThreshold,
        limit=limit,
        concept_id=conceptId,
    )


@router.get("/ask")
def ask_memories(
    q: str | None = None,
    query: str | None = None,
    expandQueries: bool = True,
    rerankCandidates: Annotated[int, Query(ge=1, le=100)] = memories.DEFAULT_RERANK_CANDIDATES,
    rerankThreshold: Annotated[float, Query(ge=0.0, le=1.0)] = memories.DEFAULT_RERANK_THRESHOLD,
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
):
    text = (q if q is not None else query) or ""
    return _run(
        memories.ask_memories,
        text,
        expand_queries=expandQueries,
        rerank_candidates=rerankCandidates,
        rerank_threshold=rerankThreshold,
        limit=limit,
    )


@router.get("/{memory_id}")
def get_memory(memory_id: UUID):
    return _run(memories.get_memory, memory_id)


@router.patch("/{memory_id}")
def update_memory(memory_id: UUID, payload: MemoryUpdateRequest):
    changes = payload.model_dump(by_alias=True, exclude_unset=True)
    return _run(memories.update_memory, memory_id, changes)


@router.delete("/{memory_id}", status_code=204)
def delete_memory(memory_id: UUID):
    _run(memories.delete_memory, memory_id)
