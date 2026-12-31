from backend.business_logic.ai_providers import get_vision_provider
from backend.config import ai_setting
from backend.data_access import enrichment_repository, media_storage

from . import StageResult, original_bytes


def run(job):
    if not ai_setting("CURIO_VISION_PROVIDER"):
        return StageResult({"source_kind": "vision_caption", "skipped": "provider_unconfigured"})
    provider = get_vision_provider()
    assets = enrichment_repository.stage_assets(job["saved_content_id"])
    results = []
    for asset in assets:
        medium = (asset["thumbnails"] or {}).get("md")
        data = media_storage.read(asset, medium) if medium else None
        source = "md" if data is not None else "original"
        if data is None:
            data = original_bytes(asset)
        mime_type = "image/webp" if source == "md" else (asset["mime_type"] or "image/png")
        result = provider.caption(data, mime_type)
        caption = result["caption"].replace("\x00", "").strip()[:8000]
        keywords = [value.replace("\x00", "").strip()[:120] for value in result["keywords"][:32]]
        if caption:
            results.append((asset["id"], caption, [value for value in keywords if value], source))

    def persist(connection):
        for asset_id, caption, keywords, _ in results:
            enrichment_repository.store_vision_caption(connection, asset_id, caption, keywords)

    return StageResult({
        "source_kind": "vision_caption",
        "sources": [{"asset_id": str(asset_id), "tier": source} for asset_id, _, _, source in results],
    }, persist)
