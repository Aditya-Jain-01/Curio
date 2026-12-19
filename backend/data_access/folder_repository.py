from uuid import UUID, uuid4

from backend.data_access import database


def list_folders(item_id: UUID | None):
    with database.connect() as connection:
        return connection.execute(
            """
            SELECT folder.id, folder.name, membership.saved_item_id IS NOT NULL AS contains_item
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
            RETURNING id, name, false AS contains_item
            """,
            (uuid4(), name, name.casefold()),
        ).fetchone()


def add_item(folder_id: UUID, item_id: UUID) -> bool:
    with database.connect() as connection:
        return connection.execute(
            """
            WITH target AS (
                SELECT folder.id AS folder_id, item.id AS saved_item_id
                FROM curio.folder AS folder CROSS JOIN curio.saved_content AS item
                WHERE folder.id = %s AND item.id = %s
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
