"""Upload orchestration.

Flow:
  1. Compute k/m from active node count.
  2. Erasure-encode the encrypted blob into k+m shares.
  3. Assign each share to a node (sorted deterministically by node_id).
  4. Write the local share to disk and create confirmed placements.
  5. Push remaining shares to peer nodes concurrently.
  6. Write DB records (File, Chunks, ChunkPlacements).
  7. Broadcast the index entry to all peers (best-effort, non-blocking).
"""

import asyncio
import hashlib
import uuid
from datetime import datetime

from sqlalchemy import select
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
from erasure.codec import compute_km, encode


async def _active_nodes(session: AsyncSession) -> list[Node]:
    result = await session.execute(
        select(Node)
        .where(Node.status == NodeStatus.active)
        .order_by(Node.node_id)  # deterministic assignment order
    )
    return list(result.scalars().all())


async def handle_upload(
    encrypted_blob: bytes,
    filename: str,
    file_path: str,
    mime_type: str | None,
    size_bytes: int,
    content_hash: str,
    modified_at: datetime,
    user_id: str,
    session: AsyncSession,
) -> str:
    """Encode, distribute, and record a file. Returns the new file_id."""
    nodes = await _active_nodes(session)
    n = max(len(nodes), 1)
    k, m = compute_km(n)

    shares = encode(encrypted_blob, k, m)
    file_id = str(uuid.uuid4())
    now = datetime.utcnow()

    # --- File record ---
    file_rec = File(
        file_id=file_id,
        user_id=user_id,
        filename=filename,
        file_path=file_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
        encrypted_size=len(encrypted_blob),
        content_hash=content_hash,
        created_at=now,
        modified_at=modified_at,
        k_value=k,
        m_value=m,
        version=1,
        updated_at=now,
    )
    session.add(file_rec)

    # --- Chunk records ---
    chunk_recs: list[Chunk] = []
    for i, share in enumerate(shares):
        chunk_recs.append(
            Chunk(
                chunk_id=str(uuid.uuid4()),
                file_id=file_id,
                chunk_index=i,
                is_parity=i >= k,
                size_bytes=len(share),
                chunk_hash=hashlib.sha256(share).hexdigest(),
                updated_at=now,
            )
        )
    for cr in chunk_recs:
        session.add(cr)
    await session.flush()  # get chunk_ids into DB before placements

    # --- Assign shares to nodes (wrap if more shares than nodes) ---
    node_for_share: list[Node | None] = [
        nodes[i % len(nodes)] if nodes else None for i in range(k + m)
    ]

    local_items: list[tuple[Chunk, bytes]] = []
    peer_items: list[tuple[Chunk, Node, bytes]] = []

    for cr, node, share in zip(chunk_recs, node_for_share, shares):
        if node is None or node.node_id == settings.node_id:
            local_items.append((cr, share))
        else:
            peer_items.append((cr, node, share))

    # Write local shares synchronously.
    for cr, share in local_items:
        await chunk_store.write_chunk(cr.chunk_id, share)
        session.add(
            ChunkPlacement(
                chunk_id=cr.chunk_id,
                node_id=settings.node_id,
                status=PlacementStatus.confirmed,
                placed_at=now,
                verified_at=now,
                updated_at=now,
            )
        )

    # Push peer shares concurrently.
    async def _push(cr: Chunk, node: Node, share: bytes) -> None:
        ok = await peer_client.send_chunk(
            node.wg_private_ip,
            cr.chunk_id,
            share,
            {
                "X-Node-Id": settings.node_id,
                "X-Chunk-Hash": cr.chunk_hash,
                "X-File-Id": file_id,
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
                verified_at=now if ok else None,
                updated_at=now,
            )
        )

    await asyncio.gather(*[_push(cr, nd, sh) for cr, nd, sh in peer_items])
    await session.commit()

    # Broadcast index entry to peers (fire-and-forget).
    asyncio.create_task(_broadcast(file_rec, nodes))

    return file_id


async def _broadcast(file_rec: File, nodes: list[Node]) -> None:
    payload = {
        "type": "file",
        "record": {
            "file_id": file_rec.file_id,
            "user_id": file_rec.user_id,
            "filename": file_rec.filename,
            "file_path": file_rec.file_path,
            "mime_type": file_rec.mime_type,
            "size_bytes": file_rec.size_bytes,
            "encrypted_size": file_rec.encrypted_size,
            "content_hash": file_rec.content_hash,
            "created_at": file_rec.created_at.isoformat(),
            "modified_at": file_rec.modified_at.isoformat(),
            "deleted_at": None,
            "k_value": file_rec.k_value,
            "m_value": file_rec.m_value,
            "version": file_rec.version,
            "updated_at": file_rec.updated_at.isoformat(),
        },
    }
    await asyncio.gather(
        *[
            peer_client.broadcast_index_entry(nd.wg_private_ip, payload)
            for nd in nodes
            if nd.node_id != settings.node_id
        ],
        return_exceptions=True,
    )
