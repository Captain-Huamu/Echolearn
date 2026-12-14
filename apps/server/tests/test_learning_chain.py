"""学习链（下载后自动执行）单测：设置读写、按开关串联/跳过、失败不阻塞、批量覆盖。"""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import AppSetting, Base
from app.services import library_service
from app.services.library_service import run_learning_chain
from app.services.settings_service import get_setting, update_settings
from app.tasks.manager import TaskInfo


@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/c.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(library_service, "SessionLocal", Session)
    db = Session()
    yield db
    db.close()


class TestChainSettings:
    def test_defaults(self, db_session):
        assert get_setting(db_session, "pipeline.auto_asr") == "on"
        assert get_setting(db_session, "pipeline.auto_resegment") == "on"
        assert get_setting(db_session, "pipeline.auto_translate") == "off"

    def test_read_write(self, db_session):
        update_settings(db_session, {"pipeline.auto_translate": "on"})
        assert get_setting(db_session, "pipeline.auto_translate") == "on"


class TestLearningChain:
    def _run(self, monkeypatch, db_session, asr="on", reseg="on", trans="off", asr_override=None):
        update_settings(db_session, {
            "pipeline.auto_asr": asr,
            "pipeline.auto_resegment": reseg,
            "pipeline.auto_translate": trans,
        })
        calls = []

        async def fake_asr(vid, task):
            calls.append("asr")

        async def fake_align(vid, task, sentence_mode=True, **kw):
            calls.append(("resegment", sentence_mode))

        async def fake_translate(vid, task, **kw):
            calls.append("translate")

        monkeypatch.setattr(
            "app.services.asr.transcribe_service.run_transcribe", fake_asr
        )
        monkeypatch.setattr(
            "app.services.subtitle.align_service.run_align", fake_align
        )
        monkeypatch.setattr(
            "app.services.llm.translate_service.run_translate", fake_translate
        )
        task = TaskInfo(id="t-chain", title="学习链")
        asyncio.run(run_learning_chain(1, task, asr_override=asr_override))
        return calls, task

    def test_all_on_order(self, monkeypatch, db_session):
        calls, task = self._run(monkeypatch, db_session, trans="on")
        assert calls == ["asr", ("resegment", "llm"), "translate"]
        assert any("学习链开始" in line for line in task.logs)
        assert any("学习链完成" in line for line in task.logs)

    def test_translate_default_off(self, monkeypatch, db_session):
        calls, _ = self._run(monkeypatch, db_session)  # translate 默认 off
        assert calls == ["asr", ("resegment", "llm")]

    def test_asr_off_skips(self, monkeypatch, db_session):
        calls, _ = self._run(monkeypatch, db_session, asr="off")
        assert calls == [("resegment", "llm")]

    def test_all_off_noop(self, monkeypatch, db_session):
        calls, task = self._run(monkeypatch, db_session, asr="off", reseg="off")
        assert calls == []
        assert any("全部关闭" in line for line in task.logs)

    def test_batch_override_off(self, monkeypatch, db_session):
        """批量复选框取消勾选 → 本批不听写（即使设置为开）。"""
        calls, _ = self._run(monkeypatch, db_session, asr_override=False)
        assert calls == [("resegment", "llm")]

    def test_step_failure_does_not_block(self, monkeypatch, db_session):
        update_settings(db_session, {"pipeline.auto_translate": "on"})

        async def bad_asr(vid, task):
            raise RuntimeError("whisper 挂了")

        calls = []

        async def fake_align(vid, task, sentence_mode=True, **kw):
            calls.append("resegment")

        async def fake_translate(vid, task, **kw):
            calls.append("translate")

        monkeypatch.setattr("app.services.asr.transcribe_service.run_transcribe", bad_asr)
        monkeypatch.setattr("app.services.subtitle.align_service.run_align", fake_align)
        monkeypatch.setattr("app.services.llm.translate_service.run_translate", fake_translate)
        task = TaskInfo(id="t-chain2", title="学习链")
        asyncio.run(run_learning_chain(1, task))
        assert calls == ["resegment", "translate"]  # asr 失败不阻塞
        assert any("asr 失败（不阻塞" in line for line in task.logs)

