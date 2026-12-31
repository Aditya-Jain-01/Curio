import logging
from uuid import UUID

from backend.business_logic.saved_items import DatabaseRequiredError
from backend.data_access import database, folder_repository, media_storage


logger = logging.getLogger(__name__)
_ALIAS_PREFIX = "@alias::"


class FolderNotFoundError(Exception):
    pass


class SystemRootProtectedError(Exception):
    pass


def _require_database() -> None:
    if not database.is_configured():
        raise DatabaseRequiredError("Database required for folders")


def resolve_folder_ref(ref: str | UUID) -> UUID:
    text = str(ref).strip()
    if text.startswith(_ALIAS_PREFIX):
        alias = text[len(_ALIAS_PREFIX):].strip().casefold()
        if not alias:
            raise FolderNotFoundError("Unknown folder alias")
        _require_database()
        folder_id = folder_repository.resolve_alias(alias)
        if folder_id is None:
            raise FolderNotFoundError(f"Unknown folder alias: {alias}")
        return folder_id
    try:
        return UUID(text)
    except ValueError as error:
        raise FolderNotFoundError("Folder not found") from error


def list_folders(item_id: UUID | None):
    _require_database()
    return folder_repository.list_folders(item_id)


def create_folder(name: str):
    _require_database()
    return folder_repository.create_folder(name)


def add_item(folder_ref: str | UUID, item_id: UUID) -> bool:
    _require_database()
    return folder_repository.add_item(resolve_folder_ref(folder_ref), item_id)


def remove_item(folder_ref: str | UUID, item_id: UUID) -> None:
    _require_database()
    folder_repository.remove_item(resolve_folder_ref(folder_ref), item_id)


def _require_deletable_folder(folder_ref: str | UUID) -> UUID:
    folder_id = resolve_folder_ref(folder_ref)
    folder = folder_repository.get_folder(folder_id)
    if folder is None:
        raise FolderNotFoundError("Folder not found")
    if folder.get("root_type") == "SYSTEM":
        raise SystemRootProtectedError("System folders cannot be deleted")
    return folder_id


def delete_folder(folder_ref: str | UUID) -> None:
    _require_database()
    folder_id = _require_deletable_folder(folder_ref)
    if not folder_repository.delete_folder(folder_id):
        raise FolderNotFoundError("Folder not found")


def soft_delete_resources(folder_ids: list[str], item_ids: list[UUID]) -> dict:
    _require_database()
    targets = [_require_deletable_folder(ref) for ref in folder_ids]
    deleted_folders = sum(1 for folder_id in targets if folder_repository.delete_folder(folder_id))
    trashed_items = folder_repository.soft_delete_items(item_ids) if item_ids else 0
    return {"deleted_folders": deleted_folders, "trashed_items": trashed_items}


def recover_resources(item_ids: list[UUID]) -> dict:
    _require_database()
    recovered_items = folder_repository.recover_items(item_ids) if item_ids else 0
    return {"recovered_items": recovered_items}


def purge_expired_trash(days: int = 30, limit: int = 50) -> int:
    _require_database()
    # DB rows are deleted and committed before removing any storage blobs.
    assets = folder_repository.purge_expired_trash(days=days, limit=limit)
    for asset in assets:
        try:
            media_storage.delete_asset_blobs(asset)
        except Exception as error:
            logger.warning("Trash blob cleanup failed (%s)", type(error).__name__)
    return len(assets)
