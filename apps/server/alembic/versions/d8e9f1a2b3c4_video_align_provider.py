"""video align_provider

Revision ID: d8e9f1a2b3c4
Revises: c7cdfaebf67c
Create Date: 2026-10-26

AI 语义断句来源标签：记录实际 provider+模型（如 sider:claude-fable-5.1 / kimi-cli）；
启发式或降级时置空。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd8e9f1a2b3c4'
down_revision: Union[str, None] = 'c7cdfaebf67c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('videos', sa.Column('align_provider', sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column('videos', 'align_provider')
