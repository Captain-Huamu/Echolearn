"""去重修复单测：BV 号统一提取比对 + 下载入口硬兜底 + 批量跳过 + 删除级联清理。

回归背景：source_url 带追踪参数（?spm_id_from=...）时旧字符串比对失效，导致重复下载。
"""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import (
    Base,
    DictationAttempt,
    ReviewCard,
    Segment,
    SegmentText,
    SubtitleTrack,
    Video,
    VocabularyWord,
)
from app.services import batch_service, library_service
from app.services.downloader.bilibili import extract_bvid
from app.tasks.manager import TaskInfo, task_manager

BV = "BV1EWJt6FEmb"


class _FakeTask(TaskInfo):
    pass


# ---------- BV 号提取 ----------

class TestExtractBvid:
    def test_four_forms(self):
        """URL 带参 / 不带参 / 纯 BV / 非 B 站 四种形式。"""
        assert extract_bvid(f"https://www.bilibili.com/video/{BV}") == BV
        assert extract_bvid(f"https://www.bilibili.com/video/{BV}/") == BV
        assert (
            extract_bvid(
                f"https://www.bilibili.com/video/{BV}/?spm_id_from=333.1387.homepage.video_card.click&vd_source=abc123"
            )
            == BV
        )
        assert extract_bvid(f"https://www.bilibili.com/video/{BV}?p=2") == BV
        assert extract_bvid(BV) == BV
        assert extract_bvid(f"  {BV}  ") == BV

    def test_no_bv(self):
        assert extract_bvid("https://www.bilibili.com/video/av12345") is None
        assert extract_bvid("https://b23.tv/abc123") is None  # 短链本身不含 BV
        assert extract_bvid("https://www.youtube.com/watch?v=x") is None
        assert extract_bvid("") is None
        assert extract_bvid(None) is None

    def test_short_bv_not_matched(self):
        """不完整的 BV 串不匹配（防误伤）。"""
        assert extract_bvid("https://www.bilibili.com/video/BV1aaa") is None


class TestResolveBvid:
    def test_direct_no_network(self):
        assert library_service.resolve_bvid(f"https://www.bilibili.com/video/{BV}?spm=x") == BV

    def test_b23_expanded(self, monkeypatch):
        """b23.tv 短链：展开后再提取 BV。"""
        monkeypatch.setattr(
            library_service, "_expand_b23",
            lambda url: f"https://www.bilibili.com/video/{BV}/?vd_source=abc",
        )
        assert library_service.resolve_bvid("https://b23.tv/abc123") == BV

    def test_b23_expand_failure(self, monkeypatch):
        monkeypatch.setattr(library_service, "_expand_b23", lambda url: None)
        assert library_service.resolve_bvid("https://b23.tv/abc123") is None


# ---------- 下载入口硬兜底 ----------

@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/d.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(library_service, "SessionLocal", Session)
    db = Session()
    yield db
    db.close()


class TestDownloadDedup:
    def test_existing_bv_returns_no_task(self, db_session, tmp_path):
        """同 BV 已入库且有文件（source_url 带追踪参数）→ 返回已有 video 且 task=None，不新建行。"""
        v = Video(
            title="已有视频", source_type="bilibili",
            source_url=f"https://www.bilibili.com/video/{BV}/?spm_id_from=333.1387&vd_source=abc",
        )
        db_session.add(v)
        db_session.commit()
        # 落一个真实文件，使 file_path 有效 → 命中「已有文件」分支
        f = tmp_path / "video.mp4"
        f.write_bytes(b"x")
        v.file_path = str(f)  # 绝对路径，to_abs 原样返回
        db_session.commit()
        before = db_session.query(Video).count()

        video, task = asyncio.run(
            library_service.create_download_task(f"https://www.bilibili.com/video/{BV}", 1, "")
        )
        assert task is None
        assert video.title == "已有视频"
        assert db_session.query(Video).count() == before  # 未新建行

    def test_existing_pure_bv_input(self, db_session, tmp_path):
        """纯 BV 号输入也能命中已有记录（有文件 → 不重复下载）。"""
        v = Video(
            title="已有", source_type="bilibili",
            source_url=f"https://www.bilibili.com/video/{BV}",
        )
        db_session.add(v)
        db_session.commit()
        f = tmp_path / "video.mp4"
        f.write_bytes(b"x")
        v.file_path = str(f)
        db_session.commit()
        video, task = asyncio.run(library_service.create_download_task(BV, 1, ""))
        assert task is None and video.title == "已有"

    def test_multi_part_dedup_creates_separate_record(self, db_session, tmp_path, monkeypatch):
        """同一 BV 的不同分 P 是独立记录：P1 已入库后下载 P2 应新建，不被「已入库」拦截。"""
        v1 = Video(
            title="P1", source_type="bilibili",
            source_url=f"https://www.bilibili.com/video/{BV}", part_index=1,
        )
        db_session.add(v1)
        db_session.commit()
        f = tmp_path / "p1.mp4"
        f.write_bytes(b"x")
        v1.file_path = str(f)
        db_session.commit()

        created = {}

        async def fake_create_task(title, job, metadata=None, queue_key=None):
            created["title"] = title
            return _FakeTask(id="task-p2", title=title)

        monkeypatch.setattr(library_service.task_manager, "create_task", fake_create_task)
        video, task = asyncio.run(
            library_service.create_download_task(f"https://www.bilibili.com/video/{BV}", 2, "")
        )
        assert task is not None and task.id == "task-p2"
        assert video.id != v1.id  # 新建记录
        assert video.part_index == 2
        assert db_session.query(Video).count() == 2

    def test_missing_file_reuses_record_and_redownloads(self, db_session, monkeypatch):
        """文件缺失（下载失败）→ 复用记录重新下载（返回 task，不新建行）。"""
        v = Video(
            title="失败记录", source_type="bilibili",
            source_url=f"https://www.bilibili.com/video/{BV}",
            file_path=None,  # 文件缺失
        )
        db_session.add(v)
        db_session.commit()
        before = db_session.query(Video).count()

        created = {}

        async def fake_create_task(title, job, metadata=None, queue_key=None):
            created["title"] = title
            return _FakeTask(id="task-redl", title=title)

        monkeypatch.setattr(library_service.task_manager, "create_task", fake_create_task)
        video, task = asyncio.run(
            library_service.create_download_task(f"https://www.bilibili.com/video/{BV}", 1, "")
        )
        assert task is not None and task.id == "task-redl"
        assert video.id == v.id  # 复用原记录
        assert db_session.query(Video).count() == before  # 未新建行

    def test_new_bv_creates_task(self, db_session, monkeypatch):
        """新 BV 正常创建 Video 行与下载任务。"""
        created = {}

        async def fake_create_task(title, job, metadata=None, queue_key=None):
            created["title"] = title
            return _FakeTask(id="task1", title=title)

        monkeypatch.setattr(library_service.task_manager, "create_task", fake_create_task)
        video, task = asyncio.run(
            library_service.create_download_task(f"https://www.bilibili.com/video/{BV}", 1, "")
        )
        assert task is not None and task.id == "task1"
        assert video.source_url.endswith(BV)
        assert db_session.query(Video).count() == 1


