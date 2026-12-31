import json
import math
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from backend.business_logic import enrichment
from backend.business_logic.ai_providers.base import EMBEDDING_DIMS
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.business_logic.stages import embed
from backend.data_access import database, enrichment_repository


class EmbedStageUnitTest(TestCase):
    def test_unconfigured_embedding_provider_skips_without_loading_provider(self):
        with (
            patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": ""}),
            patch.object(embed, "get_embedding_provider") as factory,
        ):
            result = embed.run({"saved_content_id": uuid4(), "stage": "embed", "attempts": 1})
        self.assertEqual(result.provenance["skipped"], "provider_unconfigured")
        self.assertIsNone(result.persist)
        factory.assert_not_called()

    def test_no_text_segments_completes_without_calling_provider(self):
        item_id = uuid4()
        with (
            patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": "fake"}),
            patch.object(database, "get_item", return_value={"note": None}),
            patch.object(enrichment_repository, "list_unembedded_evidence", return_value=[]),
            patch.object(embed, "get_embedding_provider") as factory,
        ):
            result = embed.run({"saved_content_id": item_id, "stage": "embed", "attempts": 1})
        self.assertEqual(result.provenance["skipped"], "no_text_segments")
        self.assertEqual(result.provenance["embedded"], 0)
        self.assertIsNone(result.persist)
        factory.assert_not_called()

    def test_embeds_ocr_note_and_vision_segments_in_batches_of_32(self):
        item_id = uuid4()
        segments = [
            {"id": uuid4(), "source_kind": "note", "raw_text": "Field notebook entry", "keywords": None},
            {
                "id": uuid4(),
                "source_kind": "vision_caption",
                "raw_text": "Steep valley diagram",
                "keywords": ["valley", "contour"],
            },
            *[
                {"id": uuid4(), "source_kind": "ocr", "raw_text": f"OCR line {index}", "keywords": None}
                for index in range(33)
            ],
        ]
        seen_calls = []
        fake = FakeAdapter()

        class RecordingProvider:
            def embed(self, texts, dims=EMBEDDING_DIMS):
                seen_calls.append((len(texts), dims, list(texts)))
                return fake.embed(texts, dims=dims)

        with (
            patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": "fake"}),
            patch.object(database, "get_item", return_value={"note": "Field notebook entry"}),
            patch.object(enrichment_repository, "sync_note_evidence") as sync_note,
            patch.object(enrichment_repository, "list_unembedded_evidence", return_value=segments),
            patch.object(embed, "get_embedding_provider", return_value=RecordingProvider()),
            patch.object(enrichment_repository, "store_segment_embeddings") as store,
        ):
            result = embed.run({"saved_content_id": item_id, "stage": "embed", "attempts": 1})
            result.persist("connection")

        sync_note.assert_called_once_with(item_id, "Field notebook entry")
        self.assertEqual([call[0] for call in seen_calls], [32, 3])
        self.assertTrue(all(call[1] == EMBEDDING_DIMS for call in seen_calls))
        self.assertIn("Keywords: valley, contour", seen_calls[0][2][1])

        stored = store.call_args.args[1]
        self.assertEqual(len(stored), 35)
        self.assertEqual(result.provenance["embedded"], 35)
        self.assertEqual(result.provenance["dims"], 512)
        for literal, seg_id in stored:
            parsed = json.loads(literal)
            self.assertEqual(len(parsed), 512)
            self.assertAlmostEqual(math.hypot(*parsed), 1.0, places=5)
            self.assertIn(str(seg_id), result.provenance["segments"])

    def test_invalid_dimension_or_count_raises_value_error(self):
        item_id = uuid4()
        segment = {"id": uuid4(), "source_kind": "note", "raw_text": "Hello", "keywords": None}

        class BadDimsProvider:
            def embed(self, texts, dims=EMBEDDING_DIMS):
                return [[1.0] * 128 for _ in texts]

        class BadCountProvider:
            def embed(self, texts, dims=EMBEDDING_DIMS):
                return []

        for provider in (BadDimsProvider(), BadCountProvider()):
            with (
                self.subTest(provider=type(provider).__name__),
                patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": "fake"}),
                patch.object(database, "get_item", return_value={"note": None}),
                patch.object(enrichment_repository, "list_unembedded_evidence", return_value=[segment]),
                patch.object(embed, "get_embedding_provider", return_value=provider),
            ):
                with self.assertRaises(ValueError):
                    embed.run({"saved_content_id": item_id, "stage": "embed", "attempts": 1})

    def test_provider_error_uses_worker_retry_schedule_and_redacts_logs(self):
        for attempt, expected in enumerate((15, 60, 300, None), 1):
            job = {"saved_content_id": uuid4(), "stage": "embed", "attempts": attempt}
            with (
                self.subTest(attempt=attempt),
                patch.object(enrichment_repository, "claim_next_stage", return_value=job),
                patch.object(embed, "run", side_effect=RuntimeError("sensitive note content")),
                patch.object(enrichment_repository, "mark_stage_failed") as fail,
                self.assertLogs(enrichment.logger, level="WARNING") as logs,
            ):
                self.assertTrue(enrichment.process_next_stage())
            fail.assert_called_once_with(job, "RuntimeError", expected)
            self.assertNotIn("sensitive note content", "\n".join(logs.output))


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class EmbeddingDatabaseTest(TestCase):
    def test_migration_016_is_idempotent_and_embeds_standalone_note(self):
        database.migrate()
        database.migrate()
        item_id = uuid4()
        note_text = "Steep valley watershed contour notes."
        with database.connect() as connection:
            database.insert_item(connection, item_id, note_text, kind="note")
            enrichment_repository.enqueue_embed_stage(connection, item_id)
        self.addCleanup(self._delete_item, item_id)

        with patch.dict(os.environ, {"CURIO_EMBEDDING_PROVIDER": "fake"}):
            self.assertTrue(enrichment.process_next_stage())

        with database.connect() as connection:
            row = connection.execute(
                """
                SELECT source_kind, media_asset_id, vector_dims(embedding) AS dims,
                       tsv @@ plainto_tsquery('simple', 'watershed') AS has_tsv
                FROM curio.evidence_segment
                WHERE saved_content_id = %s AND source_kind = 'note'
                """,
                (item_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNone(row["media_asset_id"])
        self.assertEqual(row["dims"], 512)
        self.assertTrue(row["has_tsv"])

    def _delete_item(self, item_id):
        with database.connect() as connection:
            connection.execute("DELETE FROM curio.saved_content WHERE id = %s", (item_id,))
