"""immersion_logs（背景播放浸泡记录）

Revision ID: a7b8c9d0e1f2
Revises: e8f9a0b1c2d3
Create Date: 2026-11-17

背景播放（B 项目）：记录一段浸泡播放时长（video_id + 秒数 + 起始时间）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, None] = 'e8f9a0b1c2d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'immersion_logs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('video_id', sa.Integer(), nullable=True),
        sa.Column('seconds', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_immersion_logs_video_id', 'immersion_logs', ['video_id'])


def downgrade() -> None:
    op.drop_index('ix_immersion_logs_video_id', table_name='immersion_logs')
    op.drop_table('immersion_logs')
