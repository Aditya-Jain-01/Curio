import json

from paddleocr import PaddleOCR

from backend.config import IMAGES_DIR

ocr = PaddleOCR(
    lang="en",
    device="cpu",
    enable_mkldnn=False,
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False,
)
results = ocr.predict(str(IMAGES_DIR / "image.png"))
texts = [
    text.strip()
    for result in results
    for text in result["rec_texts"]
]

title_evidence = [word for word in ("PURE", "INVENTION") if word in texts]
author_evidence = [text for text in texts if text.upper() == "MATT ALT"]

record = {
    "title": " ".join(title_evidence).title() if len(title_evidence) == 2 else None,
    "author": author_evidence[0].title() if author_evidence else None,
    "title_evidence": title_evidence,
    "author_evidence": author_evidence,
}

print(json.dumps(record, indent=2))
print("\n".join(texts))
