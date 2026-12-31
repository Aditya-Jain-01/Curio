import io
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from PIL import Image

from backend.business_logic import uploads
from backend.data_access import database, local_storage, object_storage, upload_repository
from backend.main import app


def make_image(color="green"):
    image = io.BytesIO()
    Image.new("RGB", (32, 20), color=color).save(image, format="PNG")
    return image.getvalue()


class UploadRoutesTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.29", 1234))
        self.connection = MagicMock()
        self.mock(database, "is_configured", return_value=True)
        self.mock(database, "connect", side_effect=lambda: nullcontext(self.connection))
        self.mock(object_storage, "is_configured", return_value=True)
        self.environment = patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": "test-originals"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.png = make_image()
        self.digest = sha256(self.png).hexdigest()
        self.reservation_id = uuid4()
        self.item_id = uuid4()
        self.asset_id = uuid4()
        self.key = f"stored-files/{self.reservation_id.hex}.png"
        self.reservation = {
            "id": self.reservation_id, "object_key": self.key, "object_bucket": "test-originals",
            "original_filename": "test.png", "upload_id": None, "part_size_bytes": None,
            "expected_bytes": len(self.png), "expected_sha256": self.digest, "mime_type": "image/png",
            "lease_until": datetime.now(UTC) + timedelta(minutes=15), "committed_asset_id": None,
        }
        self.asset = {
            "item_id": self.item_id, "asset_id": self.asset_id, "sha256": self.digest, "mime_type": "image/png",
            "width": 32, "height": 20, "size_bytes": len(self.png), "storage_key": self.key,
            "object_bucket": "test-originals", "access_state": "ready", "thumbnails": None,
        }
        self.head = {"ETag": '"stored-etag"', "ContentLength": len(self.png), "ContentType": "image/png"}

    def mock(self, module, name, **kwargs):
        patcher = patch.object(module, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def reserve_params(self, size=None):
        return {"filename": "test.png", "mimeType": "image/png", "sizeBytes": size or len(self.png), "sha256": self.digest}

    def lock(self):
        return self.mock(upload_repository, "lock_reservation", return_value=self.reservation)

    def test_hash_check_retains_input_order_and_returns_existing_asset_ids(self):
        matches = self.mock(upload_repository, "find_by_hashes", return_value=[self.asset])
        absent = "a" * 64
        response = self.client.post("/capture-batches/check-hashes", json={"hashes": [self.digest.upper(), absent, self.digest]})
        self.assertEqual(response.status_code, 200, response.text)
        match = {"sha256": self.digest, "itemId": self.item_id.hex, "assetId": str(self.asset_id)}
        self.assertEqual(response.json(), [match, {"sha256": absent, "itemId": None, "assetId": None}, match])
        matches.assert_called_once_with(self.connection, [self.digest, absent])
        self.assertEqual(self.client.post("/capture-batches/check-hashes", json={"hashes": ["invalid"]}).status_code, 422)

    def test_single_upload_reserves_the_signed_length_type_and_create_condition(self):
        sign = self.mock(object_storage, "presign_put", return_value="https://bucket.invalid/put")
        reserve = self.mock(upload_repository, "create_reservation")
        response = self.client.get("/v2/upload", params=self.reserve_params())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        result = response.json()
        key = f"stored-files/{UUID(result['reservationId']).hex}.png"
        self.assertEqual(result["mode"], "r2")
        self.assertEqual(result["storagePath"], key)
        self.assertEqual(result["headers"], {"Content-Type": "image/png", "If-None-Match": "*"})
        sign.assert_called_once_with(
            "test-originals", key, "image/png", expires_in=uploads.PUT_TTL, content_length=len(self.png), create_only=True,
        )
        record = reserve.call_args.kwargs
        self.assertEqual(record["object_key"], key)
        self.assertEqual(record["expected_sha256"], self.digest)
        self.assertEqual(record["object_bucket"], "test-originals")
        self.assertGreater(record["lease_until"], datetime.fromisoformat(result["expiresAt"]))
        self.assertEqual(self.client.get("/v2/upload", params=self.reserve_params(uploads.PART_SIZE + 1)).status_code, 422)

    def test_multipart_signs_exact_part_sizes_and_returns_ordered_parts(self):
        self.mock(object_storage, "create_multipart_upload", return_value="remote-upload")
        sign = self.mock(object_storage, "presign_upload_part", side_effect=["https://bucket.invalid/p1", "https://bucket.invalid/p2"])
        reserve = self.mock(upload_repository, "create_reservation")
        response = self.client.get("/v2/upload/multipart", params=self.reserve_params(uploads.PART_SIZE + 27))
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["mode"], "multipart")
        self.assertEqual(result["chunkSizeBytes"], uploads.PART_SIZE)
        self.assertEqual([(part["partNumber"], part["sizeBytes"]) for part in result["parts"]], [(1, uploads.PART_SIZE), (2, 27)])
        self.assertEqual([call.kwargs["content_length"] for call in sign.call_args_list], [uploads.PART_SIZE, 27])
        self.assertEqual(reserve.call_args.kwargs["upload_id"], "remote-upload")

    def test_multipart_completion_checks_parts_and_is_retryable(self):
        self.reservation.update(upload_id="remote-upload", part_size_bytes=uploads.PART_SIZE)
        self.lock()
        head = self.mock(object_storage, "head_object", side_effect=[None, self.head])
        complete = self.mock(object_storage, "complete_multipart_upload")
        clear = self.mock(upload_repository, "clear_multipart_upload")
        endpoint = "/v2/upload/multipart/complete"
        payload = {"reservationId": str(self.reservation_id), "parts": [{"partNumber": 2, "etag": '"part"'}]}
        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 422)
        complete.assert_not_called()
        head.assert_not_called()
        payload["parts"][0]["partNumber"] = 1
        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 204)
        complete.assert_called_once_with(
            "test-originals", self.key, "remote-upload", [{"PartNumber": 1, "ETag": '"part"'}], create_only=True,
        )
        clear.assert_called_once_with(self.connection, self.reservation_id)
        self.reservation["upload_id"] = None
        self.assertEqual(self.client.post(endpoint, json=payload).status_code, 204)
        complete.assert_called_once()

    def test_multipart_completion_recovers_when_storage_already_completed(self):
        self.reservation.update(upload_id="remote-upload", part_size_bytes=uploads.PART_SIZE)
        self.lock()
        self.mock(object_storage, "head_object", side_effect=[None, self.head])
        self.mock(object_storage, "complete_multipart_upload", side_effect=ClientError(
            {"Error": {"Code": "NoSuchUpload"}}, "CompleteMultipartUpload",
        ))
        clear = self.mock(upload_repository, "clear_multipart_upload")
        response = self.client.post("/v2/upload/multipart/complete", json={
            "reservationId": str(self.reservation_id), "parts": [{"partNumber": 1, "etag": '"part"'}],
        })
        self.assertEqual(response.status_code, 204, response.text)
        clear.assert_called_once()

    def test_commit_hashes_stored_payload_and_enqueues_stages_once(self):
        self.lock()
        self.mock(object_storage, "head_object", return_value=self.head)
        open_object = self.mock(object_storage, "open_object", side_effect=lambda *args, **kwargs: io.BytesIO(self.png))
        insert = self.mock(upload_repository, "insert_image_asset", return_value=self.asset)
        enqueue = self.mock(upload_repository, "enqueue_stages")
        mark = self.mock(upload_repository, "mark_committed")
        request = {"reservationId": str(self.reservation_id), "width": 32, "height": 20}
        response = self.client.post("/v2/files", json=request)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), {
            "itemId": self.item_id.hex, "assetId": str(self.asset_id), "sha256": self.digest, "sizeBytes": len(self.png),
            "mimeType": "image/png", "width": 32, "height": 20, "duplicate": False,
        })
        open_object.assert_called_once_with("test-originals", self.key, etag='"stored-etag"')
        insert.assert_called_once_with(self.connection, self.reservation, self.digest, 32, 20)
        enqueue.assert_called_once_with(
            self.connection, self.item_id, ("safety_scan", "thumbnail", "visual_meta", "ocr", "vision_caption", "tags", "embed"),
        )
        mark.assert_called_once_with(self.connection, self.reservation_id, self.asset_id)
        self.reservation["committed_asset_id"] = self.asset_id
        self.mock(upload_repository, "get_asset", return_value=self.asset)
        self.assertEqual(self.client.post("/v2/files", json=request).json(), response.json())
        open_object.assert_called_once()
        enqueue.assert_called_once()

    def test_commit_rejects_wrong_digest_expired_lease_and_incomplete_multipart(self):
        self.lock()
        head = self.mock(object_storage, "head_object", return_value=self.head)
        self.mock(object_storage, "open_object", side_effect=lambda *args, **kwargs: io.BytesIO(self.png))
        insert = self.mock(upload_repository, "insert_image_asset")
        payload = {"reservationId": str(self.reservation_id)}
        self.reservation["expected_sha256"] = "a" * 64
        self.assertEqual(self.client.post("/v2/files", json=payload).status_code, 409)
        self.reservation["upload_id"] = "unfinished"
        self.assertEqual(self.client.post("/v2/files", json=payload).status_code, 409)
        self.reservation["lease_until"] = datetime.now(UTC) - timedelta(seconds=1)
        self.assertEqual(self.client.post("/v2/files", json=payload).status_code, 410)
        head.assert_called_once()
        insert.assert_not_called()

    def test_commit_reads_complete_large_webp_from_object_storage(self):
        output = io.BytesIO()
        Image.frombytes("RGB", (640, 640), Random(42).randbytes(640 * 640 * 3)).save(output, "WEBP", lossless=True)
        data = output.getvalue()
        self.assertGreater(len(data), 1024 * 1024)
        digest = sha256(data).hexdigest()
        self.reservation.update(mime_type="image/webp", expected_bytes=len(data), expected_sha256=digest)
        self.asset.update(mime_type="image/webp", size_bytes=len(data), sha256=digest, width=640, height=640)
        self.head.update(ContentType="image/webp", ContentLength=len(data))
        self.lock()
        self.mock(object_storage, "head_object", return_value=self.head)
        self.mock(object_storage, "open_object", side_effect=lambda *args, **kwargs: io.BytesIO(data))
        insert = self.mock(upload_repository, "insert_image_asset", return_value=self.asset)
        response = self.client.post("/v2/files", json={"reservationId": str(self.reservation_id)})
        self.assertEqual(response.status_code, 201, response.text)
        insert.assert_called_once_with(self.connection, self.reservation, digest, 640, 640)

    def test_commit_rechecks_the_object_version_after_inspection(self):
        self.lock()
        self.mock(object_storage, "head_object", side_effect=[self.head, {**self.head, "ETag": '"changed"'}])
        self.mock(object_storage, "open_object", side_effect=lambda *args, **kwargs: io.BytesIO(self.png))
        insert = self.mock(upload_repository, "insert_image_asset")
        response = self.client.post("/v2/files", json={"reservationId": str(self.reservation_id)})
        self.assertEqual(response.status_code, 409, response.text)
        insert.assert_not_called()

    def test_local_fallback_upload_and_png_stream(self):
        self.reservation["object_bucket"] = None
        self.asset["object_bucket"] = None
        self.lock()
        self.mock(upload_repository, "create_reservation")
        self.mock(upload_repository, "get_asset", return_value=self.asset)
        self.mock(upload_repository, "insert_image_asset", return_value=self.asset)
        self.mock(upload_repository, "enqueue_stages")
        self.mock(upload_repository, "mark_committed")
        with TemporaryDirectory() as tmp, patch.object(local_storage, "UPLOADS_PATH", Path(tmp)):
            with patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}):
                response = self.client.get("/v2/upload/multipart", params=self.reserve_params())
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["mode"], "local")
            path = f"/v2/uploads/{self.reservation_id}/content"
            self.assertEqual(self.client.put(path, content=self.png + b"x").status_code, 413)
            self.assertEqual(self.client.put(path, content=self.png).status_code, 204)
            self.assertEqual(self.client.put(path, content=self.png).status_code, 204)
            committed = self.client.post("/v2/files", json={"reservationId": str(self.reservation_id)})
            self.assertEqual(committed.status_code, 201, committed.text)
            asset_url = self.client.get(f"/v2/assets/{self.asset_id}/url", params={"tier": "sm"}).json()
            self.assertEqual(asset_url["tier"], "original")
            self.assertEqual(asset_url["mode"], "local")
            original = self.client.get(asset_url["url"])
            self.assertEqual(original.headers["content-type"], "image/png")
            self.assertEqual(original.content, self.png)

    def test_cloud_tier_url_and_infected_asset_block(self):
        self.asset["thumbnails"] = {"md": f"derived/{self.asset_id}/md.webp"}
        self.mock(upload_repository, "get_asset", return_value=self.asset)
        sign = self.mock(object_storage, "presign_get", return_value="https://bucket.invalid/preview")
        path = f"/v2/assets/{self.asset_id}/url?tier=md"
        response = self.client.get(path)
        self.assertEqual(response.json(), {
            "mode": "r2", "url": "https://bucket.invalid/preview", "tier": "md", "mimeType": "image/webp",
        })
        sign.assert_called_once_with("test-originals", self.asset["thumbnails"]["md"], expires_in=uploads.READ_TTL)
        self.asset["access_state"] = "rejected"
        self.assertEqual(self.client.get(path).status_code, 404)
        sign.assert_called_once()


