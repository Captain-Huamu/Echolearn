"""SQLAlchemy 声明式基类。"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有数据模型的基类（Alembic 通过 Base.metadata 感知表结构）。"""
