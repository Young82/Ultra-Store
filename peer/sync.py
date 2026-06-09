"""Peer API — index synchronisation.

Three mechanisms work together (see planning doc § Index Synchronisation):
  1. Broadcast on upload   → POST /peer/sync/broadcast
  2. Timestamp catch-up    → GET  /peer/sync/catchup?since=<iso>
  3. Checksum reconcile    → GET  /peer/sync/checksum
"""

import hashlib
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import File
from database.session import get_session

router = APIRouter(tags=["peer-sync"])


# ---------------------------------------------------------------------------
# Conflict resolution helpers
# ---------------------------------------------------------------------------

async def _apply_file_record(incoming: dict, session: AsyncSession) -> None:
    """Apply an incoming file record using the deterministic conflict rules."""
    file_id = incoming.get("file_id")
    if not file_id:
        return

    existing: File | None = await session.get(File, file_id)
    inc_version = incoming.get("version", 0)
    inc_updated_at = datetime.fromisoformat(incoming["updated_at"])

    if existing is None:
        # New record — insert directly.
        _set_file_fields(File(), incoming, session, insert=True)
        return

    if inc_version > existing.version:
        _set_file_fields(existing, incoming, session)
    elif inc_version == existing.version:
        if inc_updated_at > existing.updated_at:
            _set_file_fields(existing, incoming, session)
        # Same version + same timestamp: discard (local wins by convention).
    # inc_version < existing.version: discard.


def _set_file_fields(
    obj: File, data: dict, session: AsyncSession, *, insert: bool = False
) -> None:
    _STR_FIELDS = (
        "file_id", "user_id", "filename", "file_path", "mime_type",
        "content_hash",
    )
    _INT_FIELDS = (
        "size_bytes", "encrypted_size", "k_value", "m_value", "version",
    )
    _DT_FIELDS = ("created_at", "modified_at", "deleted_at", "updated_at")

    for f in _STR_FIELDS:
        if f in data:
            setattr(obj, f, data[f])
    for f in _INT_FIELDS:
        if f in data:
            setattr(obj, f, data[f])
    for f in _DT_FIELDS:
        if f in data and data[f] is not None:
            setattr(obj, f, datetime.fromisoformat(data[f]))
        elif f in data:
            setattr(obj, f, None)

    if insert:
        session.add(obj)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

class BroadcastPayload(BaseModel):
    type: str          # "file" — extensible for future record types
    record: dict


@router.post("/sync/broadcast")
async def receive_broadcast(
    body: BroadcastPayload, session: AsyncSession = Depends(get_session)
):
    if body.type == "file":
        await _apply_file_record(body.record, session)
        await session.commit()
    return {"ok": True}


@router.get("/sync/catchup")
async def catchup(
    since: str = Query(..., description="ISO-8601 timestamp watermark"),
    session: AsyncSession = Depends(get_session),
):
    """Return all file records updated after the given timestamp."""
    since_dt = datetime.fromisoformat(since)
    result = await session.execute(
        select(File).where(File.updated_at > since_dt)
    )
    files = result.scalars().all()

    def _row(f: File) -> dict:
        return {
            "file_id": f.file_id,
            "user_id": f.user_id,
            "filename": f.filename,
            "file_path": f.file_path,
            "mime_type": f.mime_type,
            "size_bytes": f.size_bytes,
            "encrypted_size": f.encrypted_size,
            "content_hash": f.content_hash,
            "created_at": f.created_at.isoformat(),
            "modified_at": f.modified_at.isoformat(),
            "deleted_at": f.deleted_at.isoformat() if f.deleted_at else None,
            "k_value": f.k_value,
            "m_value": f.m_value,
            "version": f.version,
            "updated_at": f.updated_at.isoformat(),
        }

    return {"files": [_row(f) for f in files]}


@router.get("/sync/checksum")
async def index_checksum(session: AsyncSession = Depends(get_session)):
    """Return a hash of all (file_id, version) pairs for divergence detection."""
    result = await session.execute(
        select(File.file_id, File.version).order_by(File.file_id)
    )
    rows = result.all()
    digest = hashlib.sha256(
        json.dumps([(r.file_id, r.version) for r in rows]).encode()
    ).hexdigest()
    return {"checksum": digest}
