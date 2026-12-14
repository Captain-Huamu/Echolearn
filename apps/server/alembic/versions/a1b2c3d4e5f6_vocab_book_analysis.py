"""vocabulary books 加分析/场景列（模块 C）

Revision ID: a1b2c3d4e5f6
Revises: f1a2b3c4d5e6
Create Date: 2026-10-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("vocabulary_books", sa.Column("analysis_json", sa.Text(), nullable=True))
    op.add_column("vocabulary_books", sa.Column("analyzed_at", sa.DateTime(), nullable=True))
    op.add_column("vocabulary_books", sa.Column("scenes_json", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("vocabulary_books", "scenes_json")
    op.drop_column("vocabulary_books", "analyzed_at")
    op.drop_column("vocabulary_books", "analysis_json")
