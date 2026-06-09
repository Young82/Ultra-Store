"""Periodic index checksum reconciliation loop.

Once per sync_interval_seconds, pick a random peer and compare index checksums.
If they differ, pull the records the peer has that this node is missing or
has an older version of, and apply them using the same conflict-resolution rules
as the broadcast path.
"""

import asyncio
import logging
import random
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import peer_client
from config import settings
from database.models import File, Node, NodeStatus
from database.session import AsyncSessionLocal
from peer.sync import _apply_file_record

logger = logging.getLogger(__name__)


async def sync_loop() -> None:
    while True:
        await asyncio.sleep(settings.sync_interval_seconds)
        try:
            await _reconcile()
        except Exception:
            logger.exception("Sync loop error")


async def _reconcile() -> None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Node).where(
                Node.status == NodeStatus.active,
                Node.node_id != settings.node_id,
            )
        )
        peers = list(result.scalars().all())

    if not peers:
        return

    peer = random.choice(peers)

    # Step 1 — compare checksums.
    remote_checksum = await peer_client.fetch_checksum(peer.wg_private_ip)
    if remote_checksum is None:
        logger.warning("Could not fetch checksum from %s", peer.node_id)
        return

    async with AsyncSessionLocal() as session:
        local_checksum_resp = await _local_checksum(session)
        if local_checksum_resp == remote_checksum:
            logger.debug("Index in sync with %s", peer.node_id)
            return

    # Step 2 — checksums differ: pull all records from the beginning of time.
    # Using epoch as the watermark fetches everything; the apply logic discards
    # anything we already have at a higher version.
    data = await peer_client.fetch_catchup(peer.wg_private_ip, "1970-01-01T00:00:00")
    if not data:
        return

    async with AsyncSessionLocal() as session:
        for file_record in data.get("files", []):
            await _apply_file_record(file_record, session)
        await session.commit()

    logger.info("Reconciled index with %s", peer.node_id)


async def _local_checksum(session: AsyncSession) -> str:
    import hashlib
    import json

    result = await session.execute(
        select(File.file_id, File.version).order_by(File.file_id)
    )
    rows = result.all()
    return hashlib.sha256(
        json.dumps([(r.file_id, r.version) for r in rows]).encode()
    ).hexdigest()
