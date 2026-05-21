from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database.models import Base

DATABASE_URL = "sqlite+aiosqlite:///./ultra_store.db"

engine = create_async_engine(DATABASE_URL, echo=False)

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency — yields a session and closes it when the request ends."""
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create all tables directly from metadata. Used in tests and first-run setup.

    For production, prefer running Alembic migrations:
        alembic upgrade head
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
