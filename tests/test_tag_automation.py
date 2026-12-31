import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.business_logic import enrichment
from backend.business_logic.tag_automation import suggest_tags, rule_suggestion
from backend.data_access import database, local_storage
from backend.main import app


class TagAutomationTest(unittest.TestCase):
    def test_custom_rule_uses_phrase_and_configured_tag(self):
        rule = {"phrase": "coastal birds", "tag": "Field Work"}
        self.assertEqual(rule_suggestion("Notes on Coastal  Birds at dawn", [], rule), {
            "tag": "Field Work", "excerpt": "Notes on Coastal  Birds at dawn",
        })
        self.assertIsNone(rule_suggestion("Notes on coastal birdseed.", [], rule))
        self.assertIsNone(rule_suggestion("coastal birds", ["field work"], rule))

    def test_review_queue_contains_only_items_with_unapproved_suggestions(self):
        rows = [
            {"saved_item_id": str(index), "original_filename": None, "note": "Field log",
             "kind": "note", "images": [], "tags": tags, "tag_suggestions": suggestions}
            for index, tags, suggestions in [
                (1, [], [{"tag": "Field Notes", "excerpt": "Field Notes from the coast"}]),
                (2, ["field notes"], [{"tag": "Field Notes", "excerpt": "Field Notes from the coast"}]),
                (3, [], []),
            ]
        ]
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(database, "list_items", return_value=rows),
            patch.object(local_storage, "list_metadata", return_value=[]),
        ):
            result = TestClient(app).get("/saved-items", params={"review": "tags"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([item["saved_item_id"] for item in result.json()], ["1"])

    def test_suggests_existing_tags_with_exact_source_evidence(self):
        self.assertEqual(suggest_tags(
            "Plan: visit the Coastal Birds reserve.\nThe artist drew a map.",
            ["Art", "Coastal Birds", "coastal birds", "Map"],
            ["map"],
        ), [{"tag": "Coastal Birds", "excerpt": "Plan: visit the Coastal Birds reserve."}])

    def test_worker_passes_a_proposal_without_editing_item_tags(self):
        job = {"saved_content_id": "item", "attempts": 1}
        note = {"kind": "note", "note": "Review the Coastal Birds log.", "tags": []}
        with (
            patch.object(enrichment.enrichment_repository, "claim", return_value=job),
            patch.object(enrichment.enrichment_repository, "tag_vocabulary", return_value=["Coastal Birds"]),
            patch.object(enrichment.automation_repository, "get_rule", return_value=None),
            patch.object(enrichment.database, "get_item", return_value=note),
            patch.object(enrichment.database, "is_configured", return_value=True),
            patch.object(enrichment.database, "connect") as connect,
            patch.object(enrichment.enrichment_repository, "enqueue_embed_stage") as enqueue,
            patch.object(enrichment.enrichment_repository, "finish", return_value=True) as finish,
        ):
            self.assertTrue(enrichment.process_next())
        self.assertEqual(note["tags"], [])
        self.assertEqual(finish.call_args.kwargs["tag_suggestions"], [
            {"tag": "Coastal Birds", "excerpt": note["note"]},
        ])
        enqueue.assert_called_once_with(connect.return_value.__enter__.return_value, job["saved_content_id"])
