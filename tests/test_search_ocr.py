import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient

from backend.business_logic import saved_items
from backend.data_access import database, local_storage
from backend.main import app
from test_saved_item_sources import make_png


class SearchOCRTest(TestCase):
    def test_tag_filter_combines_exact_tags_with_ocr_and_other_filters(self):
        wanted_id, other_id, wrong_scope_id = (UUID(int=i).hex for i in range(1, 4))
        items = [
            {"saved_item_id": item_id, "original_filename": "board.png", "note": None,
             "images": [], "category": category, "tags": [tag]}
            for item_id, category, tag in (
                (wanted_id, "Field Notes", "Research Queue"),
                (other_id, "Field Notes", "Research Queue Archive"),
                (wrong_scope_id, "Reference", "research queue"),
            )
        ]
        region = {"id": UUID(int=4), "raw_text": "Petrified forest", "position": 0, "bounding_box": None}
        with (
            TestClient(app) as client,
            patch.object(local_storage, "list_metadata", return_value=[]),
            patch.object(database, "is_configured", return_value=True),
            patch.object(database, "list_items", return_value=items),
            patch.object(database, "search_item_ocr_evidence", return_value={item["saved_item_id"]: region for item in items}),
        ):
            params = {"q": "Petrified forest", "category": "Field Notes", "tag": " research   QUEUE "}
            response = client.get("/saved-items", params=params)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([item["saved_item_id"] for item in response.json()], [wanted_id])
            self.assertEqual(response.json()[0]["ocr_match"]["raw_text"], "Petrified forest")
            results = client.get("/saved-items", params={"tag": "research queue"}).json()
            self.assertEqual([item["saved_item_id"] for item in results], [wanted_id, wrong_scope_id])

    def test_local_capture_can_be_found_and_reopened_without_a_database(self):
        with (
            TemporaryDirectory(dir=Path.cwd()) as uploads,
            TestClient(app) as client,
            patch.dict(os.environ, {"CURIO_STORAGE_BUCKET": ""}),
            patch.object(database, "is_configured", return_value=False),
            patch.object(local_storage, "UPLOADS_PATH", Path(uploads)),
        ):
            png = make_png("blue")
            response = client.post("/saved-items", files={"image": ("board.png", png)}, data={
                "title": "Workshop board", "category": "Field Notes", "note": "Research themes",
            })
            self.assertEqual(response.status_code, 201, response.text)
            item_id = response.json()["saved_item_id"]
            listing = client.get("/saved-items", params={"q": "research themes", "category": "Field Notes"}).json()
            self.assertEqual([item["saved_item_id"] for item in listing], [item_id])
            self.assertEqual(client.get(f"/saved-items/{item_id}/images/0").content, png)
            self.assertEqual(client.get(f"/saved-items/{item_id}/text").json(), [])

    def test_search_returns_the_region_for_an_ocr_only_match(self):
        item_id = UUID(int=1).hex
        region = {"id": UUID(int=2), "raw_text": "Research themes", "position": 1,
                  "bounding_box": (12, 31, 140, 65)}
        item = {"saved_item_id": item_id, "title": "Workshop whiteboard",
                "original_filename": "board.png", "note": None, "images": [],
                "category": "Field Notes"}
        with (
            TestClient(app) as client,
            patch.object(local_storage, "list_metadata", return_value=[]),
            patch.object(database, "is_configured", return_value=True),
            patch.object(database, "list_items", return_value=[item]),
            patch.object(database, "search_item_ocr_evidence", return_value={item_id: region}) as search,
        ):
            response = client.get("/saved-items", params={"q": " research themes ", "category": "field notes"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()[0]["ocr_match"]["bounding_box"], [12, 31, 140, 65])
            self.assertEqual(response.json()[0]["ocr_match"]["position"], 1)
            self.assertEqual(client.get("/saved-items", params={"q": "research themes", "category": "Other"}).json(), [])
            search.assert_called_with("research themes")

    def test_viewer_endpoint_returns_grounded_text_and_handles_missing_items(self):
        item_id = UUID(int=1)
        rows = [{"id": UUID(int=2), "raw_text": "Research themes", "position": 0, "bounding_box": None}]
        with (
            TestClient(app) as client,
            patch.object(saved_items, "get_item", side_effect=[{"saved_item_id": item_id.hex}, None]),
            patch.object(database, "is_configured", return_value=True),
            patch.object(database, "list_item_ocr_evidence", return_value=rows),
        ):
            response = client.get(f"/saved-items/{item_id}/text")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()[0]["raw_text"], "Research themes")
            self.assertEqual(client.get(f"/saved-items/{UUID(int=3)}/text").status_code, 404)
