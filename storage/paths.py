from pathlib import Path
from config import settings


def chunk_path(chunk_id: str) -> Path:
    """Two-level directory sharding to avoid huge flat directories."""
    base = Path(settings.chunk_storage_dir)
    return base / chunk_id[:2] / chunk_id
