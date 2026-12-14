"""vocabulary_books custom_scenes_json

Revision ID: d5e6f7a8b9c0
Revises: c3d4e5f6a7b8
Create Date: 2026-11-04

自定义场景（模块 3c）：用户指定组数/类型配比/必含组后生成的场景结果，
与全量 scenes_json 分开存放（互不覆盖）。JSON 结构：
{"config": {group_count, ratios, required_group_ids, group_ids}, "scenes": [...]}
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd5e6f7a8b9c0'
down_revision: Union[str, None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('vocabulary_books', sa.Column('custom_scenes_json', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('vocabulary_books', 'custom_scenes_json')
