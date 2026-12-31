import os
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SOURCE_ROOT if (SOURCE_ROOT / "pyproject.toml").is_file() else Path.cwd()
LIBRARY_PATH = SOURCE_ROOT / "frontend" / "legacy"
IMAGES_DIR = PROJECT_ROOT / "images"
UPLOADS_PATH = Path(os.environ.get("CURIO_UPLOADS_DIR", PROJECT_ROOT / "uploads"))


def ai_setting(name: str, default: str = "") -> str:
    """Read an AI provider setting when the corresponding capability is requested."""
    return os.environ.get(name, "").strip() or default
