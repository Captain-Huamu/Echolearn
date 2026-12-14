"""批次 B 单测：批量下载/批量操作串行编排、单失败不中断、UP 主列表解析（mock）。"""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Video
from app.services import batch_service
from app.services.batch_service import (
    parse_space_uid,
    run_batch_action,
    run_batch_download,
)
from app.tasks.manager import TaskInfo, task_manager


class TestParseSpaceUid:
    def test_space_url(self):
        assert parse_space_uid("https://space.bilibili.com/123456") == "123456"
        assert parse_space_uid("https://space.bilibili.com/98765/video?tid=0") == "98765"

    def test_invalid(self):
        assert parse_space_uid("https://www.bilibili.com/video/BV1xx") is None


class TestSpaceVideosMock:
    def test_fetch_space_videos(self, monkeypatch):
        """mock yt-dlp extract_flat 验证解析（不联网）。"""
        import yt_dlp

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                assert download is False
                assert self.opts["extract_flat"] is True
                return {
                    "entries": [
                        {"id": "BV1aa", "title": "视频一", "duration": 60},
                        {"id": "BV2bb", "title": "视频二", "duration": None},
                        None,
                    ]
                }

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        out = batch_service.fetch_space_videos("123456", limit=10)
        assert len(out) == 2
        assert out[0]["id"] == "BV1aa"
        assert out[0]["url"].endswith("BV1aa/")


class _FakeTask(TaskInfo):
    pass


