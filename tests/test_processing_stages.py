import io
import os
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from random import Random
from threading import Event
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from PIL import Image

from backend.business_logic import enrichment, image_safety, uploads
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.business_logic.stages import safety_scan, thumbnail, vision_caption, visual_meta
from backend.data_access import (
    database, enrichment_repository, local_storage, media_storage, object_storage, upload_repository,
)
from backend.main import app


def png(size=(40, 24), color="red"):
    output = io.BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(output, "PNG")
    return output.getvalue()


class StageUnitTest(TestCase):
    def test_safety_decodes_supported_images_and_rejects_a_truncated_jpeg(self):
        for name in ("PNG", "JPEG", "GIF", "WEBP"):
            with self.subTest(name=name), io.BytesIO() as output:
                Image.effect_noise((80, 80), 30).convert("RGB").save(output, name)
                data = output.getvalue()
                self.assertTrue(safety_scan.is_safe_image(data, f"image/{name.lower()}"))
                if name == "JPEG":
                    self.assertFalse(safety_scan.is_safe_image(data[:-150], "image/jpeg"))

    def test_safety_limits_total_frame_pixels(self):
        output = io.BytesIO()
        frames = [Image.new("RGB", (20, 20), color) for color in ("red", "green", "blue")]
        frames[0].save(output, "GIF", save_all=True, append_images=frames[1:])
        self.assertTrue(safety_scan.is_safe_image(output.getvalue(), "image/gif"))
        with patch.object(image_safety, "MAX_FRAME_PIXELS", 800):
            self.assertFalse(safety_scan.is_safe_image(output.getvalue(), "image/gif"))

    def test_safety_scan_checks_signature_mime_and_pixel_limit(self):
        data = png()
        self.assertTrue(safety_scan.is_safe_image(data, "image/png"))
        self.assertFalse(safety_scan.is_safe_image(data, "image/jpeg"))
        self.assertFalse(safety_scan.is_safe_image(b"not a raster image", "image/png"))
        with warnings.catch_warnings(), patch.object(Image, "MAX_IMAGE_PIXELS", 500):
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            self.assertFalse(safety_scan.is_safe_image(data, "image/png"))

    def test_thumbnail_webp_widths_and_extreme_aspect_ratio(self):
        size, tiers = thumbnail.render(png((200, 100)))
        self.assertEqual(size, (200, 100))
        for tier, expected in {"sm": (360, 180), "md": (900, 450)}.items():
            with Image.open(io.BytesIO(tiers[tier])) as image:
                self.assertEqual((image.size, image.format), (expected, "WEBP"))
        _, tiers = thumbnail.render(png((1, 5000)))
        with Image.open(io.BytesIO(tiers["md"])) as image:
            self.assertLessEqual(image.height, 4096)

    def test_visual_metadata_limits_palette_and_stores_64_bit_dhash(self):
        colors, phash = visual_meta.inspect(png())
        self.assertEqual(colors, [{"rgb": [255, 0, 0], "score": 1.0}])
        self.assertEqual(phash, "0" * 16)
        output = io.BytesIO()
        with Image.new("RGB", (64, 64)) as image:
            image.putdata([(i % 256, i // 16, i // 32) for i in range(64 * 64)])
            image.save(output, "PNG")
        colors, phash = visual_meta.inspect(output.getvalue())
        self.assertLessEqual(len(colors), 5)
        self.assertAlmostEqual(sum(entry["score"] for entry in colors), 1)
        self.assertEqual(len(bytes.fromhex(phash)), 8)

    def test_vision_prefers_medium_webp_and_falls_back_to_original(self):
        aid = uuid4()
        asset = {"id": aid, "mime_type": "image/png", "thumbnails": {"md": "derived/asset/md.webp"}}
        job = {"saved_content_id": uuid4()}
        for medium, source, mime in ((b"webp", "md", "image/webp"), (None, "original", "image/png")):
            with (
                self.subTest(source=source),
                patch.dict(os.environ, {"CURIO_VISION_PROVIDER": "fake"}),
                patch.object(vision_caption, "get_vision_provider", return_value=FakeAdapter()),
                patch.object(enrichment_repository, "stage_assets", return_value=[asset]),
                patch.object(media_storage, "read", side_effect=lambda asset, key=None: medium if key else b"png"),
                patch.object(enrichment_repository, "store_vision_caption") as store,
            ):
                result = vision_caption.run(job)
                result.persist("connection")
                self.assertEqual(result.provenance["sources"][0]["tier"], source)
                self.assertIn(mime, store.call_args.args[2])
                self.assertEqual(store.call_args.args[3], ["fixture"])

    def test_unconfigured_vision_skips_without_loading_provider(self):
        with patch.dict(os.environ, {"CURIO_VISION_PROVIDER": ""}), patch.object(vision_caption, "get_vision_provider") as provider:
            result = vision_caption.run({"saved_content_id": uuid4()})
        self.assertEqual(result.provenance["skipped"], "provider_unconfigured")
        provider.assert_not_called()

    def test_failure_schedule_and_log_redaction(self):
        for attempt, expected in enumerate((15, 60, 300, None), 1):
            job = {"saved_content_id": uuid4(), "stage": "vision_caption", "attempts": attempt}
            with (
                self.subTest(attempt=attempt),
                patch.object(enrichment_repository, "claim_next_stage", return_value=job),
                patch.object(vision_caption, "run", side_effect=RuntimeError("private caption")),
                patch.object(enrichment_repository, "mark_stage_failed") as fail,
                self.assertLogs(enrichment.logger, level="WARNING") as logs,
            ):
                self.assertTrue(enrichment.process_next_stage())
                fail.assert_called_once_with(job, "RuntimeError", expected)
                self.assertNotIn("private caption", logs.output[0])

    def test_orphan_cleaner_aborts_remote_parts_before_deleting_key(self):
        row = {"id": uuid4(), "object_bucket": "test-bucket", "object_key": "stored-files/test", "upload_id": "parts"}
        client = Mock()
        client.abort_multipart_upload.side_effect = ClientError({"Error": {"Code": "NoSuchUpload"}}, "AbortMultipartUpload")
        with (
            patch.object(database, "connect", return_value=nullcontext("connection")),
            patch.object(upload_repository, "list_expired_reservations", return_value=[row]),
            patch.object(object_storage, "client", return_value=client),
            patch.object(upload_repository, "delete_reservation") as delete,
        ):
            self.assertEqual(enrichment.reconcile_expired_uploads(), 1)
        self.assertEqual([call[0] for call in client.method_calls], ["abort_multipart_upload", "delete_object"])
        delete.assert_called_once_with("connection", row["id"])


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class StageQueueIntegrationTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.61", 1234))
        self.reservations = []
        self.items = []
        self.addCleanup(self._delete_records)
        self.storage = TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.enterContext(patch.object(local_storage, "UPLOADS_PATH", Path(self.storage.name)))
        self.enterContext(patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": "", "CURIO_VISION_PROVIDER": "fake"}))

    def _delete_records(self):
        with database.connect() as connection:
            for reservation in self.reservations:
                upload_repository.delete_reservation(connection, reservation)
            for item in self.items:
                connection.execute("DELETE FROM curio.saved_content WHERE id = %s", (item,))

    def _upload(self, *, commit=True, data=None, mime="image/png"):
        if data is None:
            data = png(color=f"#{uuid4().hex[:6]}")
        response = self.client.get("/v2/upload", params={
            "filename": "source." + mime.split("/")[-1], "mimeType": mime, "sizeBytes": len(data),
            "sha256": sha256(data).hexdigest(),
        })
        self.assertEqual(response.status_code, 200, response.text)
        reservation = response.json()
        reservation_id = UUID(reservation["reservationId"])
        self.reservations.append(reservation_id)
        self.assertEqual(self.client.put(reservation["url"], content=data).status_code, 204)
        if not commit:
            return reservation_id, reservation["storagePath"]
        response = self.client.post("/v2/files", json={"reservationId": str(reservation_id)})
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        item_id = UUID(result["itemId"])
        self.items.append(item_id)
        return item_id, UUID(result["assetId"]), data

    def _statuses(self, item_id):
        with database.connect() as connection:
            rows = connection.execute("""
                SELECT stage, status, attempts, last_error_code,
                       extract(epoch FROM (available_at - clock_timestamp())) AS remaining
                FROM curio.processing_stage WHERE saved_content_id = %s
            """, (item_id,)).fetchall()
        return {row["stage"]: row for row in rows}

    def _expire_or_unlock(self, item_id, stage, *, expire=False):
        with database.connect() as connection:
            if expire:
                connection.execute("""
                    UPDATE curio.processing_stage SET lease_until = now() - interval '1 second'
                    WHERE saved_content_id = %s AND stage = %s
                """, (item_id, stage))
            else:
                connection.execute("""
                    UPDATE curio.processing_stage SET available_at = now() - interval '1 second'
                    WHERE saved_content_id = %s AND stage = %s
                """, (item_id, stage))

    def _drain(self):
        for _ in range(20):
            if not enrichment.process_next_stage():
                return
        self.fail("Worker repeatedly claimed jobs that should have settled")

    def test_caption_failure_isolated_with_three_delays_and_one_ocr_write(self):
        item, asset, original = self._upload()
        with (
            patch.object(enrichment.ocr, "recognize", return_value=[("Observed harbor", (1, 2, 29, 21))]) as recognize,
            patch.object(vision_caption, "get_vision_provider", side_effect=RuntimeError("synthetic outage")),
        ):
            self._drain()
            for attempt, delay in enumerate((15, 60, 300), 1):
                jobs = self._statuses(item)
                self.assertEqual(jobs["vision_caption"]["status"], "pending")
                self.assertEqual(jobs["vision_caption"]["attempts"], attempt)
                self.assertAlmostEqual(float(jobs["vision_caption"]["remaining"]), delay, delta=2)
                self.assertEqual(jobs["thumbnail"]["status"], "completed")
                self.assertEqual(jobs["ocr"]["status"], "completed")
                self.assertEqual(jobs["tags"]["attempts"], 0)
                detail = self.client.get(f"/saved-items/{item}").json()
                self.assertEqual(detail["ocr_status"], "complete")
                self.assertEqual(detail["enrichment_status"], "pending")
                self._expire_or_unlock(item, "vision_caption")
                self._drain()
        self.assertEqual(self._statuses(item)["vision_caption"]["status"], "failed")
        self.assertEqual(self._statuses(item)["tags"]["status"], "completed")
        recognize.assert_called_once()
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/content").content, original)
        self.assertEqual(self.client.get(f"/saved-items/{item}/text").json()[0]["raw_text"], "Observed harbor")

    def test_successful_caption_stays_separate_and_proposes_tags(self):
        item, asset, _ = self._upload()
        with (
            patch.object(enrichment.ocr, "recognize", return_value=[("Observed harbor", (1, 2, 29, 21))]),
            patch.object(enrichment_repository, "tag_vocabulary", return_value=["fixture"]),
        ):
            self._drain()
        self.assertTrue(all(row["status"] == "completed" for row in self._statuses(item).values()))
        rows = enrichment_repository.list_stage_evidence(item)
        self.assertEqual([row["source_kind"] for row in rows], ["ocr", "vision_caption"])
        self.assertEqual(rows[1]["keywords"], ["fixture"])
        self.assertIn("image/webp", rows[1]["raw_text"])
        self.assertEqual(self.client.get("/saved-items", params={"q": "Fake caption"}).json(), [])
        found = self.client.get("/saved-items/page", params={"q": "Observed harbor", "kind": "image"}).json()["items"]
        self.assertEqual(found[0]["ocr_match"]["bounding_box"], [1, 2, 29, 21])
        metadata_only = self.client.get("/saved-items/page", params={"q": "Observed harbor", "metadata_only": "true"})
        self.assertEqual(metadata_only.json()["items"], [])
        self.assertEqual(len(self.client.get(f"/saved-items/{item}/text").json()), 1)
        record = database.get_item(item)
        self.assertEqual(record["tags"], [])
        self.assertEqual(record["tag_suggestions"][0]["source_kind"], "vision_caption")
        detail = self.client.get(f"/saved-items/{item}").json()
        self.assertEqual(detail["tag_suggestions"][0]["source_kind"], "vision_caption")
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/url?tier=sm").json()["tier"], "sm")

    def test_invalid_image_is_quarantined_and_consumers_never_start(self):
        item, asset, data = self._upload()
        with (
            patch.object(safety_scan, "is_safe_image", return_value=False),
            patch.object(enrichment.ocr, "recognize") as recognize,
        ):
            self._drain()
        jobs = self._statuses(item)
        self.assertEqual(jobs["safety_scan"]["last_error_code"], "unsafe_image")
        self.assertTrue(all(row["status"] == "cleaned" for stage, row in jobs.items() if stage != "safety_scan"))
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/url").status_code, 404)
        self.assertEqual(self.client.get(f"/saved-items/{item}/images/0").status_code, 404)
        digest = sha256(data).hexdigest()
        matches = self.client.post("/capture-batches/check-hashes", json={"hashes": [digest]}).json()
        self.assertEqual(matches, [{"sha256": digest, "rejected": True, "itemId": None, "assetId": None}])
        self.assertEqual(self.client.post("/v2/files", json={"reservationId": str(self.reservations[-1])}).status_code, 422)
        retry = self.client.get("/v2/upload", params={
            "filename": "again.png", "mimeType": "image/png", "sizeBytes": len(data),
        }).json()
        self.reservations.append(UUID(retry["reservationId"]))
        self.assertEqual(self.client.put(retry["url"], content=data).status_code, 204)
        self.assertEqual(self.client.post("/v2/files", json={"reservationId": retry["reservationId"]}).status_code, 422)
        recognize.assert_not_called()

    def test_original_routes_wait_for_safety_and_use_the_stored_mime(self):
        output = io.BytesIO()
        Image.new("RGB", (32, 20), f"#{uuid4().hex[:6]}").save(output, format="JPEG")
        data = output.getvalue()
        reservation = self.client.get("/v2/upload", params={
            "filename": "source.jpg", "mimeType": "image/jpeg", "sizeBytes": len(data),
        }).json()
        self.reservations.append(UUID(reservation["reservationId"]))
        self.assertEqual(self.client.put(reservation["url"], content=data).status_code, 204)
        result = self.client.post("/v2/files", json={"reservationId": reservation["reservationId"]}).json()
        self.items.append(UUID(result["itemId"]))
        asset = result["assetId"]
        original = f"/saved-items/{result['itemId']}/images/0"
        self.assertEqual(self.client.get(original).status_code, 404)
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/url").status_code, 404)
        self.assertTrue(enrichment.process_next_stage())
        response = self.client.get(original)
        self.assertEqual(response.headers["Content-Type"], "image/jpeg")
        self.assertEqual(response.content, data)
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/content").content, data)

    def test_truncated_jpeg_never_becomes_readable(self):
        output = io.BytesIO()
        Image.effect_noise((80, 80), 30).convert("RGB").save(output, "JPEG")
        item, asset, _ = self._upload(data=output.getvalue()[:-150], mime="image/jpeg")
        self._drain()
        self.assertEqual(self._statuses(item)["safety_scan"]["last_error_code"], "unsafe_image")
        for path in (f"/v2/assets/{asset}/url", f"/v2/assets/{asset}/content", f"/saved-items/{item}/image"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_large_webp_commits_then_becomes_readable_after_safety(self):
        output = io.BytesIO()
        Image.frombytes("RGB", (640, 640), Random(42).randbytes(640 * 640 * 3)).save(output, "WEBP", lossless=True)
        data = output.getvalue()
        self.assertGreater(len(data), 1024 * 1024)
        _, asset, _ = self._upload(data=data, mime="image/webp")
        self.assertTrue(enrichment.process_next_stage())
        path = f"/v2/assets/{asset}/content"
        self.assertEqual(self.client.get(path).content, data)
        committed = self.client.post("/v2/files", json={"reservationId": str(self.reservations[-1])}).json()
        self.assertEqual((committed["assetId"], committed["width"], committed["height"], committed["mimeType"]),
                         (str(asset), 640, 640, "image/webp"))

    def test_concurrent_claim_and_expired_lease_fence_stale_persistence(self):
        item, _, _ = self._upload()
        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(workers.map(enrichment_repository.claim_next_stage, (600, 600)))
        old_job, = [result for result in attempts if result is not None]
        self.assertEqual(old_job["stage"], "safety_scan")
        self._expire_or_unlock(item, "safety_scan", expire=True)
        new_job = enrichment_repository.claim_next_stage(600)
        self.assertEqual(new_job["attempts"], 2)
        stale_write = Mock()
        self.assertFalse(enrichment_repository.mark_stage_completed(old_job, {}, stale_write))
        stale_write.assert_not_called()
        self.assertTrue(enrichment_repository.mark_stage_completed(new_job, {}))

    def test_orphan_sweep_removes_expired_file_and_keeps_committed_original(self):
        orphan, key = self._upload(commit=False)
        _, asset, _ = self._upload()
        self.assertTrue(enrichment.process_next_stage())
        self.assertIsNotNone(local_storage.get_image_path(key))
        with database.connect() as connection:
            connection.execute("""
                UPDATE curio.upload_reservation SET lease_until = now() - interval '1 second' WHERE id = ANY(%s)
            """, (self.reservations,))
        self.assertEqual(enrichment.reconcile_expired_uploads(), 1)
        self.assertIsNone(local_storage.get_image_path(key))
        self.assertEqual(self.client.get(f"/v2/assets/{asset}/content").status_code, 200)
        with database.connect() as connection:
            self.assertIsNone(upload_repository.lock_reservation(connection, orphan))

    def test_cleanup_defers_failed_objects_without_extending_the_upload_lease(self):
        orphan, _ = self._upload(commit=False)
        with database.connect() as connection:
            connection.execute("UPDATE curio.upload_reservation SET lease_until = now() - interval '1 second' WHERE id = %s", (orphan,))
        with patch.object(media_storage, "delete_abandoned_upload", side_effect=OSError("temporary")) as remove:
            self.assertEqual(enrichment.reconcile_expired_uploads(), 0)
            self.assertEqual(enrichment.reconcile_expired_uploads(), 0)
        remove.assert_called_once()
        self.assertEqual(self.client.post("/v2/files", json={"reservationId": str(orphan)}).status_code, 410)

    def test_inspection_releases_reservation_and_honors_a_concurrent_expiration(self):
        reservation, _ = self._upload(commit=False)
        entered, resume = Event(), Event()
        inspect = uploads._payload_metadata

        def paused(source, reservation):
            entered.set()
            if not resume.wait(5):
                raise TimeoutError("Test never released the inspection")
            return inspect(source, reservation)

        with patch.object(uploads, "_payload_metadata", side_effect=paused), ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.client.post, "/v2/files", json={"reservationId": str(reservation)})
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.client.get("/saved-items/page").status_code, 200)
                with database.connect() as connection:
                    connection.execute("SELECT id FROM curio.upload_reservation WHERE id = %s FOR UPDATE NOWAIT", (reservation,))
                    connection.execute("UPDATE curio.upload_reservation SET lease_until = now() - interval '1 second' WHERE id = %s", (reservation,))
            finally:
                resume.set()
            self.assertEqual(pending.result(timeout=5).status_code, 410)
