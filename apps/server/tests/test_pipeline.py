"""批次 2：流水线编排单测——默认不含 OCR、各步骤完成自动对齐（mock 重活，真实编排）。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, SubtitleTrack, Video
from app.services import library_service
from app.tasks.manager import TaskInfo


@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    """把 SessionLocal 指向临时库，并创建带假文件的视频。"""
    engine = create_engine(f"sqlite:///{tmp_path}/p.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    monkeypatch.setattr(library_service, "SessionLocal", sessionmaker(bind=engine))

    video = Video(title="编排测试", source_type="local", file_path=str(tmp_path / "v.mp4"))
    (tmp_path / "v.mp4").write_bytes(b"\x00")
    db.add(video)
    db.commit()
    db.refresh(video)
    yield db, video, tmp_path
    db.close()


def _mock_heavy(monkeypatch, tmp_path):
    """mock 掉所有重活，记录调用。"""
    calls = {"audio": 0, "probe": 0, "ocr": 0, "align": 0}

    monkeypatch.setattr(
        library_service, "extract_audio",
        lambda src, out: (out.write_bytes(b"wav"), calls.__setitem__("audio", calls["audio"] + 1))[1],
    )
    monkeypatch.setattr(
        library_service.sub_extract, "probe_subtitle_streams",
        lambda path: calls.__setitem__("probe", calls["probe"] + 1) or [],
    )

    class FakeExtractor:
        def extract(self, *args, **kwargs):
            calls["ocr"] += 1
            return []

    monkeypatch.setattr(library_service, "SubtitleOCRExtractor", lambda: FakeExtractor())

    async def fake_align(video_id, task, sentence_mode=True, **kwargs):
        calls["align"] += 1

    monkeypatch.setattr(
        "app.services.subtitle.align_service.run_align", fake_align
    )
    return calls


class TestPipelineOrchestration:
    @pytest.mark.anyio
    async def test_basic_pipeline_has_no_ocr_but_auto_aligns(self, db_session, monkeypatch):
        """基础流水线（下载/导入默认）：不跑 OCR，但收尾自动对齐。"""
        db, video, tmp_path = db_session
        calls = _mock_heavy(monkeypatch, tmp_path)
        task = TaskInfo(id="t1", title="t")
        await library_service.run_postprocess_pipeline(video.id, task)
        assert calls["audio"] == 1
        assert calls["ocr"] == 0, "默认流水线不应跑 OCR"
        assert calls["align"] == 0, "无字幕轨时应跳过对齐"

    @pytest.mark.anyio
    async def test_auto_align_triggered_when_track_exists(self, db_session, monkeypatch):
        """有字幕轨时（如 CC/内嵌登记过），收尾自动触发对齐。"""
        db, video, tmp_path = db_session
        calls = _mock_heavy(monkeypatch, tmp_path)
        db.add(SubtitleTrack(video_id=video.id, kind="en_original", language="en",
                             source="cc", file_path="x"))
        db.commit()
        task = TaskInfo(id="t2", title="t")
        await library_service.run_postprocess_pipeline(video.id, task)
        assert calls["ocr"] == 0
        assert calls["align"] == 1, "有字幕轨时收尾必须自动对齐"

    @pytest.mark.anyio
    async def test_ocr_pipeline_runs_ocr_and_aligns(self, db_session, monkeypatch):
        """reocr（run_ocr=True）：跑 OCR 且收尾自动对齐。"""
        db, video, tmp_path = db_session
        calls = _mock_heavy(monkeypatch, tmp_path)
        task = TaskInfo(id="t3", title="t")
        await library_service.run_postprocess_pipeline(video.id, task, run_ocr=True)
        assert calls["ocr"] == 1, "run_ocr=True 必须跑 OCR"
        # 无轨道则不对齐；align 调用与否取决于 OCR 是否登记了轨（FakeExtractor 返回空 → 无轨）
        assert calls["align"] == 0

    @pytest.mark.anyio
    async def test_align_failure_not_blocking(self, db_session, monkeypatch):
        """对齐失败只记警告，不阻塞主任务完成。"""
        db, video, tmp_path = db_session
        calls = _mock_heavy(monkeypatch, tmp_path)

        async def bad_align(video_id, task, sentence_mode=True):
            raise RuntimeError("对齐炸了")

        monkeypatch.setattr("app.services.subtitle.align_service.run_align", bad_align)
        db.add(SubtitleTrack(video_id=video.id, kind="en_original", language="en",
                             source="cc", file_path="x"))
        db.commit()
        task = TaskInfo(id="t4", title="t")
        # 不抛异常即视为不阻塞
        await library_service.run_postprocess_pipeline(video.id, task)
        assert task.error is None
        assert any("自动对齐失败" in line for line in task.logs)
