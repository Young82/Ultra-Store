import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import get_current_user
from database.models import User
from database.session import get_session
from services.auth_service import (
    create_session_token,
    hash_password,
    verify_password,
)
from services.encryption import encrypt_key, generate_raw_key

router = APIRouter(tags=["auth"])


class RegisterRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class AuthResponse(BaseModel):
    token: str
    user_id: str


class RegisterResponse(AuthResponse):
    encrypted_key: str


@router.post("/auth/register", response_model=RegisterResponse, status_code=201)
async def register(
    body: RegisterRequest, session: AsyncSession = Depends(get_session)
):
    existing = await session.execute(
        select(User).where(User.username == body.username)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Username already taken"
        )

    raw_key = generate_raw_key()
    encrypted_key = encrypt_key(raw_key, body.password)

    user = User(
        user_id=str(uuid.uuid4()),
        username=body.username,
        password_hash=hash_password(body.password),
        encrypted_key=encrypted_key,
        created_at=datetime.utcnow(),
    )
    session.add(user)
    await session.commit()

    return RegisterResponse(
        token=create_session_token(user.user_id),
        user_id=user.user_id,
        encrypted_key=encrypted_key,
    )


@router.post("/auth/login", response_model=AuthResponse)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)):
    result = await session.execute(
        select(User).where(User.username == body.username)
    )
    user = result.scalar_one_or_none()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )
    return AuthResponse(
        token=create_session_token(user.user_id), user_id=user.user_id
    )


@router.get("/auth/key")
async def get_encrypted_key(current_user: User = Depends(get_current_user)):
    """Return the encrypted key blob so a new device can decrypt it locally."""
    return {"encrypted_key": current_user.encrypted_key}
