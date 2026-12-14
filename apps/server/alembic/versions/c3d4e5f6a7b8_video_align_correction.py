"""video align_correction

Revision ID: c3d4e5f6a7b8
Revises: f2a3b4c5d6e7
Create Date: 2026-11-04

AI 断句的校准模式标签（素材库卡片用）：llm=微校准 / ocr=精校准 / none=无校对；
只有 AI 语义断句成功（align_mode=llm）才记录；启发式/降级/未对齐为 NULL。
存量回填：现有 llm 视频均为 2026-11-03 重断句（默认 correction_mode=llm），
如实回填 llm；启发式视频不回填（AI 断句未达成，不标校准模式）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'f2a3b4c5d6e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('videos', sa.Column('align_correction', sa.String(length=16), nullable=True))
    # 存量回填：AI 断句成功的视频均以默认「微校准」跑过（2026-11-03 批次）
    op.execute("UPDATE videos SET align_correction = 'llm' WHERE align_mode = 'llm'")


def downgrade() -> None:
    op.drop_column('videos', 'align_correction')
