from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.data_access import database
from backend.main import app


class FolderTest(TestCase):
    def test_blank_folder_name_is_rejected(self):
        response = TestClient(app).post("/folders", json={"name": "  "})
        self.assertEqual(response.status_code, 422)

    @skipUnless(database.is_configured(), "Requires PostgreSQL")
    def test_folder_membership_filters_saved_items_without_copying_them(self):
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
            name = f"Field research {uuid4().hex}"
            result = client.post("/folders", json={"name": name})
            self.assertEqual(result.status_code, 201, result.text)
            folder = result.json()
            self.assertEqual(client.post("/folders", json={"name": name.upper()}).status_code, 409)

            note = client.post("/saved-items/notes", json={"note": "A note about coastal birds", "tags": ["Field"]})
            self.assertEqual(note.status_code, 201, note.text)
            item_id = note.json()["saved_item_id"]
            path = f"/folders/{folder['id']}/items/{item_id}"
            for _ in range(2):
                self.assertEqual(client.put(path).status_code, 204)
            self.assertEqual(client.put(f"/folders/{folder['id']}/items/{uuid4()}").status_code, 404)

            member = next(entry for entry in client.get("/folders", params={"item_id": item_id}).json() if entry["id"] == folder["id"])
            self.assertTrue(member["contains_item"])
            filters = {"folder": folder["id"], "q": "coastal", "tag": "field"}
            listing = client.get("/saved-items", params=filters).json()
            self.assertEqual([item["saved_item_id"] for item in listing], [item_id])
            self.assertEqual(client.get(f"/saved-items/{item_id}").json()["note"], "A note about coastal birds")

            self.assertEqual(client.delete(path).status_code, 204)
            self.assertEqual(client.get("/saved-items", params=filters).json(), [])
            self.assertEqual(client.get(f"/saved-items/{item_id}").status_code, 200)
