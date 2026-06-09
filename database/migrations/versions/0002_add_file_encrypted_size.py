"""Add encrypted_size to files

Revision ID: 0002
Revises: 0001
Create Date: 2026-05-21

encrypted_size stores the byte length of the encrypted blob as received from the
client. This is needed during erasure decoding to strip the k-alignment padding.
It is distinct from size_bytes, which is the original plaintext file size.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "files",
        sa.Column(
            "encrypted_size",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    op.drop_column("files", "encrypted_size")
