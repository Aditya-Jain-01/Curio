import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from backend.config import UPLOADS_PATH


def write_item(item_id: UUID, images: dict[str, bytes], metadata: dict | None) -> None:
    UPLOADS_PATH.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=UPLOADS_PATH) as staging:
        item_dir = Path(staging) / item_id.hex
        item_dir.mkdir()
        for name, data in images.items():
            (item_dir / name).write_bytes(data)
        if metadata is not None:
            (item_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        item_dir.rename(UPLOADS_PATH / item_id.hex)


def list_metadata() -> list[dict]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(UPLOADS_PATH.glob("*/metadata.json"))
    ]


def replace_capture_image(item_id: UUID, name: str, data: bytes) -> None:
    UPLOADS_PATH.mkdir(exist_ok=True)
    target = UPLOADS_PATH / item_id.hex
    target.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=UPLOADS_PATH) as staging:
        image = Path(staging) / name
        image.write_bytes(data)
        image.replace(target / name)


def get_metadata(item_id: UUID) -> dict | None:
    path = UPLOADS_PATH / item_id.hex / "metadata.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def get_image_path(storage_key: str) -> Path | None:
    image_path = (UPLOADS_PATH / storage_key).resolve()
    if image_path.is_relative_to(UPLOADS_PATH.resolve()) and image_path.is_file():
        return image_path
    return None


def read_image(path: Path) -> bytes:
    return path.read_bytes()
