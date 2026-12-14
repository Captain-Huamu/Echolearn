"""video part_index

Revision ID: c1d2e3f4a5b6
Revises: a7b8c9d0e1f2
Create Date: 2026-11-18

B 站多 P 视频的分 P 序号（本地导入为 NULL，单 P 为 1）。
去重键从「仅 BV 号」升级为「BV 号 + 分 P 序号」，避免多 P 视频下载了 P1 后
P2 被误判「已入库」。存量记录无法从 source_url 可靠反推分 P，统一回填 1。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c1d2e3f4a5b6'
down_revision: Union[str, None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('videos', sa.Column('part_index', sa.Integer(), nullable=True))
    # 存量 B 站视频回填 1（历史上多 P 视频最多只能下到 P1，回填 1 与事实一致）
    op.execute("UPDATE videos SET part_index = 1 WHERE source_type = 'bilibili'")


def downgrade() -> None:
    op.drop_column('videos', 'part_index')
