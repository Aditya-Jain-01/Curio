import json
from contextlib import asynccontextmanager
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, SpooledTemporaryFile, TemporaryDirectory
from uuid import UUID

from anyio import to_thread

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


@asynccontextmanager
async def buffer_reserved_upload(chunks, expected_bytes: int):
    remaining = expected_bytes
    with SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b") as body:
        async for chunk in chunks:
            remaining -= len(chunk)
            if remaining < 0:
                raise BufferError("Upload exceeds the reserved size")
            await to_thread.run_sync(body.write, chunk)
        if remaining:
            raise ValueError("Upload size differs from the reservation")
        await to_thread.run_sync(body.seek, 0)
        yield body


def store_reserved_upload(storage_key: str, source, expected_bytes: int, expected_sha256: str | None) -> str:
    """Write a complete upload under the caller's reservation lock."""
    root = UPLOADS_PATH.resolve()
    target = (root / storage_key).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Invalid storage key")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        pending = Path(staging) / target.name
        total = 0
        digest = sha256()
        with pending.open("wb") as output:
            while chunk := source.read(min(1024 * 1024, expected_bytes - total + 1)):
                total += len(chunk)
                if total > expected_bytes:
                    raise ValueError("Upload size differs from the reservation")
                digest.update(chunk)
                output.write(chunk)
        if total != expected_bytes:
            raise ValueError("Upload size differs from the reservation")
        uploaded_hash = digest.hexdigest()
        if expected_sha256 and uploaded_hash != expected_sha256:
            raise ValueError("Upload SHA-256 differs from the reservation")
        if target.is_file():
            with target.open("rb") as existing:
                if file_digest(existing, "sha256").hexdigest() != uploaded_hash:
                    raise ValueError("This reservation already contains different bytes")
        else:
            pending.replace(target)
        return uploaded_hash


def open_image(path: Path):
    return path.open("rb")


def _object_path(key: str) -> Path:
    root = UPLOADS_PATH.resolve()
    target = (root / key).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Invalid storage key")
    return target


def write_object(key: str, data: bytes) -> None:
    target = _object_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as pending:
        staging = Path(pending.name)
    try:
        staging.write_bytes(data)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


def delete_object(key: str) -> None:
    _object_path(key).unlink(missing_ok=True)
