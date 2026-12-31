from io import BytesIO

from PIL import Image, ImageOps

from backend.data_access import enrichment_repository

from . import StageResult, original_bytes


def inspect(data):
    with Image.open(BytesIO(data)) as source:
        with ImageOps.exif_transpose(source) as oriented:
            sample = oriented.resize((64, 64), Image.Resampling.LANCZOS).convert("RGB")
    quantized = sample.quantize(colors=5, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette()
    colors = [
        {"rgb": palette[index * 3:index * 3 + 3], "score": count / (64 * 64)}
        for count, index in sorted(quantized.getcolors(), reverse=True)
    ]
    with sample.convert("L").resize((9, 8), Image.Resampling.LANCZOS) as gray:
        phash = 0
        for y in range(8):
            for x in range(8):
                phash = (phash << 1) | (gray.getpixel((x, y)) > gray.getpixel((x + 1, y)))
    return colors, f"{phash:016x}"


def run(job):
    assets = enrichment_repository.stage_assets(job["saved_content_id"])
    results = [(asset["id"], *inspect(original_bytes(asset))) for asset in assets]

    def persist(connection):
        for asset_id, colors, phash in results:
            enrichment_repository.store_visual_metadata(connection, asset_id, colors, phash)

    return StageResult({"assets": len(results), "hash_method": "dhash"}, persist)
