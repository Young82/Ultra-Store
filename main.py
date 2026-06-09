"""Ultra-Store node server entrypoint.

Serves two sets of routes from a single FastAPI app:
  /api/*   — client-facing (upload, download, browse, auth)
  /peer/*  — node-to-node (chunk transfer, index sync, gossip, admin)

The /peer/* routes are not application-layer authenticated — WireGuard
provides network-layer authentication by only routing traffic from known peers.

Background tasks (gossip heartbeat, index reconciliation) run as asyncio tasks
started in the lifespan handler and run for the lifetime of the process.
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from api import auth, files, network
from background.gossip_loop import gossip_loop
from background.sync_loop import sync_loop
from config import settings
from database.session import init_db
from peer import admin, chunks, gossip, sync
from wireguard import manager as wg_manager
from database.models import Node, NodeStatus
from database.session import AsyncSessionLocal
from datetime import datetime

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup ---
    logger.info("Ultra-Store node starting (node_id=%s)", settings.node_id or "unset")

    if not settings.node_id:
        logger.warning(
            "node_id is not set. Run wireguard/keygen.py and add NODE_ID to .env"
        )

    if wg_manager.is_dev_mode():
        logger.warning("WireGuard not found — running in dev mode (no VPN)")

    await init_db()
    await _ensure_local_node()

    background_tasks = [
        asyncio.create_task(gossip_loop(), name="gossip"),
        asyncio.create_task(sync_loop(), name="index-sync"),
    ]
    logger.info("Background tasks started")

    yield

    # --- Shutdown ---
    for task in background_tasks:
        task.cancel()
    await asyncio.gather(*background_tasks, return_exceptions=True)
    logger.info("Ultra-Store node stopped")


async def _ensure_local_node() -> None:
    """Register this node in the nodes table on first run."""
    if not settings.node_id:
        return
    async with AsyncSessionLocal() as session:
        existing = await session.get(Node, settings.node_id)
        if not existing:
            session.add(
                Node(
                    node_id=settings.node_id,
                    user_id="__system__",  # placeholder until admin assigns owner
                    wg_private_ip=settings.wg_private_ip,
                    display_name=settings.display_name,
                    location_hint=settings.location_hint,
                    status=NodeStatus.active,
                    last_seen_at=datetime.utcnow(),
                    joined_at=datetime.utcnow(),
                    disk_allocated_bytes=settings.disk_allocated_bytes,
                )
            )
            await session.commit()
            logger.info("Local node registered: %s", settings.node_id)


app = FastAPI(
    title="Ultra-Store Node",
    description="Distributed peer-to-peer backup node API",
    version="0.1.0",
    lifespan=lifespan,
)

# Client-facing routes
app.include_router(auth.router, prefix="/api")
app.include_router(files.router, prefix="/api")
app.include_router(network.router, prefix="/api")

# Node-to-node routes (WireGuard-only)
app.include_router(chunks.router, prefix="/peer")
app.include_router(sync.router, prefix="/peer")
app.include_router(gossip.router, prefix="/peer")
app.include_router(admin.router, prefix="/peer")


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=settings.node_port,
        reload=False,
    )
