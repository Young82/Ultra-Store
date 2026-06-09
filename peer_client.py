"""Async HTTP client for all outbound node-to-node calls.

All calls target /peer/* endpoints on peer nodes via their stable WireGuard IPs.
Returns None / False on any network error so callers can treat failures gracefully.
"""

import httpx

from config import settings

_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def _url(wg_ip: str, path: str) -> str:
    return f"http://{wg_ip}:{settings.node_port}{path}"


async def send_chunk(
    wg_ip: str, chunk_id: str, data: bytes, meta: dict[str, str]
) -> bool:
    """Push a chunk blob to a peer node. Returns True on success."""
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.put(
                _url(wg_ip, f"/peer/chunks/{chunk_id}"),
                content=data,
                headers={"Content-Type": "application/octet-stream", **meta},
            )
            return r.status_code == 200
        except httpx.RequestError:
            return False


async def fetch_chunk(wg_ip: str, chunk_id: str) -> bytes | None:
    """Pull a chunk blob from a peer node."""
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.get(_url(wg_ip, f"/peer/chunks/{chunk_id}"))
            return r.content if r.status_code == 200 else None
        except httpx.RequestError:
            return None


async def broadcast_index_entry(wg_ip: str, payload: dict) -> bool:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.post(_url(wg_ip, "/peer/sync/broadcast"), json=payload)
            return r.status_code == 200
        except httpx.RequestError:
            return False


async def fetch_catchup(wg_ip: str, since: str) -> dict | None:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.get(
                _url(wg_ip, "/peer/sync/catchup"), params={"since": since}
            )
            return r.json() if r.status_code == 200 else None
        except httpx.RequestError:
            return None


async def fetch_checksum(wg_ip: str) -> str | None:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.get(_url(wg_ip, "/peer/sync/checksum"))
            return r.json().get("checksum") if r.status_code == 200 else None
        except httpx.RequestError:
            return None


async def send_heartbeat(wg_ip: str, payload: dict) -> bool:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            r = await client.post(
                _url(wg_ip, "/peer/gossip/heartbeat"), json=payload
            )
            return r.status_code == 200
        except httpx.RequestError:
            return False
