import hashlib
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import get_current_user
from database.models import File, User
from database.session import get_session
from services.download import NotEnoughShares, handle_download
from services.upload import handle_upload

router = APIRouter(tags=["files"])


@router.post("/upload", status_code=201)
async def upload_file(
    file: UploadFile,
    filename: str = Form(...),
    file_path: str = Form(...),
    mime_type: str | None = Form(None),
    size_bytes: int = Form(..., description="Original plaintext size in bytes"),
    content_hash: str = Form(..., description="SHA-256 of original plaintext"),
    modified_at: str = Form(..., description="ISO-8601 last-modified on client device"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Receive an encrypted file blob and distribute it across the network."""
    encrypted_blob = await file.read()

    try:
        modified_dt = datetime.fromisoformat(modified_at)
    except ValueError:
        raise HTTPException(status_code=400, detail="modified_at must be ISO-8601")

    file_id = await handle_upload(
        encrypted_blob=encrypted_blob,
        filename=filename,
        file_path=file_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
        content_hash=content_hash,
        modified_at=modified_dt,
        user_id=current_user.user_id,
        session=session,
    )
    return {"file_id": file_id}


@router.get("/download/{file_id}")
async def download_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Reconstruct and stream the encrypted blob back to the client."""
    try:
        blob = await handle_download(file_id, current_user.user_id, session)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except NotEnoughShares as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return Response(content=blob, media_type="application/octet-stream")


@router.get("/files")
async def list_files(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Return file metadata for all non-deleted files owned by the current user."""
    result = await session.execute(
        select(File)
        .where(File.user_id == current_user.user_id, File.deleted_at.is_(None))
        .order_by(File.modified_at.desc())
    )
    files = result.scalars().all()
    return [
        {
            "file_id": f.file_id,
            "filename": f.filename,
            "file_path": f.file_path,
            "mime_type": f.mime_type,
            "size_bytes": f.size_bytes,
            "content_hash": f.content_hash,
            "created_at": f.created_at,
            "modified_at": f.modified_at,
        }
        for f in files
    ]


@router.delete("/files/{file_id}", status_code=204)
async def delete_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Soft-delete a file. Chunks are reclaimed by a background job."""
    file_rec: File | None = await session.get(File, file_id)
    if not file_rec or file_rec.user_id != current_user.user_id:
        raise HTTPException(status_code=404, detail="File not found")
    if file_rec.deleted_at:
        raise HTTPException(status_code=410, detail="Already deleted")

    now = datetime.utcnow()
    file_rec.deleted_at = now
    file_rec.version += 1
    file_rec.updated_at = now
    await session.commit()
