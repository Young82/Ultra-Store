"""Peer API — admin-only network governance.

These endpoints are called by the admin node during join/kick flows.
All callers are already on the WireGuard overlay; no additional auth required
beyond being a known peer, which WireGuard provides at the network layer.
"""

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database.models import Node, NodeStatus
from database.session import get_session

router = APIRouter(tags=["peer-admin"])


class JoinApprovalPayload(BaseModel):
    node_id: str
    user_id: str
    wg_private_ip: str
    display_name: str
    location_hint: str = ""
    disk_allocated_bytes: int


class KickPayload(BaseModel):
    node_id: str


@router.post("/admin/join-approve")
async def apply_join_approval(
    body: JoinApprovalPayload, session: AsyncSession = Depends(get_session)
):
    """Integrate a newly approved node into the local nodes table."""
    existing = await session.get(Node, body.node_id)
    if existing:
        raise HTTPException(status_code=409, detail="Node already registered")

    session.add(
        Node(
            node_id=body.node_id,
            user_id=body.user_id,
            wg_private_ip=body.wg_private_ip,
            display_name=body.display_name,
            location_hint=body.location_hint,
            status=NodeStatus.active,
            joined_at=datetime.utcnow(),
            disk_allocated_bytes=body.disk_allocated_bytes,
        )
    )
    await session.commit()

    # Trigger rebalance in the background — imported here to avoid circular imports.
    from background.rebalance import run_join_rebalance
    asyncio.create_task(run_join_rebalance(body.node_id))

    return {"ok": True}


@router.post("/admin/kick")
async def apply_kick(
    body: KickPayload, session: AsyncSession = Depends(get_session)
):
    """Mark a node as leaving and trigger rebalance to move its chunks away."""
    node = await session.get(Node, body.node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    node.status = NodeStatus.leaving
    await session.commit()

    from background.rebalance import run_exit_rebalance
    asyncio.create_task(run_exit_rebalance(body.node_id))

    return {"ok": True}
