from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import get_current_user
from database.models import Node, NodeStatus, User
from database.session import get_session
from erasure.codec import compute_km

router = APIRouter(tags=["network"])

_ONLINE_THRESHOLD = timedelta(seconds=90)


@router.get("/network/status")
async def network_status(
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(Node).where(Node.status == NodeStatus.active)
    )
    nodes = result.scalars().all()
    n = len(nodes)
    k, m = compute_km(max(n, 1))
    threshold = datetime.utcnow() - _ONLINE_THRESHOLD
    online = sum(
        1 for nd in nodes if nd.last_seen_at and nd.last_seen_at >= threshold
    )
    return {"node_count": n, "online": online, "k": k, "m": m}


@router.get("/network/nodes")
async def list_nodes(
    _: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(Node).where(Node.status == NodeStatus.active)
    )
    nodes = result.scalars().all()
    threshold = datetime.utcnow() - _ONLINE_THRESHOLD
    return [
        {
            "node_id": nd.node_id,
            "display_name": nd.display_name,
            "location_hint": nd.location_hint,
            "wg_private_ip": nd.wg_private_ip,
            "status": nd.status.value,
            "online": bool(nd.last_seen_at and nd.last_seen_at >= threshold),
            "last_seen_at": nd.last_seen_at,
            "joined_at": nd.joined_at,
            "disk_allocated_bytes": nd.disk_allocated_bytes,
        }
        for nd in nodes
    ]
