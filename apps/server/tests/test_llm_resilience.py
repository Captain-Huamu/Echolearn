"""问题修复单测：查词 in-flight 去重。"""

import threading
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.services.vocabulary_service import lookup_word


class TestLookupInFlight:
    def test_concurrent_lookup_single_llm_call(self, tmp_path, monkeypatch):
        """同词并发：只有一次 LLM 调用，等待方复用缓存。"""
        engine = create_engine(f"sqlite:///{tmp_path}/l.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr("app.models.database.SessionLocal", Session)

        call_count = {"n": 0}

        class SlowProvider:
            name = "mock"
            model = "mock"

            def chat(self, *a, **k):
                from app.services.llm.base import LLMResponse

                call_count["n"] += 1
                time.sleep(0.3)
                return LLMResponse(
                    content='{"phonetic": "/x/", "meaning": "测试义", "meanings": []}'
                )

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: SlowProvider()
        )

        results = []
        errors = []

        def worker():
            db = Session()
            try:
                results.append(lookup_word(db, "concurrentword"))
            except Exception as exc:
                errors.append(exc)
            finally:
                db.close()

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert call_count["n"] == 1  # LLM 只调一次
        # 一个直接成功、另一个（等待方）复用缓存成功（或极端时序下报并发冲突可重试——不允许双调）
        assert len(results) + len(errors) == 2
        if errors:
            assert "并发冲突" in str(errors[0])
        else:
            assert all(r["meaning"] == "测试义" for r in results)
