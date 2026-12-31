import io
import json
import os
import signal
from unittest import TestCase
from unittest.mock import Mock, patch

import psycopg
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.pq import TransactionStatus

from backend import observability, worker
from backend.data_access import database, object_storage
from backend.main import app


class ProbeTest(TestCase):
    def test_password_protects_api_while_probes_stay_available(self):
        secured = FastAPI()
        secured.add_middleware(observability.ApiMiddleware, rate=0, burst=1, access_password="test-only")

        @secured.get("/saved-items")
        @secured.get("/healthz")
        def get():
            return []

        with TestClient(secured) as client:
            self.assertEqual(client.get("/healthz").status_code, 200)
            denied = client.get("/saved-items")
            self.assertEqual(denied.status_code, 401)
            self.assertTrue(denied.headers["WWW-Authenticate"].startswith("Basic "))
            self.assertEqual(client.get("/saved-items", auth=("curio", "wrong")).status_code, 401)
            self.assertEqual(client.get("/saved-items", auth=("curio", "test-only")).status_code, 200)

    def test_liveness_does_not_touch_database(self):
        with patch.object(database, "connect") as connect:
            response = TestClient(app).get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        connect.assert_not_called()

    def test_readiness_reflects_database_availability(self):
        with patch.object(database, "ping", side_effect=[True, False]) as ping:
            client = TestClient(app)
            self.assertEqual(client.get("/readyz").status_code, 200)
            response = client.get("/readyz", headers={"X-Request-Id": "ready-check"})
        self.assertEqual(ping.call_count, 2)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["content-type"], "application/problem+json")
        self.assertEqual(response.json(), {
            "title": "Service Unavailable", "status": 503, "traceid": "ready-check",
            "detail": "Database is unavailable",
        })

    def test_lifespan_opens_and_closes_pool_without_in_process_worker_when_disabled(self):
        with (
            patch.dict(os.environ, {"CURIO_ENRICHMENT_ENABLED": "0"}),
            patch.object(database, "init_pool") as init,
            patch.object(database, "close_pool") as close,
            patch("backend.main.enrichment.run") as enrichment_run,
        ):
            with TestClient(app):
                init.assert_called_once_with()
                close.assert_not_called()
            close.assert_called_once_with()
            enrichment_run.assert_not_called()

    def test_http_and_validation_errors_return_problem_details(self):
        client = TestClient(app)
        missing = client.get("/unknown-path")
        self.assertEqual(missing.json()["traceid"], missing.headers["X-Request-Id"])
        self.assertEqual(missing.json()["status"], 404)
        invalid = client.post("/saved-items/notes", json={})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.headers["content-type"], "application/problem+json")
        self.assertIn("loc", invalid.json()["detail"][0])


class ObservabilityTest(TestCase):
    def setUp(self):
        self.api = FastAPI()

        @self.api.get("/probe/{entry}")
        def probe(entry: str):
            return {"trace_id": observability.trace_id.get()}

        @self.api.get("/fail")
        def fail():
            raise ValueError("sensitive source data")

        self.api.add_middleware(observability.ApiMiddleware, rate=1, burst=1)
        self.api.add_middleware(observability.RequestObservability)

    def test_propagates_request_id_and_logs_route_without_user_content(self):
        with self.assertLogs("curio.requests", level="INFO") as log:
            response = TestClient(self.api).get(
                "/probe/sensitive-path?query=sensitive-query",
                headers={"X-Request-Id": "request-123"},
            )
        self.assertEqual(response.headers["X-Request-Id"], "request-123")
        self.assertEqual(response.json()["trace_id"], "request-123")
        record = json.loads(log.records[0].message)
        self.assertEqual(record["trace_id"], "request-123")
        self.assertEqual(record["path"], "/probe/{entry}")
        self.assertEqual(record["status"], 200)
        self.assertEqual(record["method"], "GET")
        self.assertGreaterEqual(record["latency_ms"], 0)
        self.assertNotIn("sensitive", log.records[0].message)

    def test_rate_limit_is_per_ip_and_recovers(self):
        first = TestClient(self.api, client=("192.0.2.1", 1234))
        other = TestClient(self.api, client=("192.0.2.2", 1234))
        clock = Mock(return_value=0)
        with patch.object(observability, "monotonic", clock):
            self.assertEqual(first.get("/probe/1").status_code, 200)
            limited = first.get("/probe/2")
            self.assertEqual(limited.status_code, 429)
            self.assertEqual(limited.headers["Retry-After"], "1")
            self.assertEqual(limited.json()["traceid"], limited.headers["X-Request-Id"])
            self.assertEqual(other.get("/probe/1").status_code, 200)
            clock.return_value = 1
            self.assertEqual(first.get("/probe/3").status_code, 200)

    def test_unexpected_errors_hide_exception_details(self):
        with self.assertLogs("uvicorn.error", level="ERROR") as log:
            response = TestClient(self.api).get("/fail", headers={"X-Request-Id": "failed"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["traceid"], "failed")
        self.assertNotIn("sensitive", response.text)
        self.assertNotIn("sensitive", log.output[0])


class PoolTest(TestCase):
    def test_checkouts_reuse_connections_commit_on_success_and_roll_back_on_failure(self):
        connection = Mock()
        connection.info.transaction_status = TransactionStatus.IDLE
        connection.rollback.side_effect = lambda: setattr(
            connection.info, "transaction_status", TransactionStatus.IDLE,
        )
        pool = database._ConnectionPool("postgresql://example/curio", max_size=1, timeout=0)
        with patch.object(database.psycopg, "connect", return_value=connection) as dial:
            with pool.acquire():
                with self.assertRaisesRegex(psycopg.OperationalError, "timed out"):
                    pool.acquire()
            connection.commit.assert_called_once_with()
            with self.assertRaisesRegex(ValueError, "boom"):
                with pool.acquire():
                    connection.info.transaction_status = TransactionStatus.INERROR
                    raise ValueError("boom")
            connection.rollback.assert_called_once_with()
            connection.commit.assert_called_once_with()
            checkout = pool.acquire()
            pool.close()
            connection.close.assert_not_called()
            checkout.close()
            connection.close.assert_called_once_with()
            dial.assert_called_once()

    def test_ping_preserves_connect_patch_point(self):
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(database, "connect") as connect,
        ):
            execute = connect.return_value.__enter__.return_value.execute
            self.assertTrue(database.ping())
            execute.assert_called_once_with("SELECT 1")
            execute.side_effect = psycopg.OperationalError("unavailable")
            self.assertFalse(database.ping())


