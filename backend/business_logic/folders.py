from uuid import UUID

from backend.business_logic.saved_items import DatabaseRequiredError
from backend.data_access import database, folder_repository


def _require_database() -> None:
    if not database.is_configured():
        raise DatabaseRequiredError("Database required for folders")


def list_folders(item_id: UUID | None):
    _require_database()
    return folder_repository.list_folders(item_id)


def create_folder(name: str):
    _require_database()
    return folder_repository.create_folder(name)


def add_item(folder_id: UUID, item_id: UUID) -> bool:
    _require_database()
    return folder_repository.add_item(folder_id, item_id)


def remove_item(folder_id: UUID, item_id: UUID) -> None:
    _require_database()
    folder_repository.remove_item(folder_id, item_id)
