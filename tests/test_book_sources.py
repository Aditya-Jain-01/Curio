import io
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from backend.data_access import database, local_storage
from backend.main import app


def make_png(color: str) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (2, 2), color).save(output, "PNG")
    return output.getvalue()


@skipUnless(database.is_configured(), "Set DATABASE_URL to run PostgreSQL integration tests")
class BookSourcesTest(TestCase):
    def test_two_uploads_link_to_one_book_and_keep_both_originals(self):
        connection = database.connect()
        self.addCleanup(connection.close)
        with connection.transaction(force_rollback=True):
            migrations = Path(database.__file__).with_name("migrations")
            for migration in sorted(migrations.glob("[0-9][0-9][0-9]_*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)

            with (
                TemporaryDirectory(dir=Path.cwd()) as uploads,
                patch.object(local_storage, "UPLOADS_PATH", Path(uploads)),
                patch.object(database, "connect", side_effect=lambda: nullcontext(connection)),
                patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}),
                TestClient(app) as client,
            ):
                self.assert_book_sources(client)

    def assert_book_sources(self, client: TestClient):
        originals = {"cover.png": make_png("blue"), "review.png": make_png("red")}
        item_ids = {}
        for name, data in originals.items():
            response = client.post("/saved-items", files={"image": (name, data, "image/png")})
            self.assertEqual(response.status_code, 201, response.text)
            item_ids[name] = response.json()["saved_item_id"]

        self.assertEqual(client.post("/book-records", json={"title": "  "}).status_code, 422)
        response = client.post("/book-records", json={"title": " Invention ", "author": "James Dyson"})
        self.assertEqual(response.status_code, 201, response.text)
        book = response.json()
        self.assertEqual(book["title"], "Invention")
        self.assertEqual(book["author"], "James Dyson")
        self.assertEqual(book["sources"], [])
        listing = client.get("/book-records")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertIn(
            {"id": book["id"], "title": "Invention", "author": "James Dyson"},
            listing.json(),
        )

        book_url = f"/book-records/{book['id']}"
        for item_id in item_ids.values():
            source_url = f"{book_url}/sources/{item_id}/0"
            self.assertEqual(client.put(source_url).status_code, 204)
            self.assertEqual(client.put(source_url).status_code, 204)

        first_id = item_ids["cover.png"]
        self.assertEqual(client.put(f"{book_url}/sources/{first_id}/1").status_code, 404)
        self.assertEqual(client.put(f"/book-records/{uuid4()}/sources/{first_id}/0").status_code, 404)
        self.assertEqual(client.get(f"/book-records/{uuid4()}").status_code, 404)

        response = client.get(book_url)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["id"], book["id"])
        self.assertEqual(len(result["sources"]), 2)
        self.assertEqual(len({source["media_asset_id"] for source in result["sources"]}), 2)
        for source in result["sources"]:
            name = source["original_filename"]
            self.assertEqual(source["saved_item_id"], item_ids[name])
            original = client.get(source["image_url"])
            self.assertEqual(original.status_code, 200, original.text)
            self.assertEqual(original.content, originals[name])

        response = client.post("/book-records", json={"title": "Another book"})
        self.assertEqual(response.status_code, 201, response.text)
        other = response.json()
        self.assertIsNone(other["author"])
        other_url = f"/book-records/{other['id']}"
        self.assertEqual(client.put(f"{other_url}/sources/{first_id}/0").status_code, 204)
        self.assertEqual(len(client.get(other_url).json()["sources"]), 1)
        self.assertEqual(len(client.get(book_url).json()["sources"]), 2)
