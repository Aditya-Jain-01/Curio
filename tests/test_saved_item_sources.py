import io
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from backend.data_access import database, local_storage
from backend.main import app


def make_png(color: str) -> bytes:
    output = io.BytesIO()
    metadata = PngInfo()
    metadata.add_text("test", uuid4().hex)
    Image.new("RGB", (2, 2), color).save(output, "PNG", pnginfo=metadata)
    return output.getvalue()


@skipUnless(database.is_configured(), "Set DATABASE_URL to run PostgreSQL integration tests")
class SavedItemSourcesTest(TestCase):
    def test_existing_linked_metadata_finds_originals_through_general_search(self):
        connection = database.connect()
        self.addCleanup(connection.close)

        @contextmanager
        def test_connection():
            with connection.transaction():
                yield connection

        with connection.transaction(force_rollback=True):
            migrations = Path(database.__file__).with_name("migrations")
            for migration in sorted(migrations.glob("[0-9][0-9][0-9]_*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)

            with (
                TemporaryDirectory(dir=Path.cwd()) as uploads,
                patch.object(local_storage, "UPLOADS_PATH", Path(uploads)),
                patch.object(database, "connect", side_effect=test_connection),
                patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}),
                TestClient(app) as client,
            ):
                self.assert_searchable_sources(client, connection)

    def assert_searchable_sources(self, client: TestClient, connection):
        originals = {"cover.png": make_png("blue"), "review.png": make_png("red")}
        item_ids = {}
        for name, data in originals.items():
            response = client.post("/saved-items", files={"image": (name, data, "image/png")})
            self.assertEqual(response.status_code, 201, response.text)
            item_ids[name] = response.json()["saved_item_id"]

        duplicate = client.post("/saved-items", files={"image": ("renamed.png", originals["cover.png"], "image/png")})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["detail"]["saved_item_id"], item_ids["cover.png"])
        self.assert_screenshot_metadata(client, item_ids["cover.png"])

        record_id = uuid4()
        connection.execute(
            "INSERT INTO curio.book_record (id, title, author) VALUES (%s, %s, %s)",
            (record_id, "Design reference", "Example Author"),
        )
        for item_id in item_ids.values():
            asset = database.get_asset_for_ocr(UUID(item_id), 0)
            connection.execute(
                "INSERT INTO curio.book_source (book_id, media_asset_id) VALUES (%s, %s)",
                (record_id, asset["id"]),
            )

        response = client.get("/saved-items", params={"q": "EXAMPLE author"})
        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()
        self.assertEqual({item["saved_item_id"] for item in results}, set(item_ids.values()))
        for item in results:
            self.assertEqual(item["linked_match"], "Design reference Example Author")
            self.assertIsNone(item["ocr_match"])
            original = client.get(f"/saved-items/{item['saved_item_id']}/images/0")
            self.assertEqual(original.content, originals[item["original_filename"]])

        filtered = client.get("/saved-items", params={"q": "Design reference", "category": "Design"})
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual([item["saved_item_id"] for item in filtered.json()], [item_ids["cover.png"]])

    def assert_screenshot_metadata(self, client: TestClient, item_id: str):
        item_url = f"/saved-items/{item_id}"
        self.assertIsNone(client.get(item_url).json().get("title"))
        asset = database.get_asset_for_ocr(UUID(item_id), 0)
        regions = [
            ("A History of Design", (0, 0, 100, 20)),
            ("An illustrated account of design.", (0, 35, 100, 50)),
        ]
        self.assertTrue(database.store_ocr_evidence(asset["id"], regions))
        suggestions = client.get(f"{item_url}/suggestions").json()
        self.assertEqual(suggestions["title"], "A History of Design")
        self.assertIn("An illustrated account", suggestions["description"])

        response = client.patch(item_url, json={
            "title": "My design reading", "description": suggestions["description"], "category": "Design",
        })
        self.assertEqual(response.status_code, 200, response.text)
        updated = client.get(item_url).json()
        self.assertEqual(updated["title"], "My design reading")
        self.assertEqual(updated["original_filename"], "cover.png")
        self.assertEqual(updated["description"], suggestions["description"])
        self.assertEqual(client.patch(item_url, json={"category": "Design"}).json()["title"], "My design reading")
        self.assertEqual(client.get(f"{item_url}/suggestions").json(), {"title": None, "description": None})
        results = client.get("/saved-items", params={"q": "design reading", "category": "design"}).json()
        self.assertEqual([row["saved_item_id"] for row in results], [item_id])
        self.assertEqual(client.get("/saved-items", params={"q": "design reading", "category": "travel"}).json(), [])
