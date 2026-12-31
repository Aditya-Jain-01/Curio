from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.business_logic import folders
from backend.business_logic.folders import FolderNotFoundError
from backend.data_access import ask_repository, browse_repository, database, folder_repository, local_storage, media_storage, object_storage, retrieval_repository
from backend.data_access.retrieval_repository import SearchFilters, SearchQueryBuilder
from backend.main import app


INBOX_ID = UUID("00000000-0000-0000-0000-000000000001")
BIN_ID = UUID("00000000-0000-0000-0000-000000000002")


class RootsAndTrashOfflineTest(TestCase):
    def test_resolve_folder_ref_handles_aliases_and_errors(self):
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(
                folder_repository,
                "resolve_alias",
                side_effect=lambda alias: {"inbox": INBOX_ID, "bin": BIN_ID}.get(alias),
            ) as mock_resolve,
        ):
            self.assertEqual(folders.resolve_folder_ref("@alias::inbox"), INBOX_ID)
            self.assertEqual(folders.resolve_folder_ref("@alias::BIN"), BIN_ID)
            self.assertEqual(mock_resolve.call_count, 2)

            with self.assertRaises(FolderNotFoundError):
                folders.resolve_folder_ref("@alias::unknown")
            with self.assertRaises(FolderNotFoundError):
                folders.resolve_folder_ref("@alias::   ")
            with self.assertRaises(FolderNotFoundError):
                folders.resolve_folder_ref("not-a-uuid")

        custom_id = uuid4()
        self.assertEqual(folders.resolve_folder_ref(str(custom_id)), custom_id)

    def test_system_root_delete_is_forbidden_on_both_endpoints(self):
        client = TestClient(app)
        item_id = uuid4()
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(folder_repository, "resolve_alias", return_value=INBOX_ID),
            patch.object(
                folder_repository,
                "get_folder",
                return_value={"id": INBOX_ID, "name": "Inbox", "root_type": "SYSTEM", "system_alias": "inbox"},
            ),
            patch.object(folder_repository, "delete_folder") as mock_delete_folder,
            patch.object(folder_repository, "soft_delete_items") as mock_soft_delete,
        ):
            res_folder = client.delete("/folders/@alias::inbox")
            self.assertEqual(res_folder.status_code, 403)
            res_batch = client.post(
                "/v2/resources/delete",
                json={"folderIds": ["@alias::inbox"], "itemIds": [str(item_id)]},
            )
            self.assertEqual(res_batch.status_code, 403)
            mock_delete_folder.assert_not_called()
            mock_soft_delete.assert_not_called()

    def test_delete_and_recover_happy_paths_and_503(self):
        client = TestClient(app)
        folder_id = uuid4()
        item_id = uuid4()

        with patch.object(database, "is_configured", return_value=False):
            self.assertEqual(client.post("/v2/resources/delete", json={"itemIds": [str(item_id)]}).status_code, 503)
            self.assertEqual(client.post("/v2/resources/recover", json={"itemIds": [str(item_id)]}).status_code, 503)

        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(
                folder_repository,
                "get_folder",
                return_value={"id": folder_id, "name": "Projects", "root_type": "SPACE", "system_alias": None},
            ),
            patch.object(folder_repository, "delete_folder", return_value=True) as mock_del,
            patch.object(folder_repository, "soft_delete_items", return_value=1) as mock_trash,
            patch.object(folder_repository, "recover_items", return_value=1) as mock_recover,
        ):
            res_del = client.post(
                "/v2/resources/delete",
                json={"folderIds": [str(folder_id)], "itemIds": [str(item_id)]},
            )
            self.assertEqual(res_del.status_code, 200)
            self.assertEqual(res_del.json(), {"deleted_folders": 1, "trashed_items": 1})

            res_del_snake = client.post(
                "/v2/resources/delete",
                json={"folder_ids": [str(folder_id)], "item_ids": [str(item_id)]},
            )
            self.assertEqual(res_del_snake.status_code, 200)

            res_rec = client.post("/v2/resources/recover", json={"itemIds": [str(item_id)]})
            self.assertEqual(res_rec.status_code, 200)
            self.assertEqual(res_rec.json(), {"recovered_items": 1})

            res_rec_snake = client.post("/v2/resources/recover", json={"item_ids": [str(item_id)]})
            self.assertEqual(res_rec_snake.status_code, 200)

            self.assertEqual(mock_del.call_count, 2)
            self.assertEqual(mock_trash.call_count, 2)
            self.assertEqual(mock_recover.call_count, 2)

    def test_search_query_builder_excludes_trashed_items(self):
        where_sql, _ = SearchQueryBuilder(SearchFilters()).build_item_where()
        self.assertTrue(where_sql.startswith("item.trashed_at IS NULL"))

    def test_purge_commits_db_before_deleting_blobs(self):
        events = []
        asset = {
            "storage_key": "original",
            "object_bucket": "curio-bucket",
            "thumbnails": {"sm": "sm", "md": "md"},
        }

        def fake_db_purge(days=30, limit=50):
            events.append("db_commit")
            return [asset]

        def fake_s3_delete(bucket, key):
            events.append(f"delete:{key}")

        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(folder_repository, "purge_expired_trash", side_effect=fake_db_purge),
            patch.object(object_storage, "delete_object", side_effect=fake_s3_delete),
            patch.object(local_storage, "delete_object") as mock_local_delete,
        ):
            purged = folders.purge_expired_trash(days=30, limit=50)

        self.assertEqual(purged, 1)
        self.assertEqual(events, ["db_commit", "delete:original", "delete:sm", "delete:md"])
        mock_local_delete.assert_not_called()

    def test_purge_db_error_deletes_zero_blobs(self):
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(folder_repository, "purge_expired_trash", side_effect=RuntimeError("db down")),
            patch.object(media_storage, "delete_asset_blobs") as mock_delete_blobs,
        ):
            with self.assertRaises(RuntimeError):
                folders.purge_expired_trash()
        mock_delete_blobs.assert_not_called()

    def test_repositories_honor_database_connect_patch(self):
        class _DummyCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, *args, **kwargs):
                return self

            def fetchall(self):
                return []

            def fetchone(self):
                return {}

        class _DummyConn:
            def execute(self, *args, **kwargs):
                return _DummyCursor()

            def cursor(self, *args, **kwargs):
                return _DummyCursor()

        calls = 0

        @contextmanager
        def _fake_connect():
            nonlocal calls
            calls += 1
            yield _DummyConn()

        with patch.object(database, "connect", side_effect=_fake_connect):
            self.assertEqual(retrieval_repository.lexical_candidates(SearchFilters(), "q"), [])
            self.assertEqual(browse_repository.facets(), {})
            with ask_repository.sources("", None):
                pass
        self.assertEqual(calls, 3)


