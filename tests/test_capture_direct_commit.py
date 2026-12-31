from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.business_logic import capture, saved_items
from backend.data_access import capture_repository, database, local_storage, upload_repository
from backend.main import app


class CommitEntryTest(TestCase):
    def setUp(self):
        self.batch_id = uuid4()
        self.entry_id = uuid4()
        self.reservation_id = uuid4()
        self.item_id = uuid4()
        self.digest = "a" * 64
        self.connection = MagicMock()
        self.entry = {
            "id": self.entry_id,
            "filename": "photo.png",
            "expected_bytes": 1234,
            "saved_item_id": None,
            "uploaded_digest": None,
        }
        self.finished = {
            "id": self.entry_id,
            "saved_item_id": self.item_id.hex,
            "duplicate": False,
        }
        self.mock(database, "is_configured", return_value=True)
        self.mock(database, "connect", side_effect=lambda: nullcontext(self.connection))
        self.mock(capture_repository, "lock_entry", return_value=self.entry)
        self.finish = self.mock(capture_repository, "finish_entry")
        self.mock(capture_repository, "read_entry", return_value=self.finished)

    def mock(self, module, name, **kwargs):
        patcher = patch.object(module, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_reservation_commit_finishes_entry(self):
        commit = self.mock(
            capture.uploads,
            "commit_file",
            return_value={
                "itemId": self.item_id.hex,
                "sha256": self.digest,
                "sizeBytes": 1234,
                "duplicate": False,
            },
        )
        result = capture.commit_entry(self.batch_id, self.entry_id, reservation_id=self.reservation_id)
        commit.assert_called_once_with(self.reservation_id)
        self.finish.assert_called_once_with(self.connection, self.entry_id, self.item_id, self.digest, False)
        self.assertEqual(result, self.finished)

    def test_reservation_commit_repeat_same_digest_is_idempotent(self):
        self.entry.update(saved_item_id=self.item_id, uploaded_digest=self.digest)
        self.mock(
            capture.uploads,
            "commit_file",
            return_value={
                "itemId": self.item_id.hex,
                "sha256": self.digest,
                "sizeBytes": 1234,
                "duplicate": False,
            },
        )
        result = capture.commit_entry(self.batch_id, self.entry_id, reservation_id=self.reservation_id)
        self.finish.assert_not_called()
        self.assertEqual(result, self.finished)

    def test_reservation_commit_conflicting_digest_raises(self):
        self.entry.update(saved_item_id=self.item_id, uploaded_digest="b" * 64)
        self.mock(
            capture.uploads,
            "commit_file",
            return_value={
                "itemId": self.item_id.hex,
                "sha256": self.digest,
                "sizeBytes": 1234,
                "duplicate": False,
            },
        )
        with self.assertRaises(capture.CaptureConflict):
            capture.commit_entry(self.batch_id, self.entry_id, reservation_id=self.reservation_id)
        self.finish.assert_not_called()

    def test_reservation_commit_size_mismatch_raises(self):
        self.mock(
            capture.uploads,
            "commit_file",
            return_value={
                "itemId": self.item_id.hex,
                "sha256": self.digest,
                "sizeBytes": 999,
                "duplicate": False,
            },
        )
        with self.assertRaises(capture.CaptureConflict):
            capture.commit_entry(self.batch_id, self.entry_id, reservation_id=self.reservation_id)
        self.finish.assert_not_called()

    def test_sha256_duplicate_links_existing_item(self):
        find = self.mock(
            upload_repository,
            "find_by_hashes",
            return_value=[{"item_id": self.item_id, "access_state": "ready"}],
        )
        result = capture.commit_entry(self.batch_id, self.entry_id, digest=self.digest.upper())
        find.assert_called_once_with(self.connection, [self.digest])
        self.finish.assert_called_once_with(self.connection, self.entry_id, self.item_id, self.digest, True)
        self.assertEqual(result, self.finished)

    def test_sha256_unknown_raises_conflict(self):
        self.mock(upload_repository, "find_by_hashes", return_value=[])
        with self.assertRaises(capture.CaptureConflict):
            capture.commit_entry(self.batch_id, self.entry_id, digest=self.digest)
        self.finish.assert_not_called()

    def test_sha256_rejected_raises_rejected_image_error(self):
        self.mock(
            upload_repository,
            "find_by_hashes",
            return_value=[{"item_id": self.item_id, "access_state": "rejected"}],
        )
        with self.assertRaises(saved_items.RejectedImageError):
            capture.commit_entry(self.batch_id, self.entry_id, digest=self.digest)
        self.finish.assert_not_called()

    def test_controller_requires_exactly_one_commit_field(self):
        client = TestClient(app, client=("192.0.2.30", 1234))
        url = f"/capture-batches/{self.batch_id}/entries/{self.entry_id}/commit"
        self.assertEqual(client.post(url, json={}).status_code, 422)
        self.assertEqual(
            client.post(url, json={"reservationId": str(self.reservation_id), "sha256": self.digest}).status_code,
            422,
        )


class ThumbnailTierTest(TestCase):
    def test_tier_sm_serves_webp_and_falls_back_to_original(self):
        item_id = uuid4()
        with TemporaryDirectory() as directory:
            original_path = Path(directory) / "original.png"
            thumb_path = Path(directory) / "sm.webp"
            original_path.write_bytes(b"png-bytes")
            thumb_path.write_bytes(b"webp-bytes")
            paths = {"stored-files/a.png": original_path, "derived/a/sm.webp": thumb_path}

            with (
                patch.object(database, "is_configured", return_value=True),
                patch.object(local_storage, "get_image_path", side_effect=lambda key: paths.get(key)),
            ):
                with patch.object(
                    database,
                    "get_original_asset",
                    return_value={
                        "storage_key": "stored-files/a.png",
                        "object_bucket": None,
                        "mime_type": "image/png",
                        "thumbnails": {"sm": "derived/a/sm.webp"},
                        "access_state": "ready",
                    },
                ):
                    data, mime_type = saved_items.get_original(item_id, 0, tier="sm")
                    self.assertEqual(data, thumb_path)
                    self.assertEqual(mime_type, "image/webp")

                with patch.object(
                    database,
                    "get_original_asset",
                    return_value={
                        "storage_key": "stored-files/a.png",
                        "object_bucket": None,
                        "mime_type": "image/png",
                        "thumbnails": None,
                        "access_state": "ready",
                    },
                ):
                    data, mime_type = saved_items.get_original(item_id, 0, tier="sm")
                    self.assertEqual(data, original_path)
                    self.assertEqual(mime_type, "image/png")
