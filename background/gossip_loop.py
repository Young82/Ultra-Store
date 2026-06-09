"""Periodic gossip heartbeat loop.

Every gossip_interval_seconds this node broadcasts its current IP and timestamp
to all known peers. Peers update last_seen_at to detect offline nodes.
"""

import asyncio
import logging
from datetime import datetime

from sqlalchemy import select

import peer_client
from config import settings
from database.models import Node, NodeStatus
from database.session import AsyncSessionLocal

logger = logging.getLogger(__name__)


async def gossip_loop() -> None:
    while True:
        await asyncio.sleep(settings.gossip_interval_seconds)
        try:
            await _send_heartbeats()
        except Exception:
            logger.exception("Gossip loop error")


async def _send_heartbeats() -> None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Node).where(
                Node.status == NodeStatus.active,
                Node.node_id != settings.node_id,
            )
        )
        peers = result.scalars().all()

    if not peers:
        return

    payload = {
        "node_id": settings.node_id,
        "wg_private_ip": settings.wg_private_ip,
        "timestamp": datetime.utcnow().isoformat(),
    }
    await asyncio.gather(
        *[peer_client.send_heartbeat(nd.wg_private_ip, payload) for nd in peers],
        return_exceptions=True,
    )
    logger.debug("Heartbeat sent to %d peers", len(peers))
