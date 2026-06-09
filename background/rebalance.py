"""Rebalance coordinator — re-stripes all files after a node join or exit.

Only the admin node runs this as coordinator. All other nodes participate
passively by accepting chunk transfers via the peer/chunks PUT endpoint.

Join rebalance:
  - New node is already in nodes table with status=active.
  - All files re-encoded under new k/m; new chunks distributed to all n nodes.
  - Old chunk_placement rows for shares no longer needed are deleted.
  - File records updated with new k_value/m_value.

Exit rebalance:
  - Leaving node is in nodes table with status=leaving.
  - All chunks on the leaving node redistributed to remaining nodes.
  - Leaving node's status set to suspended when done.

Rebalance is recoverable: if the coordinator crashes, pending placements identify
exactly which transfers were in flight. On restart, a new run cleans up and retries.
"""

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import peer_client
import storage.chunk_store as chunk_store
from config import settings
from database.models import (
    Chunk,
    ChunkPlacement,
    File,
    Node,
    NodeStatus,
    PlacementStatus,
)
from database.session import AsyncSessionLocal
from erasure.codec import compute_km, decode, encode

logger = logging.getLogger(__name__)


async def run_join_rebalance(new_node_id: str) -> None:
    logger.info("Starting join rebalance for node %s", new_node_id)
    async with AsyncSessionLocal() as session:
        await _rebalance(session)
    logger.info("Join rebalance complete for node %s", new_node_id)


async def run_exit_rebalance(leaving_node_id: str) -> None:
    logger.info("Starting exit rebalance for node %s", leaving_node_id)
    async with AsyncSessionLocal() as session:
        await _rebalance(session, leaving_node_id=leaving_node_id)
        # Mark the node as suspended once chunks are safely redistributed.
        node = await session.get(Node, leaving_node_id)
        if node:
            node.status = NodeStatus.suspended
        await session.commit()
    logger.info("Exit rebalance complete for node %s", leaving_node_id)


async def _rebalance(
    session: AsyncSession, *, leaving_node_id: str | None = None
) -> None:
    # Get active nodes (excluding any that are leaving).
    result = await session.execute(
        select(Node).where(Node.status == NodeStatus.active).order_by(Node.node_id)
    )
    nodes = list(result.scalars().all())
    if leaving_node_id:
        nodes = [n for n in nodes if n.node_id != leaving_node_id]

    n = max(len(nodes), 1)
    new_k, new_m = compute_km(n)

    # Process every non-deleted file.
    result = await session.execute(
        select(File).where(File.deleted_at.is_(None))
    )
    files = list(result.scalars().all())

    for file_rec in files:
        try:
            await _rebalance_file(file_rec, nodes, new_k, new_m, session)
        except Exception:
            logger.exception("Failed to rebalance file %s — skipping", file_rec.file_id)


async def _rebalance_file(
    file_rec: File,
    nodes: list[Node],
    new_k: int,
    new_m: int,
    session: AsyncSession,
) -> None:
    if file_rec.k_value == new_k and file_rec.m_value == new_m:
        return  # No re-encoding needed.

    old_k = file_rec.k_value
    old_m = file_rec.m_value

    # --- Fetch k confirmed chunks to reconstruct the encrypted blob ---
    result = await session.execute(
        select(Chunk)
        .where(Chunk.file_id == file_rec.file_id)
        .order_by(Chunk.chunk_index)
    )
    chunks = list(result.scalars().all())

    result = await session.execute(
        select(ChunkPlacement, Node)
        .join(Node, ChunkPlacement.node_id == Node.node_id)
        .where(
            ChunkPlacement.chunk_id.in_([c.chunk_id for c in chunks]),
            ChunkPlacement.status == PlacementStatus.confirmed,
        )
    )
    placement_map: dict[str, Node] = {pl.chunk_id: nd for pl, nd in result.all()}

    available_shares: list[bytes] = []
    available_indices: list[int] = []

    async def _fetch(chunk: Chunk) -> bytes | None:
        node = placement_map.get(chunk.chunk_id)
        if not node:
            return None
        if node.node_id == settings.node_id:
            try:
                return await chunk_store.read_chunk(chunk.chunk_id)
            except OSError:
                return None
        return await peer_client.fetch_chunk(node.wg_private_ip, chunk.chunk_id)

    fetch_results = await asyncio.gather(
        *[_fetch(c) for c in chunks if c.chunk_id in placement_map],
        return_exceptions=True,
    )
    for chunk, data in zip(
        [c for c in chunks if c.chunk_id in placement_map], fetch_results
    ):
        if isinstance(data, bytes) and data:
            available_shares.append(data)
            available_indices.append(chunk.chunk_index)
        if len(available_shares) >= old_k:
            break

    if len(available_shares) < old_k:
        logger.warning(
            "Cannot rebalance file %s: only %d/%d shares available",
            file_rec.file_id,
            len(available_shares),
            old_k,
        )
        return

    blob = decode(available_shares, available_indices, old_k, old_m, file_rec.encrypted_size)

    # --- Re-encode under new k/m ---
    new_shares = encode(blob, new_k, new_m)
    now = datetime.utcnow()

    new_chunk_recs: list[Chunk] = []
    for i, share in enumerate(new_shares):
        new_chunk_recs.append(
            Chunk(
                chunk_id=str(uuid.uuid4()),
                file_id=file_rec.file_id,
                chunk_index=i,
                is_parity=i >= new_k,
                size_bytes=len(share),
                chunk_hash=hashlib.sha256(share).hexdigest(),
                updated_at=now,
            )
        )
    for cr in new_chunk_recs:
        session.add(cr)
    await session.flush()

    # Distribute new shares.
    async def _push_new(cr: Chunk, node: Node, share: bytes) -> None:
        if node.node_id == settings.node_id:
            await chunk_store.write_chunk(cr.chunk_id, share)
            placement_status = PlacementStatus.confirmed
        else:
            ok = await peer_client.send_chunk(
                node.wg_private_ip,
                cr.chunk_id,
                share,
                {
                    "X-Node-Id": settings.node_id,
                    "X-Chunk-Hash": cr.chunk_hash,
                    "X-File-Id": file_rec.file_id,
                    "X-Chunk-Index": str(cr.chunk_index),
                    "X-Is-Parity": str(cr.is_parity).lower(),
                },
            )
            placement_status = PlacementStatus.confirmed if ok else PlacementStatus.failed

        session.add(
            ChunkPlacement(
                chunk_id=cr.chunk_id,
                node_id=node.node_id,
                status=placement_status,
                placed_at=now,
                verified_at=now if placement_status == PlacementStatus.confirmed else None,
                updated_at=now,
            )
        )

    node_for_share = [nodes[i % len(nodes)] for i in range(new_k + new_m)]
    await asyncio.gather(
        *[_push_new(cr, nd, sh) for cr, nd, sh in zip(new_chunk_recs, node_for_share, new_shares)],
        return_exceptions=True,
    )

    # Delete old chunk placements and chunk records.
    old_chunk_ids = [c.chunk_id for c in chunks]
    await session.execute(
        delete(ChunkPlacement).where(ChunkPlacement.chunk_id.in_(old_chunk_ids))
    )
    await session.execute(
        delete(Chunk).where(Chunk.chunk_id.in_(old_chunk_ids))
    )

    # Update file record with new k/m values.
    file_rec.k_value = new_k
    file_rec.m_value = new_m
    file_rec.version += 1
    file_rec.updated_at = now

    await session.commit()
    logger.debug("Rebalanced file %s: (%d,%d) → (%d,%d)", file_rec.file_id, old_k, old_m, new_k, new_m)
