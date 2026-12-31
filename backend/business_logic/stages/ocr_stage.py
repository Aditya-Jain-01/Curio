from io import BytesIO

from PIL import Image

from backend.business_logic import ocr
from backend.data_access import database, enrichment_repository

from . import StageResult, original_bytes


def _recognize(asset):
    data = original_bytes(asset)
    if asset["mime_type"] == "image/gif":
        with Image.open(BytesIO(data)) as source:
            output = BytesIO()
            source.convert("RGB").save(output, "PNG")
        data = output.getvalue()
    return ocr.recognize(data)


def run(job):
    assets = enrichment_repository.stage_assets(job["saved_content_id"])
    results = [(asset["id"], _recognize(asset)) for asset in assets if asset["ocr_processed_at"] is None]

    def persist(connection):
        for asset_id, regions in results:
            database.record_ocr_evidence(connection, asset_id, regions)

    return StageResult({"source_kind": "ocr", "assets": len(assets)}, persist)
