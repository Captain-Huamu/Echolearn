"""下载/批量下载任务的暂停-续跑断点恢复（项目 L 补齐遗留）。

学习链断点状态文件（chain_state.json）+ resume 端点分发。全部 mock，不调真实 LLM/下载。
"""

import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.services import batch_service, library_service
from app.services.library_service import (
    _chain_read_state,
    _chain_write_state,
    run_learning_chain,
)
from app.tasks.manager import TaskInfo


@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/r.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(library_service, "SessionLocal", Session)
    db = Session()
    yield db
    db.close()


def _enable_all(db):
    from app.services.settings_service import update_settings

    update_settings(db, {"pipeline.auto_translate": "on"})


class TestChainCheckpoint:
    def test_state_written_per_step(self, db_session, monkeypatch, tmp_path):
        """每个环节完成后写入下一环节断点；全完成写 done。"""
        _enable_all(db_session)
        written = []

        async def fake_step(vid, task, **kw):
            pass

        async def fake_align(vid, task, sentence_mode=True, **kw):
            pass

        monkeypatch.setattr("app.services.asr.transcribe_service.run_transcribe", fake_step)
        monkeypatch.setattr("app.services.subtitle.align_service.run_align", fake_align)
        monkeypatch.setattr("app.services.llm.translate_service.run_translate", fake_step)

        # 断点文件路径指到临时目录
        monkeypatch.setattr(
            library_service, "_chain_state_path", lambda vid: tmp_path / "chain_state.json"
        )

        task = TaskInfo(id="t-ck", title="学习链")
        asyncio.run(run_learning_chain(1, task))
        assert json.loads((tmp_path / "chain_state.json").read_text()) == {"next_step": "done"}

    def test_resume_skips_completed_steps(self, db_session, monkeypatch, tmp_path):
        """resume=True 时从断点环节继续：前面的环节跳过。"""
        _enable_all(db_session)
        monkeypatch.setattr(
            library_service, "_chain_state_path", lambda vid: tmp_path / "chain_state.json"
        )
        _chain_write_state(1, "translate")  # 断点：asr/resegment 已完成

        calls = []

        async def fake_asr(vid, task):
            calls.append("asr")

        async def fake_align(vid, task, **kw):
            calls.append("resegment")

        async def fake_translate(vid, task, resume=False):
            calls.append(("translate", resume))

        monkeypatch.setattr("app.services.asr.transcribe_service.run_transcribe", fake_asr)
        monkeypatch.setattr("app.services.subtitle.align_service.run_align", fake_align)
        monkeypatch.setattr("app.services.llm.translate_service.run_translate", fake_translate)

        task = TaskInfo(id="t-ck2", title="学习链续跑")
        asyncio.run(run_learning_chain(1, task, resume=True))
        assert calls == [("translate", True)]  # 只跑 translate 且带 resume=True
        assert any("断点续跑" in line for line in task.logs)

    def test_resume_done_noop(self, db_session, monkeypatch, tmp_path):
        _enable_all(db_session)
        monkeypatch.setattr(
            library_service, "_chain_state_path", lambda vid: tmp_path / "chain_state.json"
        )
        _chain_write_state(1, "done")
        task = TaskInfo(id="t-ck3", title="t")
        asyncio.run(run_learning_chain(1, task, resume=True))
        assert any("已全部完成" in line for line in task.logs)


class TestBatchResume:
    def test_resume_from_skips_done(self, db_session, monkeypatch):
        """批量断点：resume_from=N 跳过前 N 个；done_count 逐视频记账。"""
        done_calls = []

        async def fake_create(url, part, quality):
            from app.tasks.manager import TaskInfo as TI

            sub = TI(id=f"sub-{url}", title="sub", status="succeeded")
            batch_service.task_manager._tasks[sub.id] = sub
            done_calls.append(url)

            class V:
                id = len(done_calls)
                title = f"视频{url}"

            return V(), sub

        async def fake_chain(vid, task, **kw):
            pass

        monkeypatch.setattr(
            "app.services.library_service.create_download_task", fake_create
        )
        monkeypatch.setattr(
            "app.services.library_service.run_learning_chain", fake_chain
        )
        task = TaskInfo(id="t-batch-r", title="批量", metadata={"done_count": 0})
        asyncio.run(
            batch_service.run_batch_download(
                ["u1", "u2", "u3"], task, auto_asr=None, resume_from=1
            )
        )
        assert done_calls == ["u2", "u3"]
        assert task.metadata["done_count"] == 3
        assert any("断点续跑：跳过前 1 个" in line for line in task.logs)
        # 清理全局任务表
        for k in ("sub-u2", "sub-u3"):
            batch_service.task_manager._tasks.pop(k, None)


