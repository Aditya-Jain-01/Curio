import argparse
import sys
from pathlib import Path

from backend.config import IMAGES_DIR


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PaddleOCR on a folder of screenshots.")
    parser.add_argument("folder", nargs="?", type=Path, default=IMAGES_DIR)
    args = parser.parse_args()

    if not args.folder.is_dir():
        parser.error(f"Screenshot folder does not exist: {args.folder}")

    images = sorted(
        path for path in args.folder.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    if not images:
        parser.error(f"No supported images in {args.folder}")

    from paddleocr import PaddleOCR

    ocr = PaddleOCR(
        lang="en",
        device="cpu",
        enable_mkldnn=False,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
    )

    failures = 0
    for image in images:
        print(f"\n=== {image.name} ===", flush=True)
        try:
            results = ocr.predict(str(image))
        except Exception as error:
            print(f"OCR failed: {error}", file=sys.stderr)
            failures += 1
            continue

        region_count = 0
        for result in results:
            for text, score, box in zip(
                result["rec_texts"], result["rec_scores"], result["rec_boxes"], strict=True
            ):
                print(f"{score:6.1%}  {text}  {box.tolist()}")
                region_count += 1
        print(f"Text regions: {region_count}")

    print(f"\nProcessed {len(images) - failures}/{len(images)} images.")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
