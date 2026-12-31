from uuid import UUID, uuid4

from backend.data_access import database


def list_folders(item_id: UUID | None):
    with database.connect() as connection:
        return connection.execute(
            """
            SELECT folder.id, folder.name, folder.root_type, folder.system_alias, folder.parent_id,
                   membership.saved_item_id IS NOT NULL AS contains_item
            FROM curio.folder AS folder
            LEFT JOIN curio.folder_item AS membership
              ON membership.folder_id = folder.id AND membership.saved_item_id = %s
            ORDER BY folder.name_key, folder.id
            """,
            (item_id,),
        ).fetchall()


def create_folder(name: str):
    with database.connect() as connection:
        return connection.execute(
            """
            INSERT INTO curio.folder (id, name, name_key)
            VALUES (%s, %s, %s) ON CONFLICT (name_key) DO NOTHING
            RETURNING id, name, root_type, system_alias, parent_id, false AS contains_item
            """,
            (uuid4(), name, name.casefold()),
        ).fetchone()


def resolve_alias(alias: str) -> UUID | None:
    with database.connect() as connection:
        row = connection.execute(
            "SELECT id FROM curio.folder WHERE system_alias = %s",
            (alias,),
        ).fetchone()
    return row["id"] if row is not None else None


def get_folder(folder_id: UUID):
    with database.connect() as connection:
        return connection.execute(
            "SELECT id, name, root_type, system_alias, parent_id FROM curio.folder WHERE id = %s",
            (folder_id,),
        ).fetchone()


def delete_folder(folder_id: UUID) -> bool:
    with database.connect() as connection:
        row = connection.execute(
            "DELETE FROM curio.folder WHERE id = %s AND root_type <> 'SYSTEM' RETURNING id",
            (folder_id,),
        ).fetchone()
    return row is not None


def add_item(folder_id: UUID, item_id: UUID) -> bool:
    with database.connect() as connection:
        return connection.execute(
            """
            WITH target AS (
                SELECT folder.id AS folder_id, item.id AS saved_item_id
                FROM curio.folder AS folder CROSS JOIN curio.saved_content AS item
                WHERE folder.id = %s AND item.id = %s AND item.trashed_at IS NULL
            ), added AS (
                INSERT INTO curio.folder_item (folder_id, saved_item_id)
                SELECT folder_id, saved_item_id FROM target
                ON CONFLICT DO NOTHING
            )
            SELECT EXISTS(SELECT 1 FROM target) AS found
            """,
            (folder_id, item_id),
        ).fetchone()["found"]


def remove_item(folder_id: UUID, item_id: UUID) -> None:
    with database.connect() as connection:
        connection.execute(
            "DELETE FROM curio.folder_item WHERE folder_id = %s AND saved_item_id = %s",
            (folder_id, item_id),
        )


def soft_delete_items(item_ids: list[UUID]) -> int:
    with database.connect() as connection:
        result = connection.execute(
            """
            UPDATE curio.saved_content
            SET trashed_at = COALESCE(trashed_at, now())
            WHERE id = ANY(%s::uuid[])
            """,
            (item_ids,),
        )
    return result.rowcount


def recover_items(item_ids: list[UUID]) -> int:
    with database.connect() as connection:
        result = connection.execute(
            """
            UPDATE curio.saved_content
            SET trashed_at = NULL
            WHERE id = ANY(%s::uuid[]) AND trashed_at IS NOT NULL
            """,
            (item_ids,),
        )
    return result.rowcount


def purge_expired_trash(days: int = 30, limit: int = 50) -> list[dict]:
    with database.connect() as connection:
        return connection.execute(
            """
            WITH expired AS (
                SELECT id
                FROM curio.saved_content
                WHERE trashed_at IS NOT NULL
                  AND trashed_at < now() - make_interval(days => %s)
                ORDER BY trashed_at ASC, id ASC
                LIMIT %s
                FOR UPDATE SKIP LOCKED
            ),
            assets AS (
                SELECT asset.storage_key, asset.object_bucket, asset.thumbnails
                FROM curio.media_asset AS asset
                JOIN expired ON expired.id = asset.saved_content_id
            ),
            deleted AS (
                DELETE FROM curio.saved_content AS item
                USING expired
                WHERE item.id = expired.id
            )
            SELECT storage_key, object_bucket, thumbnails FROM assets
            """,
            (days, limit),
        ).fetchall()
