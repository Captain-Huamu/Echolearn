"""vocabulary books（子生词本）

Revision ID: f1a2b3c4d5e6
Revises: e2f3a4b5c6d7
Create Date: 2026-10-26

子生词本框架：vocabulary_books（is_system 系统本）+ vocabulary_book_words
（book_id+word_id 多对多，联合唯一；本内去重、同词可跨本共存）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, None] = 'e2f3a4b5c6d7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # SQLite：无外键约束（项目惯例，见 ba31145c14ab），联合唯一用唯一索引
    op.create_table(
        "vocabulary_books",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("is_system", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("name", name="uq_vocabulary_books_name"),
    )
    op.create_table(
        "vocabulary_book_words",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("word_id", sa.Integer(), nullable=False),
    )
    op.create_index("ix_vocabulary_book_words_book_id", "vocabulary_book_words", ["book_id"])
    op.create_index("ix_vocabulary_book_words_word_id", "vocabulary_book_words", ["word_id"])
    op.create_index(
        "uq_vocabulary_book_words_book_word", "vocabulary_book_words",
        ["book_id", "word_id"], unique=True,
    )


def downgrade() -> None:
    op.drop_table("vocabulary_book_words")
    op.drop_table("vocabulary_books")
