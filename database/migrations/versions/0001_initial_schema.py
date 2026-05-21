"""Initial schema

Revision ID: 0001
Revises:
Create Date: 2026-05-05

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("encrypted_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "nodes",
        sa.Column("node_id", sa.Text(), primary_key=True),
        sa.Column(
            "user_id", sa.Text(), sa.ForeignKey("users.user_id"), nullable=False
        ),
        sa.Column("wg_private_ip", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("location_hint", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("active", "leaving", "suspended", name="nodestatus"),
            nullable=False,
            server_default="active",
        ),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column(
            "joined_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("disk_allocated_bytes", sa.Integer(), nullable=False),
    )
    op.create_index("ix_nodes_user_id", "nodes", ["user_id"])
    op.create_index("ix_nodes_wg_private_ip", "nodes", ["wg_private_ip"], unique=True)

    op.create_table(
        "files",
        sa.Column("file_id", sa.Text(), primary_key=True),
        sa.Column(
            "user_id", sa.Text(), sa.ForeignKey("users.user_id"), nullable=False
        ),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("modified_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("k_value", sa.Integer(), nullable=False),
        sa.Column("m_value", sa.Integer(), nullable=False),
        sa.Column(
            "version", sa.Integer(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_files_user_id", "files", ["user_id"])
    # updated_at is the watermark for catch-up index sync queries.
    op.create_index("ix_files_updated_at", "files", ["updated_at"])
    op.create_index("ix_files_deleted_at", "files", ["deleted_at"])

    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.Text(), primary_key=True),
        sa.Column(
            "file_id", sa.Text(), sa.ForeignKey("files.file_id"), nullable=False
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("is_parity", sa.Boolean(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("chunk_hash", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_chunks_file_id", "chunks", ["file_id"])
    op.create_index("ix_chunks_updated_at", "chunks", ["updated_at"])

    op.create_table(
        "chunk_placements",
        sa.Column(
            "chunk_id", sa.Text(), sa.ForeignKey("chunks.chunk_id"), primary_key=True
        ),
        sa.Column(
            "node_id", sa.Text(), sa.ForeignKey("nodes.node_id"), primary_key=True
        ),
        sa.Column(
            "status",
            sa.Enum("confirmed", "pending", "failed", name="placementstatus"),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "placed_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_chunk_placements_node_id", "chunk_placements", ["node_id"])
    op.create_index("ix_chunk_placements_status", "chunk_placements", ["status"])
    # updated_at watermark used by catch-up sync for placements.
    op.create_index(
        "ix_chunk_placements_updated_at", "chunk_placements", ["updated_at"]
    )


def downgrade() -> None:
    op.drop_table("chunk_placements")
    op.drop_table("chunks")
    op.drop_table("files")
    op.drop_table("nodes")
    op.drop_table("users")
