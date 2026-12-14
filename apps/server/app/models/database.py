"""数据库引擎与会话管理（SQLAlchemy 2.0）。"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.paths import DATABASE_PATH, ensure_data_dirs


def get_database_url() -> str:
    """返回数据库连接 URL；未配置时使用默认 SQLite 路径。"""
    if settings.database_url:
        return settings.database_url
    return f"sqlite:///{DATABASE_PATH.as_posix()}"


ensure_data_dirs()

engine = create_engine(
    get_database_url(),
    connect_args={"check_same_thread": False},  # SQLite 在多线程（FastAPI）下需要
    echo=False,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入：提供数据库会话，请求结束后自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
