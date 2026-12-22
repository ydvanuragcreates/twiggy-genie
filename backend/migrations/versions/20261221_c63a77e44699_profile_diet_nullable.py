"""profile diet nullable

Revision ID: c63a77e44699
Revises: c8c83112b50c
Create Date: 2026-12-21 12:54:56.257400

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c63a77e44699'
down_revision: Union[str, Sequence[str], None] = 'c8c83112b50c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Diet becomes optional: NULL means the user has not stated it yet."""
    op.alter_column(
        "user_profiles",
        "diet",
        existing_type=sa.VARCHAR(length=10),
        nullable=True,
        server_default=None,
    )


def downgrade() -> None:
    op.execute("UPDATE user_profiles SET diet = 'nonveg' WHERE diet IS NULL")
    op.alter_column(
        "user_profiles",
        "diet",
        existing_type=sa.VARCHAR(length=10),
        nullable=False,
        server_default=sa.text("'nonveg'"),
    )
