"""统一 LLM factory 测试：默认 DeepSeek / openai 走 OpenAI 兼容 / 历史值回退 DeepSeek。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.services.llm.factory import create_default_provider


@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/factory.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr("app.models.database.SessionLocal", Session)
    db = Session()
    yield db
    db.close()


def _set_provider(db, value):
    from app.services.settings_service import update_settings

    update_settings(db, {"llm.provider": value})


def test_default_is_deepseek(db_session):
    p = create_default_provider()
    assert p.base_url.rstrip("/").endswith("api.deepseek.com/v1")
    assert p.model == "deepseek-v4-pro"


def test_openai_uses_openai_compatible(db_session):
    _set_provider(db_session, "openai")
    p = create_default_provider()
    assert p.base_url.rstrip("/") == "https://api.openai.com/v1"
    assert p.model == "gpt-4o-mini"


def test_historical_provider_falls_back_to_deepseek(db_session):
    for legacy in ("auto", "sider", "kimi-cli"):
        _set_provider(db_session, legacy)
        p = create_default_provider()
        assert p.base_url.rstrip("/").endswith("api.deepseek.com/v1"), legacy
        assert p.model == "deepseek-v4-pro", legacy
