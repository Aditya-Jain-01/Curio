import io
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from time import sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from backend.business_logic import image_safety, ocr


class OCRConcurrencyTest(TestCase):
    def test_ocr_rejects_oversized_image_before_pixel_decode(self):
        png = io.BytesIO()
        Image.new("RGB", (4, 4)).save(png, "PNG")
        with patch.object(image_safety, "MAX_IMAGE_PIXELS", 8), patch("cv2.imdecode") as decode:
            with self.assertRaisesRegex(ocr.InvalidImageError, "pixel limit"):
                ocr.recognize(png.getvalue())
        decode.assert_not_called()

    def test_parallel_calls_reuse_one_reader_without_overlapping_predictions(self):
        ocr._get_reader.cache_clear()
        self.addCleanup(ocr._get_reader.cache_clear)
        png = io.BytesIO()
        Image.new("RGB", (2, 2)).save(png, "PNG")
        ready = Barrier(4)
        predicting = Lock()
        readers = []

        class Reader:
            def __init__(self, **options):
                readers.append(self)

            def predict(self, pixels):
                if not predicting.acquire(blocking=False):
                    raise AssertionError("predictions overlapped")
                try:
                    sleep(0.02)
                    yield {"rec_texts": ["by Ada Lovelace"], "rec_boxes": [[0, 0, 2, 2]]}
                finally:
                    predicting.release()

        def recognize(_):
            ready.wait(timeout=5)
            return ocr.recognize(png.getvalue())

        with patch.dict(sys.modules, {"paddleocr": SimpleNamespace(PaddleOCR=Reader)}):
            with ThreadPoolExecutor(max_workers=4) as executor:
                results = list(executor.map(recognize, range(4)))

        self.assertEqual(len(readers), 1)
        self.assertEqual(results, [[("by Ada Lovelace", (0, 0, 2, 2))]] * 4)
