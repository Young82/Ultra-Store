"""Peer API — gossip heartbeat.

Nodes POST their current address and timestamp. Receiving nodes update
last_seen_at and can learn updated WireGuard IPs if they changed.
"""

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Node
from database.session import get_session

router = APIRouter(tags=["peer-gossip"])


class HeartbeatPayload(BaseModel):
    node_id: str
    wg_private_ip: str
    timestamp: str


@router.post("/gossip/heartbeat")
async def receive_heartbeat(
    body: HeartbeatPayload, session: AsyncSession = Depends(get_session)
):
    result = await session.execute(
        select(Node).where(Node.node_id == body.node_id)
    )
    node = result.scalar_one_or_none()
    if node:
        node.last_seen_at = datetime.utcnow()
        # Accept IP updates — WireGuard handles re-handshake automatically.
        node.wg_private_ip = body.wg_private_ip
        await session.commit()
    return {"ok": True}
