from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.business_logic import folders
from backend.business_logic.folders import FolderNotFoundError, SystemRootProtectedError
from backend.business_logic.saved_items import DatabaseRequiredError


router = APIRouter(prefix="/folders")
resources_router = APIRouter(prefix="/v2/resources")


class FolderCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class FolderResponse(BaseModel):
    id: UUID
    name: str
    contains_item: bool
    root_type: str = "SPACE"
    system_alias: str | None = None
    parent_id: UUID | None = None


class ResourcesDeleteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    folder_ids: list[str] = Field(default_factory=list, alias="folderIds")
    item_ids: list[UUID] = Field(default_factory=list, alias="itemIds")


class ResourcesRecoverRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_ids: list[UUID] = Field(default_factory=list, alias="itemIds")


def folder_operation(operation, *args):
    try:
        return operation(*args)
    except DatabaseRequiredError as error:
        raise HTTPException(503, str(error)) from error
    except FolderNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except SystemRootProtectedError as error:
        raise HTTPException(403, str(error)) from error


@router.get("", response_model=list[FolderResponse])
def list_folders(item_id: UUID | None = None):
    return folder_operation(folders.list_folders, item_id)


@router.post("", status_code=201, response_model=FolderResponse)
def create_folder(payload: FolderCreate):
    result = folder_operation(folders.create_folder, " ".join(payload.name.split()))
    if result is None:
        raise HTTPException(409, "A folder with that name already exists")
    return result


@router.delete("/{folder_id}", status_code=204)
def delete_folder(folder_id: str):
    folder_operation(folders.delete_folder, folder_id)


@router.put("/{folder_id}/items/{item_id}", status_code=204)
def add_item(folder_id: str, item_id: UUID):
    if not folder_operation(folders.add_item, folder_id, item_id):
        raise HTTPException(404, "Folder or saved item not found")


@router.delete("/{folder_id}/items/{item_id}", status_code=204)
def remove_item(folder_id: str, item_id: UUID):
    folder_operation(folders.remove_item, folder_id, item_id)


@resources_router.post("/delete")
def delete_resources(payload: ResourcesDeleteRequest):
    return folder_operation(folders.soft_delete_resources, payload.folder_ids, payload.item_ids)


@resources_router.post("/recover")
def recover_resources(payload: ResourcesRecoverRequest):
    return folder_operation(folders.recover_resources, payload.item_ids)