class RootsAndTrashIntegrationTest(TestCase):
    @skipUnless(database.is_configured(), "Requires PostgreSQL")
    def test_roots_soft_delete_recover_and_purge(self):
        connection = database.connect()
        self.addCleanup(connection.close)

        @contextmanager
        def test_connection():
            with connection.transaction():
                yield connection

        with (
            connection.transaction(force_rollback=True),
            patch.object(database, "connect", side_effect=test_connection),
            TestClient(app) as client,
        ):
            for migration in sorted(Path(database.__file__).with_name("migrations").glob("[0-9][0-9][0-9]_*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)

            listed = {f["system_alias"]: f for f in client.get("/folders").json() if f["system_alias"]}
            self.assertEqual(listed["inbox"]["root_type"], "SYSTEM")
            self.assertEqual(listed["bin"]["root_type"], "SYSTEM")
            self.assertEqual(client.delete("/folders/@alias::inbox").status_code, 403)
            self.assertEqual(client.delete("/folders/@alias::bin").status_code, 403)

            note = client.post("/saved-items/notes", json={"note": "Trash lifecycle evidence note"})
            self.assertEqual(note.status_code, 201, note.text)
            item_id = note.json()["saved_item_id"]

            self.assertEqual(client.put(f"/folders/@alias::inbox/items/{item_id}").status_code, 204)
            self.assertEqual(client.post("/v2/resources/delete", json={"itemIds": [item_id]}).status_code, 200)
            self.assertEqual(client.get(f"/saved-items/{item_id}").status_code, 404)
            self.assertNotIn(item_id, [row["saved_item_id"] for row in client.get("/saved-items").json()])
            self.assertEqual(
                client.post("/v2/search", json={"query": "Trash lifecycle evidence"}).json()["hits"],
                [],
            )

            self.assertEqual(client.post("/v2/resources/recover", json={"itemIds": [item_id]}).status_code, 200)
            restored = client.get(f"/saved-items/{item_id}")
            self.assertEqual(restored.status_code, 200)
            self.assertEqual(restored.json()["note"], "Trash lifecycle evidence note")

            self.assertEqual(client.post("/v2/resources/delete", json={"itemIds": [item_id]}).status_code, 200)
            connection.execute(
                "UPDATE curio.saved_content SET trashed_at = now() - interval '31 days' WHERE id = %s",
                (UUID(item_id),),
            )
            events = []
            with (
                patch.object(
                    folder_repository,
                    "purge_expired_trash",
                    wraps=folder_repository.purge_expired_trash,
                ) as mock_repo_purge,
                patch.object(media_storage, "delete_asset_blobs", side_effect=lambda asset: events.append("blob")),
            ):
                folders.purge_expired_trash(days=30, limit=10)
                mock_repo_purge.assert_called_once()
            self.assertIsNone(database.get_item(UUID(item_id), include_trashed=True))
