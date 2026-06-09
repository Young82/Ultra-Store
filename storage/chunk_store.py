import asyncio
import hashlib
from pathlib import Path

from storage.paths import chunk_path


async def write_chunk(chunk_id: str, data: bytes) -> str:
    """Write a chunk blob to disk. Returns its SHA-256 hex digest."""
    path = chunk_path(chunk_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, path.write_bytes, data)
    return hashlib.sha256(data).hexdigest()


async def read_chunk(chunk_id: str) -> bytes:
    path = chunk_path(chunk_id)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, path.read_bytes)


async def delete_chunk(chunk_id: str) -> None:
    path = chunk_path(chunk_id)
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _unlink_if_exists, path)


def chunk_exists(chunk_id: str) -> bool:
    return chunk_path(chunk_id).exists()


def _unlink_if_exists(path: Path) -> None:
    if path.exists():
        path.unlink()
