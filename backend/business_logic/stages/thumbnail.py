from io import BytesIO

from PIL import Image, ImageOps

from backend.data_access import enrichment_repository, media_storage

from . import StageResult, original_bytes


_WIDTHS = {"sm": 360, "md": 900}


def render(data):
    with Image.open(BytesIO(data)) as source:
        dimensions = source.size
        image = ImageOps.exif_transpose(source).convert("RGBA")
    tiers = {}
    for tier, width in _WIDTHS.items():
        width = max(1, min(width, 4096 * image.width // image.height))
        height = min(4096, max(1, round(image.height * width / image.width)))
        resized = image.resize((width, height), Image.Resampling.LANCZOS)
        output = BytesIO()
        resized.save(output, "WEBP", quality=82)
        tiers[tier] = output.getvalue()
    return dimensions, tiers


def run(job):
    assets = enrichment_repository.stage_assets(job["saved_content_id"])
    results = [(asset, *render(original_bytes(asset))) for asset in assets]

    def persist(connection):
        for asset, (width, height), tiers in results:
            keys = {tier: f"derived/{asset['id']}/{tier}.webp" for tier in tiers}
            for tier, payload in tiers.items():
                media_storage.write_thumbnail(asset, keys[tier], payload)
            enrichment_repository.store_thumbnails(connection, asset["id"], width, height, keys)

    return StageResult({"assets": len(results), "tiers": list(_WIDTHS)}, persist)