class MigrationStartupTest(TestCase):
    @patch.object(database, "sleep")
    @patch.object(database.psycopg, "connect")
    def test_compose_retries_opening_the_connection_but_not_failed_sql(self, connect, pause):
        url = "postgresql://example/curio"
        connection = connect.return_value
        connect.side_effect = [psycopg.OperationalError("starting up"), connection]
        execute = connection.__enter__.return_value.execute
        execute.side_effect = psycopg.OperationalError("migration statement failed")
        with (
            patch.dict(os.environ, {"DATABASE_URL": url, "DATABASE_URL_UNPOOLED": ""}),
            self.assertRaisesRegex(psycopg.OperationalError, "migration statement failed"),
        ):
            database.migrate(wait_for_db=True)
        self.assertEqual(connect.call_count, 2)
        pause.assert_called_once_with(1)
        execute.assert_called_once()


class R2Test(TestCase):
    @patch.object(object_storage, "client")
    def test_storage_and_presigning_use_the_existing_client(self, client_factory):
        s3 = client_factory.return_value
        body = io.BytesIO(b"image")
        s3.get_object.return_value = {"Body": body}
        object_storage.put_image("bucket", "image.png", b"image")
        self.assertEqual(object_storage.get_image("bucket", "image.png"), b"image")
        self.assertTrue(body.closed)
        object_storage.delete_image("bucket", "image.png")
        s3.put_object.assert_called_once_with(
            Bucket="bucket", Key="image.png", Body=b"image", ContentType="image/png",
        )
        s3.delete_object.assert_called_once_with(Bucket="bucket", Key="image.png")
        s3.get_object.side_effect = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        self.assertIsNone(object_storage.get_image("bucket", "missing"))
        object_storage.presign_put("bucket", "image.png", "image/png")
        s3.generate_presigned_url.assert_called_with(
            "put_object", Params={"Bucket": "bucket", "Key": "image.png", "ContentType": "image/png"},
            ExpiresIn=900,
        )
        object_storage.presign_get("bucket", "image.png", expires_in=60)
        s3.generate_presigned_url.assert_called_with(
            "get_object", Params={"Bucket": "bucket", "Key": "image.png"}, ExpiresIn=60,
        )

    @patch.object(object_storage, "client")
    def test_multipart_helpers_pass_upload_id_and_etags(self, client_factory):
        s3 = client_factory.return_value
        s3.create_multipart_upload.return_value = {"UploadId": "lease"}
        upload_id = object_storage.create_multipart_upload("bucket", "image", "image/png")
        s3.create_multipart_upload.assert_called_once_with(
            Bucket="bucket", Key="image", ContentType="image/png",
        )
        params = {"Bucket": "bucket", "Key": "image", "UploadId": upload_id}
        object_storage.presign_upload_part("bucket", "image", upload_id, 1)
        s3.generate_presigned_url.assert_called_once_with(
            "upload_part", Params={**params, "PartNumber": 1}, ExpiresIn=900,
        )
        parts = [{"PartNumber": 1, "ETag": '"part-1"'}]
        object_storage.complete_multipart_upload("bucket", "image", upload_id, parts)
        s3.complete_multipart_upload.assert_called_once_with(**params, MultipartUpload={"Parts": parts})
        object_storage.abort_multipart_upload("bucket", "image", upload_id)
        s3.abort_multipart_upload.assert_called_once_with(**params)

    @patch.object(object_storage, "client")
    def test_invalid_inputs_fail_before_contacting_s3(self, client_factory):
        with self.assertRaises(ValueError):
            object_storage.presign_get("bucket", "image", expires_in=0)
        with self.assertRaises(ValueError):
            object_storage.presign_upload_part("bucket", "image", "lease", 10_001)
        with self.assertRaises(ValueError):
            object_storage.complete_multipart_upload("bucket", "image", "lease", [{"PartNumber": 1}])
        with self.assertRaises(ValueError):
            object_storage.abort_multipart_upload("bucket", "image", "")
        client_factory.assert_not_called()


class StandaloneWorkerTest(TestCase):
    def test_sigterm_stops_the_loop_before_pool_shutdown(self):
        with (
            patch.object(worker.signal, "signal") as register,
            patch.object(database, "init_pool") as init,
            patch.object(database, "close_pool") as close,
            patch.object(worker.enrichment, "run") as run,
        ):
            def drain(stop):
                init.assert_called_once_with()
                close.assert_not_called()
                self.assertFalse(stop.is_set())
                handler = dict(call.args for call in register.call_args_list)[signal.SIGTERM]
                handler(signal.SIGTERM, None)
                self.assertTrue(stop.is_set())

            run.side_effect = drain
            worker.main()
        run.assert_called_once()
        close.assert_called_once_with()
