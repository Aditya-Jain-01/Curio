import os
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = SOURCE_ROOT if (SOURCE_ROOT / "pyproject.toml").is_file() else Path.cwd()
FIXTURES_DIR = PROJECT_ROOT / "fixtures"
IMAGES_DIR = PROJECT_ROOT / "images"
UPLOADS_PATH = Path(os.environ.get("CURIO_UPLOADS_DIR", PROJECT_ROOT / "uploads"))
