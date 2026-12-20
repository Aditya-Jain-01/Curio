from unittest import TestCase
from unittest.mock import patch
import io
import json
import os

from fastapi.testclient import TestClient

from backend.business_logic import enrichment, saved_items
from backend.controllers.schemas import SavedItemResponse
from backend.data_access import database, enrichment_repository
from backend.main import app


class CaptureContractTest(TestCase):
    def test_configured_model_receives_source_and_returns_metadata(self):
        payload = {"message": {"content": json.dumps({"title": "Writing", "description": "Write daily."})}}
        with (
            patch.dict(os.environ, {"CURIO_OLLAMA_MODEL": "fixture", "CURIO_OLLAMA_URL": "http://localhost:11434"}),
            patch.object(enrichment, "urlopen", return_value=io.BytesIO(json.dumps(payload).encode())) as send,
        ):
            self.assertEqual(enrichment.propose("Write every day"), ("Writing", "Write daily.", "ollama:fixture"))
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "http://localhost:11434/api/chat")
        self.assertEqual(json.loads(request.data)["messages"][1]["content"], "Write every day")

    def test_media_type_is_derived_from_saved_source(self):
        examples = [
            ("image", None, "image"),
            ("note", None, "note"),
            ("link", "https://www.youtube.com/watch?v=abc", "youtube_video"),
            ("link", "https://youtu.be/abc?t=12", "youtube_video"),
            ("link", "https://www.youtube.com/shorts/abc", "youtube_short"),
            ("link", "https://www.instagram.com/reel/abc/", "instagram_reel"),
            ("link", "https://medium.com/@author/a-post", "article"),
            ("link", "https://writer.substack.com/p/a-post", "article"),
            ("link", "https://example.org/blog/a-post", "article"),
            ("link", "https://example.org/media/clip.MP4?key=abc", "video"),
            ("link", "https://example.org/media/photo.webp", "image"),
            ("link", "https://example.org/?file=clip.mp4", "link"),
            ("link", "https://youtube.com.example.org/watch?v=abc", "link"),
            ("link", "https://www.youtube.com/@creator", "link"),
        ]
        for kind, url, expected in examples:
            with self.subTest(kind=kind, url=url):
                item = SavedItemResponse(saved_item_id="1", kind=kind, url=url, original_filename=None, note=None)
                self.assertEqual(item.model_dump()["media_type"], expected)

    def test_invalid_sources(self):
        with TestClient(app) as client:
            for value in ("javascript:alert(1)", "https:///path", "https://@host", "https://example.com/a b"):
                self.assertEqual(client.post("/saved-items/links", json={"url": value}).status_code, 422)
            self.assertEqual(client.post("/saved-items/notes", json={"note": "  "}).status_code, 422)

    def test_link_preserves_exact_source_and_normalizes_tags(self):
        url = "https://Example.org/read?part=2#intro"
        with TestClient(app) as client, patch.object(database, "is_configured", return_value=False):
            self.assertEqual(client.post("/saved-items/links", json={"url": url}).status_code, 503)
        with TestClient(app) as client, patch.object(saved_items, "save_text_item") as save:
            save.return_value = {
                "saved_item_id": "test", "kind": "link", "url": url, "note": None,
                "original_filename": None, "images": [], "tags": ["Writing"],
            }
            response = client.post("/saved-items/links", json={"url": url, "tags": [" Writing ", "writing"]})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["url"], url)
            self.assertEqual(response.json()["media_type"], "link")
            self.assertEqual(response.json()["images"], [])
            save.assert_called_once_with("link", None, url, {"tags": ["Writing"]})

    def test_database_round_trip(self):
        from contextlib import contextmanager
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from backend.data_access import local_storage
        from test_saved_item_sources import make_png

        if not database.is_configured():
            self.skipTest("Set DATABASE_URL to run PostgreSQL integration tests")
        connection = database.connect()
        self.addCleanup(connection.close)

        @contextmanager
        def test_connection():
            with connection.transaction():
                yield connection

        with (
            connection.transaction(force_rollback=True),
            TemporaryDirectory(dir=Path.cwd()) as uploads,
            patch.object(local_storage, "UPLOADS_PATH", Path(uploads)),
            patch.object(database, "connect", side_effect=test_connection),
            patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}),
            TestClient(app) as client,
        ):
            migrations = Path(database.__file__).with_name("migrations")
            for migration in sorted(migrations.glob("[0-9][0-9][0-9]_*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
            png = make_png("blue")
            image = client.post("/saved-items", files={"image": ("cover.png", png)}, data={"tags": ["A", "B"]})
            note = client.post("/saved-items/notes", json={"note": "\nRead chapter two\n"})
            url = "https://www.youtube.com/watch?v=sample#t=12"
            link = client.post("/saved-items/links", json={"url": url, "description": "Reading list"})
            for response in (image, note, link):
                self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(image.json()["tags"], ["A", "B"])
            self.assertEqual(image.json()["media_type"], "image")
            listing = {item["saved_item_id"]: item for item in client.get("/saved-items").json()}
            for response, kind in ((note, "note"), (link, "link")):
                item_id = response.json()["saved_item_id"]
                self.assertEqual(listing[item_id]["kind"], kind)
                detail = client.get(f"/saved-items/{item_id}").json()
                self.assertEqual(detail["images"], [])
                self.assertIsNone(detail["original_filename"])
                self.assertEqual(client.get(f"/saved-items/{item_id}/image").status_code, 404)
            note_path = f"/saved-items/{note.json()['saved_item_id']}"
            self.assertEqual(client.get(note_path).json()["enrichment_status"], "pending")
            self.assertEqual(client.get(note_path).json()["note"], "\nRead chapter two\n")
            self.assertEqual(note.json()["title"], "Read chapter two")
            self.assertEqual(client.patch(note_path, json={"tags": ["DRAFT", "draft"]}).json()["tags"], ["DRAFT"])
            self.assertEqual(client.get("/saved-items", params={"q": "draft"}).json()[0]["kind"], "note")
            self.assertEqual(listing[link.json()["saved_item_id"]]["url"], url)
            self.assertEqual(listing[link.json()["saved_item_id"]]["media_type"], "youtube_video")
            self.assertEqual(client.get(f"/saved-items/{image.json()['saved_item_id']}/image").content, png)
            image_path = f"/saved-items/{image.json()['saved_item_id']}"
            # All fixtures share one rollback transaction, so now() is identical.
            for seconds, fixture in ((2, image), (1, note)):
                connection.execute(
                    "UPDATE curio.saved_content SET created_at = now() - %s * interval '1 second' WHERE id = %s",
                    (seconds, fixture.json()["saved_item_id"]),
                )
            with (
                patch.object(enrichment.ocr, "process_image") as process_image,
                patch.object(database, "list_item_ocr_evidence", return_value=[
                    {"id": "fixture-evidence", "raw_text": "On Writing Well"},
                    {"id": "fixture-byline", "raw_text": "By William Zinsser"},
                ]),
                patch.dict(os.environ, {"CURIO_OLLAMA_MODEL": ""}),
            ):
                self.assertTrue(enrichment.process_next())
                process_image.assert_called_once()
            image_detail = client.get(image_path).json()
            self.assertEqual(image_detail["enrichment_status"], "complete")
            self.assertEqual(image_detail["description"], "By William Zinsser")

            def edit_during_generation(text):
                self.assertIn("Read chapter two", text)
                edited = client.patch(note_path, json={"title": "My own heading"})
                self.assertEqual(edited.status_code, 200)
                return "Generated heading", "Read the second chapter.", "test"

            self.assertTrue(enrichment.process_next(edit_during_generation))
            enriched_note = client.get(note_path).json()
            self.assertEqual(enriched_note["title"], "My own heading")
            self.assertEqual(enriched_note["description"], "Read the second chapter.")
            self.assertEqual(enriched_note["enrichment_status"], "complete")
            self.assertTrue(enrichment.process_next())
            link_detail = client.get(f"/saved-items/{link.json()['saved_item_id']}").json()
            self.assertEqual(link_detail["category"], "YouTube")
            self.assertEqual(link_detail["description"], "Reading list")
            self.assertEqual(link_detail["enrichment_status"], "unavailable")
            self.assertFalse(enrichment.process_next())

            restart_note = client.post("/saved-items/notes", json={"note": "Recover this job"}).json()
            restart_path = f"/saved-items/{restart_note['saved_item_id']}"
            abandoned = enrichment_repository.claim()
            connection.execute(
                "UPDATE curio.enrichment_job SET lease_until = now() - interval '1 second' WHERE saved_content_id = %s",
                (abandoned["saved_content_id"],),
            )
            reclaimed = enrichment_repository.claim()
            self.assertEqual(reclaimed["attempts"], 2)
            self.assertFalse(enrichment_repository.finish(abandoned, "complete", description="Stale result"))
            self.assertTrue(enrichment_repository.finish(reclaimed, "complete", description="Recovered result"))
            self.assertEqual(client.get(restart_path).json()["description"], "Recovered result")