class SigV4UploadTest(TestCase):
    def test_browser_urls_sign_length_and_single_upload_is_create_only(self):
        client = boto3.client(
            "s3", endpoint_url="https://example.invalid", region_name="auto",
            aws_access_key_id="test-key", aws_secret_access_key="test-secret",
            config=Config(signature_version="s3v4", request_checksum_calculation="when_required"),
        )
        with patch.object(object_storage, "client", return_value=client):
            single = object_storage.presign_put(
                "bucket", "image.png", "image/png", content_length=9, create_only=True,
            )
            part = object_storage.presign_upload_part("bucket", "image.png", "upload", 1, content_length=9)
        signed = parse_qs(urlsplit(single).query)["X-Amz-SignedHeaders"][0].split(";")
        self.assertEqual(set(signed), {"content-length", "content-type", "host", "if-none-match"})
        signed_part = parse_qs(urlsplit(part).query)["X-Amz-SignedHeaders"][0].split(";")
        self.assertEqual(set(signed_part), {"content-length", "host"})


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class ConcurrentLocalCommitTest(TestCase):
    def test_two_reservations_with_the_same_bytes_share_one_asset_and_stage_set(self):
        png = make_image(f"#{uuid4().hex[:6]}")
        digest = sha256(png).hexdigest()
        reservation_ids = []
        item_ids = set()

        def cleanup():
            with database.connect() as connection:
                for reservation_id in reservation_ids:
                    upload_repository.delete_reservation(connection, reservation_id)
                for item_id in item_ids:
                    connection.execute("DELETE FROM curio.saved_content WHERE id = %s", (item_id,))

        self.addCleanup(cleanup)
        with TemporaryDirectory() as tmp, patch.object(local_storage, "UPLOADS_PATH", Path(tmp)):
            with patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}):
                client = TestClient(app, client=("192.0.2.30", 1234))
                for index in range(2):
                    response = client.get(
                        "/v2/upload", params={"filename": f"{index}.png", "mimeType": "image/png", "sizeBytes": len(png)},
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    reserved = response.json()
                    reservation_ids.append(UUID(reserved["reservationId"]))
                    self.assertEqual(client.put(reserved["url"], content=png).status_code, 204)

                def commit(reservation_id):
                    return client.post("/v2/files", json={"reservationId": str(reservation_id)})

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(commit, reservation_ids))
                for response in results:
                    self.assertEqual(response.status_code, 201, response.text)
                    item_ids.add(UUID(response.json()["itemId"]))
                self.assertEqual(len(item_ids), 1)
                self.assertEqual(len({response.json()["assetId"] for response in results}), 1)
                self.assertEqual(sorted(response.json()["duplicate"] for response in results), [False, True])
                duplicate = reservation_ids[next(i for i, response in enumerate(results) if response.json()["duplicate"])]
                item_id = next(iter(item_ids))
                with database.connect() as connection:
                    rows = connection.execute(
                        "SELECT stage FROM curio.processing_stage WHERE saved_content_id = %s", (item_id,),
                    ).fetchall()
                    connection.execute(
                        "UPDATE curio.upload_reservation SET lease_until = now() - interval '1 minute' WHERE id = ANY(%s)",
                        (reservation_ids,),
                    )
                    expired = upload_repository.list_expired_reservations(connection, 100)
                self.assertEqual({row["stage"] for row in rows}, set(uploads._INITIAL_STAGES))
                self.assertEqual({row["id"] for row in expired} & set(reservation_ids), {duplicate})
                result = client.post("/capture-batches/check-hashes", json={"hashes": [digest]}).json()
                self.assertEqual(result[0]["itemId"], item_id.hex)
