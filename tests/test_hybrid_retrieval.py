import os
from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.business_logic import browse, retrieval
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.data_access import database, retrieval_repository
from backend.data_access.retrieval_repository import SearchFilters, SearchQueryBuilder
from backend.main import app


def _row(item_id, text, *, kind="image", source_kind="ocr", score=0.5, box=None, thumbnails=None, created_at=None):
    return {
        "item_id": item_id,
        "kind": kind,
        "created_at": created_at or datetime(2026, 12, 31, 12, 0, tzinfo=UTC),
        "asset_position": 0,
        "thumbnails": thumbnails,
        "segment_id": uuid4(),
        "source_kind": source_kind,
        "raw_text": text,
        "bounding_box": box,
        "page_number": None,
        "time_start": None,
        "time_end": None,
        "score": score,
    }


class SearchQueryBuilderTest(TestCase):
    def test_builds_all_prefilters_without_upload_batch_leakage(self):
        folder_id = uuid4()
        after = datetime(2026, 12, 1, tzinfo=UTC)
        before = datetime(2026, 12, 31, tzinfo=UTC)
        filters = SearchFilters(
            kinds=("image",),
            folder_ids=(folder_id,),
            tags=(" Field  Notes ",),
            created_after=after,
            created_before=before,
            color=(220, 40, 50),
            color_distance=45.0,
            quoted_phrases=("steep valley",),
            category="Field Notes",
        )
        where_sql, params = SearchQueryBuilder(filters).build_item_where()

        self.assertNotIn("capture_batch", where_sql.lower())
        self.assertNotIn("capture_entry", where_sql.lower())
        self.assertEqual(params["kinds"], ["image"])
        self.assertEqual(params["folder_ids"], [folder_id])
        self.assertEqual(params["tags"], ["field notes"])
        self.assertEqual(params["created_after"], after)
        self.assertEqual(params["created_before"], before)
        self.assertEqual((params["color_r"], params["color_g"], params["color_b"]), (220.0, 40.0, 50.0))
        self.assertEqual(params["color_distance"], 45.0)
        self.assertEqual(params["phrase_0"], "steep valley")
        self.assertEqual(params["category"], "Field Notes")
        self.assertIn("sqrt(", where_sql)
        self.assertIn("phrase_0", where_sql)


class HybridRetrievalServiceTest(TestCase):
    def test_parse_query_extracts_quoted_phrases(self):
        phrases, remainder = retrieval.parse_query('exam "steep valley" diagram "contour line"')
        self.assertEqual(phrases, ["steep valley", "contour line"])
        self.assertEqual(remainder, "exam diagram")

    def test_visual_caption_hybrid_rrf_rerank_and_threshold(self):
        vision_id = uuid4().hex
        noise_id = uuid4().hex

        class Repo:
            def lexical_candidates(self, filters, query_text, limit=50):
                return [
                    _row(
                        noise_id,
                        "Unrelated grocery receipt",
                        source_kind="ocr",
                        score=0.1,
                        box=[1, 2, 3, 4],
                    )
                ]

            def vector_candidates(self, filters, vector_literal, limit=50):
                return [
                    _row(
                        vision_id,
                        "Steep valley diagram with elevation contours",
                        source_kind="vision_caption",
                        score=0.92,
                        thumbnails={"sm": "derived/v/sm.webp", "md": "derived/v/md.webp"},
                    )
                ]

        fake = FakeAdapter()
        result = retrieval.search(
            {"query": "steep valley diagram", "rerankThreshold": 0.4},
            repository=Repo(),
            embedding_provider=fake,
            rerank_provider=fake,
        )
        self.assertEqual(result["total"], 1)
        self.assertFalse(result["hasMore"])
        hit = result["hits"][0]
        self.assertEqual(hit["itemId"], vision_id)
        self.assertEqual(hit["matchReason"], "vision_caption")
        self.assertEqual(hit["thumbnails"]["sm"], f"/saved-items/{vision_id}/images/0?tier=sm")
        self.assertIsNone(hit["chunks"][0]["boundingBox"])
        self.assertIsNone(hit["chunks"][0]["pageNumber"])
        self.assertIsNone(hit["chunks"][0]["timeStart"])
        self.assertIsNone(hit["chunks"][0]["timeEnd"])

    def test_multi_query_fanout_and_lexical_fallback_when_unconfigured(self):
        strong_id = uuid4().hex
        single_id = uuid4().hex
        seen_terms = []

        class Repo:
            def lexical_candidates(self, filters, query_text, limit=50):
                seen_terms.append(query_text)
                if query_text == "watershed":
                    return [_row(strong_id, "Watershed map", kind="note", source_kind="note", score=0.7)]
                return [
                    _row(strong_id, "Watershed basin", kind="note", source_kind="note", score=0.8),
                    _row(single_id, "Drainage basin", kind="note", source_kind="note", score=0.6),
                ]

            def vector_candidates(self, filters, vector_literal, limit=50):
                raise AssertionError("Should not run vector search when provider is unset")

        with patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": "", "CURIO_RERANK_PROVIDER": ""}):
            result = retrieval.search(
                {"queries": ["watershed", "basin"], "rerankThreshold": 0.1},
                repository=Repo(),
            )
        self.assertEqual(seen_terms, ["watershed", "basin"])
        self.assertEqual([hit["itemId"] for hit in result["hits"]], [strong_id, single_id])
        self.assertEqual(result["hits"][0]["thumbnails"], {})

    def test_keyset_filter_resources_emits_deterministic_cursor(self):
        first_ts = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
        second_ts = first_ts - timedelta(minutes=5)
        rows = [
            {"saved_item_id": uuid4().hex, "kind": "note", "created_at": first_ts, "original_filename": None, "note": "A", "tags": []},
            {"saved_item_id": uuid4().hex, "kind": "note", "created_at": second_ts, "original_filename": None, "note": "B", "tags": []},
        ]

        class Repo:
            def filter_resources(self, filters, cursor, limit=20):
                self.seen = (filters, cursor, limit)
                return rows

        repo = Repo()
        page = retrieval.filter_resources({"limit": 1}, repository=repo)
        self.assertTrue(page["hasMore"])
        self.assertEqual(len(page["items"]), 1)
        self.assertIsNotNone(page["nextCursor"])
        decoded_ts, decoded_id = retrieval.decode_cursor(page["nextCursor"])
        self.assertEqual(decoded_ts, first_ts)
        self.assertEqual(decoded_id.hex, rows[0]["saved_item_id"])


class SearchControllerTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.80", 1234))

    def test_v2_search_validation_and_503_when_db_unconfigured(self):
        self.assertEqual(self.client.post("/v2/search", json={"query": "   "}).status_code, 422)
        self.assertEqual(self.client.post("/v2/search", json={"query": "map", "color": [300, 0, 0]}).status_code, 422)
        with patch.object(database, "is_configured", return_value=False):
            self.assertEqual(self.client.post("/v2/search", json={"query": "map"}).status_code, 503)
            self.assertEqual(self.client.post("/v2/resources/filter", json={}).status_code, 503)

    def test_v2_search_and_filter_endpoints(self):
        item_id = uuid4().hex
        search_payload = {
            "total": 1,
            "hasMore": False,
            "nextCursor": None,
            "hits": [
                {
                    "itemId": item_id,
                    "kind": "image",
                    "score": 0.9,
                    "matchReason": "ocr",
                    "thumbnails": {"original": f"/saved-items/{item_id}/images/0"},
                    "chunks": [
                        {
                            "segmentId": str(uuid4()),
                            "sourceKind": "ocr",
                            "text": "Exact match",
                            "boundingBox": [10, 20, 30, 40],
                            "pageNumber": None,
                            "timeStart": None,
                            "timeEnd": None,
                            "score": 0.9,
                        }
                    ],
                }
            ],
        }
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(retrieval, "search", return_value=search_payload),
            patch.object(
                retrieval_repository,
                "filter_resources",
                return_value=[
                    {
                        "saved_item_id": item_id,
                        "original_filename": "a.png",
                        "note": None,
                        "kind": "image",
                        "tags": [],
                        "created_at": datetime(2026, 12, 31, tzinfo=UTC),
                    }
                ],
            ),
        ):
            res = self.client.post("/v2/search", json={"query": '"Exact match"'})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["hits"][0]["itemId"], item_id)

            flt = self.client.post("/v2/resources/filter", json={"kinds": ["image"], "limit": 10})
            self.assertEqual(flt.status_code, 200, flt.text)
            self.assertFalse(flt.json()["hasMore"])

            bad = self.client.post("/v2/resources/filter", json={"cursor": "not-base64!"})
            self.assertEqual(bad.status_code, 422)

    def test_saved_items_backwards_compatible_cursor_header(self):
        item_id = uuid4().hex
        page = {
            "items": [{"saved_item_id": item_id, "original_filename": None, "note": "Note", "kind": "note", "tags": []}],
            "next_cursor": "cursor-next",
        }
        with patch.object(browse, "list_page", return_value=page) as list_page:
            response = self.client.get("/saved-items", params={"limit": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("X-Next-Cursor"), "cursor-next")
        self.assertEqual([item["saved_item_id"] for item in response.json()], [item_id])
        list_page.assert_called_once()
