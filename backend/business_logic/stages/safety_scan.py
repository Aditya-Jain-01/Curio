from io import BytesIO

from PIL import Image

from backend.business_logic import image_safety
from backend.data_access import enrichment_repository

from . import StageResult, original_bytes


_MIME_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}


def _matches_magic(data, image_format):
    match image_format:
        case "PNG":
            return data.startswith(b"\x89PNG\r\n\x1a\n")
        case "JPEG":
            return data.startswith(b"\xff\xd8\xff")
        case "GIF":
            return data.startswith((b"GIF87a", b"GIF89a"))
        case "WEBP":
            return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
        case _:
            return False


def is_safe_image(data, mime_type):
    try:
        with Image.open(BytesIO(data), formats=tuple(_MIME_TYPES)) as image:
            if not _matches_magic(data, image.format) or (mime_type and mime_type != _MIME_TYPES[image.format]):
                return False
            image_safety.check_dimensions(image)
            image.verify()
        with Image.open(BytesIO(data), formats=tuple(_MIME_TYPES)) as image:
            frame_pixels = 0
            for index in range(image_safety.MAX_FRAMES + 1):
                try:
                    image.seek(index)
                except EOFError:
                    return index > 0
                frame_pixels += image_safety.check_dimensions(image)
                if index == image_safety.MAX_FRAMES or frame_pixels > image_safety.MAX_FRAME_PIXELS:
                    return False
                image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, SyntaxError, ValueError):
        return False


def run(job):
    assets = enrichment_repository.stage_assets(job["saved_content_id"])
    if not assets:
        return StageResult({"assets": 0}, error_code="missing_asset")

    rejected = [asset["id"] for asset in assets if not is_safe_image(original_bytes(asset), asset["mime_type"])]
    if rejected:
        return StageResult(
            {"assets": len(assets), "rejected_assets": len(rejected)},
            lambda connection: enrichment_repository.mark_assets_infected(connection, rejected),
            error_code="unsafe_image",
        )
    return StageResult({"assets": len(assets)})
