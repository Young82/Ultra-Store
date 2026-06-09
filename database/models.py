import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class NodeStatus(enum.Enum):
    active = "active"
    leaving = "leaving"
    suspended = "suspended"


class PlacementStatus(enum.Enum):
    confirmed = "confirmed"
    pending = "pending"
    failed = "failed"


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(
        Text, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # Argon2 hash of the user's password — used for authentication only.
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # Random 256-bit encryption key, encrypted by a KEK derived from the user's
    # password via Argon2. The raw key never leaves the client device.
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    nodes: Mapped[list["Node"]] = relationship(back_populates="user")
    files: Mapped[list["File"]] = relationship(back_populates="user")


class Node(Base):
    """One row per physical server. A user may own more than one node."""

    __tablename__ = "nodes"

    # The node's WireGuard public key is its permanent identity.
    node_id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.user_id"), nullable=False
    )
    # Stable private IP on the WireGuard overlay network (e.g. 10.0.0.3).
    wg_private_ip: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    # Free-text hint only — never enforced. Helps peers spot co-located nodes.
    location_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[NodeStatus] = mapped_column(
        Enum(NodeStatus), nullable=False, default=NodeStatus.active
    )
    # Updated by the gossip heartbeat. Used to detect nodes that have gone offline.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    # Must equal the unanimously agreed network-wide allocation.
    disk_allocated_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    user: Mapped["User"] = relationship(back_populates="nodes")
    chunk_placements: Mapped[list["ChunkPlacement"]] = relationship(
        back_populates="node"
    )


class File(Base):
    """One row per backed-up file. Metadata is plaintext; contents stay encrypted."""

    __tablename__ = "files"

    # Stable across renames. Generated at upload time.
    file_id: Mapped[str] = mapped_column(
        Text, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.user_id"), nullable=False
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    # Original path on the client device — preserves folder structure.
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Size of the original plaintext file (before client-side encryption).
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # SHA-256 of the original plaintext — verified after reconstruction.
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    # Last-modified timestamp from the client device — used for sorting.
    modified_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # NULL means the file is active. Soft delete — chunk blobs reclaimed separately.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # k and m at upload time. Critical: files must be reconstructable under their
    # original encoding even after the network grows and k/m change globally.
    k_value: Mapped[int] = mapped_column(Integer, nullable=False)
    m_value: Mapped[int] = mapped_column(Integer, nullable=False)
    # Increments on each update. Used for conflict resolution during index sync.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Size of the encrypted blob received from the client — used to strip erasure-coding
    # padding after reconstruction. Distinct from size_bytes (original plaintext size).
    encrypted_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Watermark for catch-up sync: peers request "all changes since updated_at X".
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="files")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="file")


class Chunk(Base):
    """One row per chunk of a file. Immutable once written — only placements change."""

    __tablename__ = "chunks"

    chunk_id: Mapped[str] = mapped_column(
        Text, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    file_id: Mapped[str] = mapped_column(
        Text, ForeignKey("files.file_id"), nullable=False
    )
    # Position in the stripe: 0..(k-1) are data chunks, k..(k+m-1) are parity.
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # Redundant with chunk_index but explicit for clarity.
    is_parity: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Size of the encrypted chunk blob on disk.
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # SHA-256 of the encrypted chunk blob — integrity check on retrieval.
    chunk_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # Watermark for catch-up sync.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    file: Mapped["File"] = relationship(back_populates="chunks")
    placements: Mapped[list["ChunkPlacement"]] = relationship(back_populates="chunk")


class ChunkPlacement(Base):
    """One row per chunk per node. The only table that changes during rebalancing."""

    __tablename__ = "chunk_placements"

    chunk_id: Mapped[str] = mapped_column(
        Text, ForeignKey("chunks.chunk_id"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(
        Text, ForeignKey("nodes.node_id"), primary_key=True
    )
    # pending → transfer in flight; confirmed → on disk and verified; failed → retry needed.
    # The status field makes rebalancing recoverable: pending rows identify in-flight
    # transfers so a failed rebalance can resume rather than restart.
    status: Mapped[PlacementStatus] = mapped_column(
        Enum(PlacementStatus), nullable=False, default=PlacementStatus.pending
    )
    placed_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    # Last time the chunk blob was verified against chunk_hash.
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Watermark for catch-up sync.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    chunk: Mapped["Chunk"] = relationship(back_populates="placements")
    node: Mapped["Node"] = relationship(back_populates="chunk_placements")
