"""Peer API — chunk blob transfer.

Nodes call PUT to push a chunk, GET to pull one.
No user auth needed — requests arrive only over the WireGuard overlay.
"""

import hashlib

from fastapi import APIRouter, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Depends

from database.models import Chunk, ChunkPlacement, PlacementStatus
from database.session import get_session
from storage import chunk_store
from config import settings
from datetime import datetime

router = APIRouter(tags=["peer-chunks"])


@router.put("/chunks/{chunk_id}", status_code=200)
async def receive_chunk(
    chunk_id: str,
    request: Request,
    x_node_id: str = Header(...),
    x_chunk_hash: str = Header(...),
    session: AsyncSession = Depends(get_session),
):
    data = await request.body()

    actual_hash = hashlib.sha256(data).hexdigest()
    if actual_hash != x_chunk_hash:
        raise HTTPException(status_code=400, detail="Chunk hash mismatch")

    await chunk_store.write_chunk(chunk_id, data)

    # Update or create placement row to confirmed.
    result = await session.execute(
        select(ChunkPlacement).where(
            ChunkPlacement.chunk_id == chunk_id,
            ChunkPlacement.node_id == settings.node_id,
        )
    )
    placement = result.scalar_one_or_none()
    now = datetime.utcnow()
    if placement:
        placement.status = PlacementStatus.confirmed
        placement.verified_at = now
        placement.updated_at = now
    else:
        session.add(
            ChunkPlacement(
                chunk_id=chunk_id,
                node_id=settings.node_id,
                status=PlacementStatus.confirmed,
                placed_at=now,
                verified_at=now,
                updated_at=now,
            )
        )
    await session.commit()
    return {"chunk_id": chunk_id, "chunk_hash": actual_hash}


@router.get("/chunks/{chunk_id}")
async def serve_chunk(chunk_id: str):
    if not chunk_store.chunk_exists(chunk_id):
        raise HTTPException(status_code=404, detail="Chunk not found")
    data = await chunk_store.read_chunk(chunk_id)
    return Response(content=data, media_type="application/octet-stream")
