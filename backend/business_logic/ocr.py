from functools import cache
from pathlib import Path
from threading import Lock
from uuid import UUID

from backend.business_logic import image_safety, saved_items
from backend.data_access import database, local_storage


_prediction_lock = Lock()


class SavedImageNotFoundError(ValueError):
    pass


class InvalidImageError(ValueError):
    pass


@cache
def _get_reader():
    from paddleocr import PaddleOCR

    return PaddleOCR(
        lang="en",
        device="cpu",
        enable_mkldnn=False,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )


def recognize(data: bytes) -> list[tuple[str, tuple[int, int, int, int]]]:
    import cv2
    import numpy as np

    try:
        image_safety.check_header(data)
    except ValueError as error:
        raise InvalidImageError(str(error)) from error
    regions = []
    # Bound decoded images and predictor use to one request at a time.
    with _prediction_lock:
        pixels = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if pixels is None:
            raise InvalidImageError("Could not decode the saved image")
        for result in _get_reader().predict(pixels):
            for text, box in zip(result["rec_texts"], result["rec_boxes"], strict=True):
                if text.strip():
                    left, top, right, bottom = map(int, box)
                    regions.append((text, (left, top, right, bottom)))
    return regions


def process_image(saved_item_id: UUID, position: int) -> int | None:
    asset = database.get_asset_for_ocr(saved_item_id, position)
    if asset is None:
        raise SavedImageNotFoundError("No database-backed image at that saved-item ID and position")
    if asset["ocr_processed_at"] is not None:
        return None

    image = saved_items.get_image(saved_item_id, position)
    if image is None:
        raise FileNotFoundError("The original image could not be found")
    data = local_storage.read_image(image) if isinstance(image, Path) else image
    regions = recognize(data)
    return len(regions) if database.store_ocr_evidence(asset["id"], regions) else None
