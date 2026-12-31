from collections.abc import Callable
from dataclasses import dataclass

from backend.data_access import media_storage


@dataclass(frozen=True)
class StageResult:
    provenance: dict
    persist: Callable | None = None
    error_code: str | None = None


def original_bytes(asset):
    data = media_storage.read(asset)
    if data is None:
        raise FileNotFoundError("Original image is unavailable")
    return data
