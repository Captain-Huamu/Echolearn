"""路径相对化：DB 存量绝对路径改写为相对 data 目录

Revision ID: e2f3a4b5c6d7
Revises: d8e9f1a2b3c4
Create Date: 2026-10-26

C→D 迁移教训：DB 字段里的绝对路径在数据目录迁移后全部失效（已手工救回一次）。
治本：videos.file_path/audio_path/cover、subtitle_tracks.file_path 统一存相对路径。
本迁移幂等：已是相对路径或 DATA_DIR 之外的路径（引用模式）跳过。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.paths import to_rel


revision: str = 'e2f3a4b5c6d7'
down_revision: Union[str, None] = 'd8e9f1a2b3c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (表, 列) 清单
_TARGETS = [
    ("videos", "file_path"),
    ("videos", "audio_path"),
    ("videos", "cover"),
    ("subtitle_tracks", "file_path"),
]


def upgrade() -> None:
    bind = op.get_bind()
    for table, col in _TARGETS:
        rows = bind.execute(sa.text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL")).all()
        for row_id, val in rows:
            rel = to_rel(val)
            if rel != val:
                bind.execute(
                    sa.text(f"UPDATE {table} SET {col} = :rel WHERE id = :id"),
                    {"rel": rel, "id": row_id},
                )


def downgrade() -> None:
    # 相对路径可以安全还原为当前 DATA_DIR 下的绝对路径
    from app.core.paths import to_abs

    bind = op.get_bind()
    for table, col in _TARGETS:
        rows = bind.execute(sa.text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL")).all()
        for row_id, val in rows:
            abs_ = to_abs(val)
            if abs_ != val:
                bind.execute(
                    sa.text(f"UPDATE {table} SET {col} = :abs WHERE id = :id"),
                    {"abs": abs_, "id": row_id},
                )
