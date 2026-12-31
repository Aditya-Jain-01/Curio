from contextlib import nullcontext
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.data_access import ask_repository, database, local_storage
from backend.main import app


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class AskPassageTest(TestCase):
    def test_old_matches_scope_attachments_ranking_and_empty_results(self):
        old, recent, other_category = uuid4(), uuid4(), uuid4()
        distractors = [uuid4() for _ in range(21)]
        token = "harbor" + uuid4().hex
        category = "Field " + uuid4().hex
        with database.connect() as connection:
            database.insert_item(connection, old, f"A quiet {token} map.", kind="note", category=category)
            connection.execute("UPDATE curio.saved_content SET created_at = now() - interval '1 day' WHERE id = %s", (old,))
            database.insert_item(connection, recent, f"A loud {token}.", kind="note", category=category)
            database.insert_item(connection, other_category, f"A quiet {token} map.", kind="note", category="elsewhere")
            for item_id in distractors:
                database.insert_item(connection, item_id, "Unrelated notes", kind="note", category=category)
        self.addCleanup(self._delete, [old, recent, other_category, *distractors])
        client = TestClient(app, client=("192.0.2.69", 1234))
        page = client.get("/saved-items/page", params={"category": category, "limit": 20}).json()
        self.assertNotIn(old.hex, [item["saved_item_id"] for item in page["items"]])
        question = {"question": f"Where is the quiet {token} map?", "category": category}
        response = client.post("/saved-items/passages", json=question)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([match["saved_item_id"] for match in response.json()], [old.hex, recent.hex])
        self.assertEqual(response.json()[0]["text"], f"A quiet {token} map.")
        attached = client.post("/saved-items/passages", json={**question, "attached_ids": [str(recent), str(other_category)]})
        self.assertEqual([match["saved_item_id"] for match in attached.json()], [recent.hex])
        self.assertEqual(client.post("/saved-items/passages", json={"question": "what and where"}).json(), [])

    def _delete(self, ids):
        with database.connect() as connection:
            connection.execute("DELETE FROM curio.saved_content WHERE id = ANY(%s)", (ids,))


class AskPassageOfflineTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.72", 1234))

    def test_ranks_older_best_match_first_and_caps_at_three_citations(self):
        token = "harbormap"
        items = [
            {
                "saved_item_id": uuid4().hex,
                "note": f"Partial {token} note {index}.",
                "description": None,
                "title": f"Item {index}",
                "url": None,
                "original_filename": None,
            }
            for index in range(25)
        ]
        older_best = {
            "saved_item_id": uuid4().hex,
            "note": f"A quiet {token} ridge compass.",
            "description": None,
            "title": "Older Best",
            "url": None,
            "original_filename": None,
        }
        items.append(older_best)
        attached = [uuid4(), uuid4()]
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(local_storage, "list_metadata", return_value=[]),
            patch.object(ask_repository, "sources", return_value=nullcontext(items)) as sources,
        ):
            response = self.client.post(
                "/saved-items/passages",
                json={
                    "question": f"Where is the quiet {token} ridge compass?",
                    "category": "Field",
                    "attached_ids": [str(item_id) for item_id in attached],
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            matches = response.json()
            self.assertEqual(len(matches), 3)
            self.assertEqual(matches[0]["saved_item_id"], older_best["saved_item_id"])
            self.assertEqual(matches[0]["text"], "A quiet harbormap ridge compass.")
            sources.assert_called_once_with("Field", attached)

    def test_stopword_only_question_skips_repository(self):
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(local_storage, "list_metadata", return_value=[]),
            patch.object(ask_repository, "sources") as sources,
        ):
            response = self.client.post("/saved-items/passages", json={"question": "what and where"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), [])
            sources.assert_not_called()

    def test_rejects_null_byte_in_category(self):
        response = self.client.post(
            "/saved-items/passages",
            json={"question": "harbor map", "category": "bad\x00cat"},
        )
        self.assertEqual(response.status_code, 422)