class TestBatchOrchestration:
    @pytest.fixture()
    def db_session(self, tmp_path, monkeypatch):
        engine = create_engine(f"sqlite:///{tmp_path}/b.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr(batch_service, "SessionLocal", Session)
        db = Session()
        yield db
        db.close()

    def test_batch_action_serial_and_failure_tolerant(self, db_session, monkeypatch):
        """串行执行，单个失败不中断整批。"""
        for i in range(3):
            db_session.add(Video(title=f"v{i}", source_type="local"))
        db_session.commit()
        ids = [v.id for v in db_session.query(Video).all()]

        calls = []

        async def fake_action(video_id, action, task, album_id=None):
            calls.append(video_id)
            if video_id == ids[1]:
                raise RuntimeError("模拟失败")

        monkeypatch.setattr(batch_service, "_run_one_action", fake_action)
        task = _FakeTask(id="t", title="批量测试")
        asyncio.run(run_batch_action(ids, "transcribe", task))
        assert calls == ids  # 串行全部执行（含失败项之后继续）
        assert task.error is None
        assert any("成功 2 个，失败 1 个" in line for line in task.logs)

    def test_batch_action_invalid_action(self, db_session):
        task = _FakeTask(id="t2", title="t")
        with pytest.raises(RuntimeError, match="不支持的批量操作"):
            asyncio.run(run_batch_action([1], "hack", task))

    def test_batch_action_cancel_at_boundary(self, db_session, monkeypatch):
        """取消标记在视频边界生效（串行中途停）。"""
        ids = [1, 2, 3]
        calls = []

        async def fake_action(video_id, action, task, album_id=None):
            calls.append(video_id)
            if len(calls) == 1:
                task.cancel_requested = True  # 第一个完成后请求停止

        monkeypatch.setattr(batch_service, "_run_one_action", fake_action)
        task = _FakeTask(id="t3", title="t")
        from app.tasks.manager import TaskCancelledError

        with pytest.raises(TaskCancelledError):
            asyncio.run(run_batch_action(ids, "ocr", task))
        assert calls == [1]  # 只跑了第一个

    def test_batch_download_single_failure_continues(self, db_session, monkeypatch):
        """批量下载：单个失败不中断。"""
        done = []

        class FakeVideo:
            def __init__(self, vid):
                self.id = vid
                self.title = f"视频{vid}"

        async def fake_create(url, part, quality):
            if "bad" in url:
                raise RuntimeError("下载失败")
            vid = len(done) + 1
            done.append(url)
            fake_task = _FakeTask(id=f"sub{vid}", title="sub", status="succeeded")
            task_manager._tasks[fake_task.id] = fake_task
            return FakeVideo(vid), fake_task

        monkeypatch.setattr(
            "app.services.library_service.create_download_task", fake_create
        )
        task = _FakeTask(id="t4", title="批量下载测试")
        asyncio.run(run_batch_download(["u1", "bad-url", "u3"], task, auto_asr=False))
        assert done == ["u1", "u3"]
        assert any("成功 2 个，跳过 0 个，失败 1 个" in line for line in task.logs)


class TestBatchResegment:
    """批量 AI 断句：串行、无轨视频跳过、llm 模式传递、缓存命中零 LLM。"""

    @pytest.fixture()
    def db_session(self, tmp_path, monkeypatch):
        engine = create_engine(f"sqlite:///{tmp_path}/b.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr(batch_service, "SessionLocal", Session)
        db = Session()
        yield db
        db.close()

    def _mk_video(self, db, title, with_track=True):
        from app.models import SubtitleTrack

        v = Video(title=title, source_type="bilibili",
                  source_url=f"https://www.bilibili.com/video/BV1{title:0>9}")
        db.add(v)
        db.flush()
        if with_track:
            db.add(SubtitleTrack(video_id=v.id, kind="en_asr", language="en",
                                 source="whisper", file_path="/tmp/x.json"))
        db.commit()
        return v.id

    def test_serial_llm_and_skip_no_track(self, db_session, monkeypatch):
        v1 = self._mk_video(db_session, "有轨视频")
        v2 = self._mk_video(db_session, "无轨视频", with_track=False)
        calls = []

        async def fake_align(video_id, task, sentence_mode=True, **kw):
            calls.append((video_id, sentence_mode))

        monkeypatch.setattr(
            "app.services.subtitle.align_service.run_align", fake_align
        )
        task = _FakeTask(id="t-res", title="批量断句")
        asyncio.run(run_batch_action([v1, v2], "resegment", task))
        # 有轨的走了 llm，无轨的跳过且未调 align
        assert calls == [(v1, "llm")]
        assert any("无可用字幕轨，跳过" in line for line in task.logs)
        assert any("《有轨视频》→" in line for line in task.logs)  # 段数日志

    def test_degrade_marks_batch_failed_and_names_video(self, db_session, monkeypatch):
        """「退级就是失败」：批量 resegment 中某视频退级启发式 → 父任务 failed，
        末尾点名退级视频而不是静默记「完成」。"""
        v1 = self._mk_video(db_session, "退级视频")
        v2 = self._mk_video(db_session, "成功视频")

        async def degrade(video_id, task, sentence_mode=True, **kw):
            if video_id == v1:
                # run_align 的降级行为：置 failed 不抛异常
                task.status = "failed"
                task.error = "AI 语义断句失败，已降级启发式断句：mock 限流"

        monkeypatch.setattr(
            "app.services.subtitle.align_service.run_align", degrade
        )
        task = _FakeTask(id="t-deg", title="批量断句")
        asyncio.run(run_batch_action([v1, v2], "resegment", task))
        assert task.status == "failed"
        assert "《退级视频》" in (task.error or "")
        assert any("个退级（video_id=" in line for line in task.logs)
        assert any("成功 1 个，失败 1 个" in line for line in task.logs)

    def test_translate_batch_flags_non_llm_video(self, db_session, monkeypatch):
        """翻译完成但视频仍为启发式（AI 断句未达成）→ 父任务 failed 并点名。"""
        v1 = self._mk_video(db_session, "仍启发式视频")
        v2 = self._mk_video(db_session, "已AI视频")
        v2_row = db_session.get(Video, v2)
        v2_row.align_mode = "llm"
        db_session.commit()

        async def fake_translate(video_id, task, **kw):
            pass

        monkeypatch.setattr(
            "app.services.llm.translate_service.run_translate", fake_translate
        )
        task = _FakeTask(id="t-tr", title="批量翻译")
        asyncio.run(run_batch_action([v1, v2], "translate", task))
        assert task.status == "failed"
        assert "《仍启发式视频》" in (task.error or "")
        assert any("断句为启发式" in line for line in task.logs)
