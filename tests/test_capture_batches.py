import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.business_logic import image_safety
from backend.data_access import database, local_storage
from backend.main import app
from test_saved_item_sources import make_png


class CaptureBatchContractTest(unittest.TestCase):
    def test_legacy_upload_routes_check_dimensions_before_storage(self):
        image = make_png("red")
        with patch.object(image_safety, "MAX_IMAGE_PIXELS", 1):
            client = TestClient(app)
            for path in ("/saved-items", f"/capture-batches/{uuid4()}/entries/{uuid4()}/file"):
                with self.subTest(path=path):
                    send = client.post if path == "/saved-items" else client.put
                    response = send(path, files={"image": ("source.png", image, "image/png")})
                    self.assertEqual(response.status_code, 422)
                    self.assertIn("pixel limit", response.json()["detail"])

    def test_manifest_requires_idempotency_key(self):
        response = TestClient(app).post("/capture-batches", json={
            "entries": [{"client_entry_id": "note", "kind": "note", "note": "Standalone note"}],
        })
        self.assertEqual(response.status_code, 422)

    def test_link_manifest_rejects_non_http_urls(self):
        response = TestClient(app).post(
            "/capture-batches",
            headers={"Idempotency-Key": "invalid-link"},
            json={"entries": [{"client_entry_id": "link", "kind": "link", "url": "file:///source"}]},
        )
        self.assertEqual(response.status_code, 422)

    @unittest.skipUnless(database.is_configured(), "Requires PostgreSQL")
    def test_batch_preserves_siblings_and_commits_each_file_once(self):
        key = uuid4().hex
        images = [make_png(f"#{uuid4().hex[:6]}") for _ in range(2)]
        url = "https://Example.invalid/read?part=2&next=%2F#intro"
        manifest = {"entries": [
            {"client_entry_id": str(i), "kind": "file", "filename": f"{i}.png", "expected_bytes": len(image)}
            for i, image in enumerate(images)
        ] + [
            {"client_entry_id": "note", "kind": "note", "note": "\n  Standalone note\n\nSecond line  "},
            {"client_entry_id": "link", "kind": "link", "url": url},
        ]}
        headers = {"Idempotency-Key": key}
        client = TestClient(app)

        def cleanup():
            with database.connect() as connection:
                rows = connection.execute("""
                    DELETE FROM curio.capture_entry
                    WHERE batch_id IN (SELECT id FROM curio.capture_batch WHERE idempotency_key = %s)
                    RETURNING id, saved_item_id
                """, (key,)).fetchall()
                connection.execute("DELETE FROM curio.capture_batch WHERE idempotency_key = %s", (key,))
                for row in rows:
                    if row["id"] == row["saved_item_id"]:
                        connection.execute("DELETE FROM curio.saved_content WHERE id = %s", (row["id"],))

        self.addCleanup(cleanup)
        with (
            TemporaryDirectory() as uploads,
            patch.object(local_storage, "UPLOADS_PATH", Path(uploads)),
            patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}),
        ):
            response = client.post("/capture-batches", json=manifest, headers=headers)
            self.assertEqual(response.status_code, 201, response.text)
            batch = response.json()
            self.assertEqual(client.post("/capture-batches", json=manifest, headers=headers).json(), batch)
            changed = {"entries": [manifest["entries"][-1]]}
            self.assertEqual(client.post("/capture-batches", json=changed, headers=headers).status_code, 409)
            base = f"/capture-batches/{batch['id']}"
            first, second, note, link = batch["entries"]
            detail = client.get(f"/saved-items/{note['saved_item_id']}").json()
            self.assertEqual(detail["note"], manifest["entries"][2]["note"])
            self.assertEqual(detail["title"], "Standalone note")
            link_detail = client.get(f"/saved-items/{link['saved_item_id']}").json()
            self.assertEqual(link_detail["url"], url)
            self.assertEqual(link_detail["images"], [])
            self.assertIsNone(link_detail["category"])

            def upload(entry, png):
                return client.put(f"{base}/entries/{entry['id']}/file", files={"image": ("image.png", png)})

            with patch.object(local_storage, "replace_capture_image", side_effect=OSError("simulated write failure")):
                self.assertEqual(upload(second, images[1]).status_code, 502)
            self.assertIsNone(client.get(base).json()["entries"][1]["saved_item_id"])
            first_result = upload(first, images[0])
            self.assertEqual(first_result.status_code, 200, first_result.text)
            with ThreadPoolExecutor(max_workers=2) as executor:
                requests = [executor.submit(upload, second, images[1]) for _ in range(2)]
                second_results = [request.result() for request in requests]
            for result in second_results:
                self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(second_results[0].json(), second_results[1].json())
            self.assertEqual(upload(second, images[0]).status_code, 409)

            final = TestClient(app).get(base).json()["entries"]
            self.assertEqual(len({item["saved_item_id"] for item in final}), 4)
            self.assertEqual(final[0]["saved_item_id"], first_result.json()["saved_item_id"])
            for entry, original in zip(final, images):
                self.assertEqual(client.get(f"/saved-items/{entry['saved_item_id']}/images/0").content, original)
            with database.connect() as connection:
                for item in final:
                    count = connection.execute("""
                        SELECT count(*) AS total FROM curio.enrichment_job WHERE saved_content_id = %s
                    """, (item["saved_item_id"],)).fetchone()
                    self.assertEqual(count["total"], 1)
                connection.execute("""
                    UPDATE curio.enrichment_job SET status = 'failed', attempts = 2
                    WHERE saved_content_id = %s
                """, (final[0]["saved_item_id"],))
            retry = f"{base}/entries/{first['id']}/retry-text"
            for _ in range(2):
                result = client.post(retry)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["processing_state"], "pending")
                self.assertEqual(result.json()["saved_item_id"], final[0]["saved_item_id"])
