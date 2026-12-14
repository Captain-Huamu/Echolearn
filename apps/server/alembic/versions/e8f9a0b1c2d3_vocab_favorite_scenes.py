"""vocabulary_books favorite_scenes_json

Revision ID: e8f9a0b1c2d3
Revises: d5e6f7a8b9c0
Create Date: 2026-11-16

收藏的自定义场景（模块 3c 收藏）：用户收藏的聚合场景列表，与 custom_scenes_json
分存（互不覆盖，生成新自定义场景时旧收藏仍在）。生成新场景时避开这些场景涉及的组。
JSON 结构：[{"kind","words","sentence_en","sentence_zh","tip","group_ids","favorited_at"}]
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e8f9a0b1c2d3'
down_revision: Union[str, None] = 'd5e6f7a8b9c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('vocabulary_books', sa.Column('favorite_scenes_json', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('vocabulary_books', 'favorite_scenes_json')
