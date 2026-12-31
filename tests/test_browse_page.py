from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.data_access import browse_repository, database, local_storage
from backend.main import app


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class BrowsePageTest(TestCase):
    def test_link_types_are_written_and_backfilled_using_the_same_rule(self):
        real, fragment = uuid4(), uuid4()
        real_url = "https://www.youtube.com/watch?v=example"
        fragment_url = "https://www.youtube.com/watch#t=30&v=example"
        with database.connect() as connection:
            database.insert_item(connection, real, None, kind="link", url=real_url)
            connection.execute("INSERT INTO curio.saved_content (id, kind, url) VALUES (%s, 'link', %s)", (fragment, fragment_url))
            database.backfill_link_media_types(connection)
            database.backfill_link_media_types(connection)
            rows = connection.execute("SELECT url, link_media_type FROM curio.saved_content WHERE id = ANY(%s)", ([real, fragment],)).fetchall()
        self.addCleanup(self._delete_items, [real, fragment])
        self.assertEqual({row["url"]: row["link_media_type"] for row in rows}, {real_url: "youtube_video", fragment_url: "link"})
        client = TestClient(app, client=("192.0.2.64", 1234))
        for kind, item, term in (("link", fragment, fragment_url), ("youtube_video", real, real_url)):
            page = client.get("/saved-items/page", params={"kind": kind, "q": term}).json()
            self.assertEqual([row["saved_item_id"] for row in page["items"]], [item.hex])
            self.assertEqual(page["items"][0]["media_type"], kind)
            other_kind = "link" if kind == "youtube_video" else "youtube_video"
            self.assertEqual(client.get("/saved-items/page", params={"kind": other_kind, "q": term}).json()["items"], [])

    def test_cursor_keeps_filters_and_stable_order_for_items_with_the_same_title(self):
        client = TestClient(app, client=("192.0.2.63", 1234))
        marker = uuid4().hex
        item_ids = sorted([uuid4(), uuid4(), uuid4()])
        with database.connect() as connection:
            for item_id in item_ids:
                database.insert_item(connection, item_id, marker, kind="link", url="https://www.youtube.com/shorts/clip",
                                     title=marker, category="Fixture collection", tags=["Field Notes"])
        self.addCleanup(self._delete_items, item_ids)
        params = {"q": marker, "category": "Fixture collection", "kind": "youtube_short",
                  "tag": " field   notes ", "sort": "title", "limit": 2}
        first = client.get("/saved-items/page", params=params)
        self.assertEqual(first.status_code, 200, first.text)
        first_page = first.json()
        self.assertEqual([entry["saved_item_id"] for entry in first_page["items"]], [item.hex for item in item_ids[:2]])
        second = client.get("/saved-items/page", params={**params, "after": first_page["next_cursor"]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual([entry["saved_item_id"] for entry in second.json()["items"]], [item_ids[2].hex])
        self.assertIsNone(second.json()["next_cursor"])
        self.assertEqual(client.get("/saved-items/page", params={**params, "sort": "oldest", "after": first_page["next_cursor"]}).status_code, 422)
        newest = client.get("/saved-items/page", params={**params, "sort": "newest"}).json()
        remainder = client.get("/saved-items/page", params={**params, "sort": "newest", "after": newest["next_cursor"]})
        self.assertEqual(remainder.status_code, 200, remainder.text)
        all_ids = {entry["saved_item_id"] for entry in newest["items"] + remainder.json()["items"]}
        self.assertEqual(all_ids, {item.hex for item in item_ids})
        facets = client.get("/saved-items/facets").json()
        self.assertIn("Fixture collection", facets["categories"])
        self.assertIn("Field Notes", facets["tags"])

    def _delete_items(self, ids):
        with database.connect() as connection:
            connection.execute("DELETE FROM curio.saved_content WHERE id = ANY(%s)", (ids,))


class BrowsePageOfflineTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.71", 1234))

    def test_metadata_only_graph_request_is_bounded_and_emits_cursor(self):
        rows = [
            {
                "saved_item_id": uuid4().hex,
                "original_filename": None,
                "note": f"Note {index}",
                "kind": "note",
                "tags": [],
                "key": f"2026-12-31T00:00:{index:02d}.000000",
            }
            for index in range(10)
        ]
        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(local_storage, "list_metadata", return_value=[]),
            patch.object(browse_repository, "list_page", return_value=rows) as list_page,
        ):
            first = self.client.get("/saved-items/page", params={"metadata_only": "true", "limit": 9})
            self.assertEqual(first.status_code, 200, first.text)
            payload = first.json()
            self.assertEqual(len(payload["items"]), 9)
            self.assertIsNotNone(payload["next_cursor"])
            self.assertEqual(list_page.call_args.kwargs["metadata_only"], True)
            self.assertEqual(list_page.call_args.kwargs["limit"], 10)

            mismatch = self.client.get(
                "/saved-items/page",
                params={"metadata_only": "false", "limit": 9, "after": payload["next_cursor"]},
            )
            self.assertEqual(mismatch.status_code, 422)