# ---------- 批量模式跳过 ----------

class TestBatchSkipDuplicate:
    def test_dup_skipped_with_log(self, monkeypatch):
        """已入库项跳过并记日志「第 x/N 个：已入库，跳过」。"""
        class FakeVideo:
            def __init__(self, vid, title):
                self.id = vid
                self.title = title

        async def fake_create(url, part, quality):
            if "dup" in url:
                return FakeVideo(1, "已存在的视频"), None
            fake_task = _FakeTask(id="sub1", title="sub", status="succeeded")
            task_manager._tasks[fake_task.id] = fake_task
            return FakeVideo(2, "新视频"), fake_task

        monkeypatch.setattr(
            "app.services.library_service.create_download_task", fake_create
        )
        task = _FakeTask(id="t-batch", title="批量下载测试")
        asyncio.run(
            batch_service.run_batch_download(
                ["https://www.bilibili.com/video/dup", "https://www.bilibili.com/video/new"],
                task, auto_asr=False,
            )
        )
        assert any("第 1/2 个：已入库，跳过" in line for line in task.logs)
        assert any("成功 1 个，跳过 1 个，失败 0 个" in line for line in task.logs)


# ---------- 删除级联清理 ----------

class TestDeleteVideoFully:
    def test_cascade_cleanup(self, db_session):
        """删除视频：片段/文本/听写/复习卡清理，生词出处置空，目录删除。"""
        db = db_session
        v = Video(title="待删", source_type="bilibili", source_url=f"https://www.bilibili.com/video/{BV}")
        db.add(v)
        db.flush()
        track = SubtitleTrack(video_id=v.id, kind="en_asr", language="en", source="whisper")
        db.add(track)
        db.flush()
        seg = Segment(video_id=v.id, index=0, start=0.0, end=1.0)
        db.add(seg)
        db.flush()
        db.add(SegmentText(segment_id=seg.id, track_id=track.id, text="hello"))
        db.add(DictationAttempt(segment_id=seg.id, user_input="x", reference_track="en_asr", score=80.0))
        db.add(ReviewCard(segment_id=seg.id))
        w = VocabularyWord(word="hello", context_segment_id=seg.id)
        db.add(w)
        db.commit()

        vdir = library_service.VIDEOS_DIR / str(v.id)
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "video.mp4").write_bytes(b"x")

        assert library_service.delete_video_fully(db, v.id) is True
        assert db.get(Video, v.id) is None
        assert db.query(SubtitleTrack).count() == 0
        assert db.query(Segment).count() == 0
        assert db.query(SegmentText).count() == 0
        assert db.query(DictationAttempt).count() == 0
        assert db.query(ReviewCard).count() == 0
        assert db.get(VocabularyWord, w.id).context_segment_id is None  # 生词保留，出处置空
        assert not vdir.exists()

    def test_not_found(self, db_session):
        assert library_service.delete_video_fully(db_session, 999) is False
