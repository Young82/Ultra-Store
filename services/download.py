"""Download orchestration.

Flow:
  1. Load the file record (k_value, m_value, encrypted_size).
  2. Collect all confirmed chunk placements and their nodes.
  3. Fetch any k available chunks (local first, then peers) concurrently.
  4. Erasure-decode back to the encrypted blob.
  5. Return the blob to the caller (API layer streams it to the client).
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import peer_client
import storage.chunk_store as chunk_store
from config import settings
from database.models import Chunk, ChunkPlacement, File, Node, PlacementStatus
from erasure.codec import decode


class NotEnoughShares(RuntimeError):
    pass


async def handle_download(
    file_id: str, user_id: str, session: AsyncSession
) -> bytes:
    """Return the encrypted blob for a file. Raises on missing/deleted files."""
    file_rec: File | None = await session.get(File, file_id)
    if not file_rec or file_rec.user_id != user_id or file_rec.deleted_at:
        raise FileNotFoundError(file_id)

    k = file_rec.k_value
    m = file_rec.m_value

    # Load chunks ordered by chunk_index.
    result = await session.execute(
        select(Chunk)
        .where(Chunk.file_id == file_id)
        .order_by(Chunk.chunk_index)
    )
    chunks = list(result.scalars().all())

    # Load confirmed placements with their node info.
    result = await session.execute(
        select(ChunkPlacement, Node)
        .join(Node, ChunkPlacement.node_id == Node.node_id)
        .where(
            ChunkPlacement.chunk_id.in_([c.chunk_id for c in chunks]),
            ChunkPlacement.status == PlacementStatus.confirmed,
        )
    )
    placement_map: dict[str, Node] = {
        pl.chunk_id: nd for pl, nd in result.all()
    }

    # Build fetch list — only chunks with confirmed placements.
    fetchable = [c for c in chunks if c.chunk_id in placement_map]

    async def _fetch(chunk: Chunk) -> bytes | None:
        node = placement_map[chunk.chunk_id]
        if node.node_id == settings.node_id:
            try:
                return await chunk_store.read_chunk(chunk.chunk_id)
            except OSError:
                return None
        return await peer_client.fetch_chunk(node.wg_private_ip, chunk.chunk_id)

    # Fetch all available concurrently, then take the first k successful ones.
    results = await asyncio.gather(*[_fetch(c) for c in fetchable], return_exceptions=True)

    available_shares: list[bytes] = []
    available_indices: list[int] = []
    for chunk, data in zip(fetchable, results):
        if isinstance(data, bytes) and data:
            available_shares.append(data)
            available_indices.append(chunk.chunk_index)
        if len(available_shares) >= k:
            break

    if len(available_shares) < k:
        raise NotEnoughShares(
            f"Need {k} shares, only {len(available_shares)} available for {file_id}"
        )

    return decode(
        available_shares, available_indices, k, m, file_rec.encrypted_size
    )
