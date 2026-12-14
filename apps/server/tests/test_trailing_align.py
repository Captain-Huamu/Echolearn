"""尾随自动重对齐保持视频 align_mode（修复：翻译/转写/流水线收尾曾固定启发式，
把 AI 语义断句结果覆盖回 heuristic）。"""

import asyncio
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.llm.translate_service import run_translate
from app.services.subtitle.align_service import trailing_correction_mode, trailing_sentence_mode
from app.tasks.manager import TaskInfo


class TestTrailingSentenceMode:
    def test_llm_preserved(self):
        v = Video(title="t", source_type="local", align_mode="llm")
        assert trailing_sentence_mode(v) == "llm"

    def test_heuristic_and_unset(self):
        assert trailing_sentence_mode(Video(title="t", source_type="local", align_mode="heuristic")) == "heuristic"
        # 从未对齐过的视频默认 AI 语义断句（llm；LLM 不可用由 align 内部降级启发式）
        assert trailing_sentence_mode(Video(title="t", source_type="local")) == "llm"
        assert trailing_sentence_mode(Video(title="t", source_type="local", align_mode="bogus")) == "llm"


class TestTrailingCorrectionMode:
    def test_llm_not_recorrected(self):
        """已 AI 断句过的视频尾随对齐不重复校对（correct_asr 无缓存，避免漂移）。"""
        assert trailing_correction_mode(Video(title="t", source_type="local", align_mode="llm")) == "none"

    def test_first_segmentation_corrects(self):
        """从未 AI 断句（首次断句）沿用默认微校准。"""
        assert trailing_correction_mode(Video(title="t", source_type="local")) == "llm"
        assert trailing_correction_mode(Video(title="t", source_type="local", align_mode="heuristic")) == "llm"
        assert trailing_correction_mode(Video(title="t", source_type="local", align_mode="bogus")) == "llm"


class TestTranslateTrailingAlignMode:
    @pytest.fixture()
    def env(self, tmp_path, monkeypatch):
        engine = create_engine(f"sqlite:///{tmp_path}/t.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr("app.services.llm.translate_service.SessionLocal", Session)
        db = Session()
        yield db, tmp_path
        db.close()

    def _setup(self, db, tmp_path, align_mode):
        sub = tmp_path / "asr.json"
        sub.write_text(json.dumps({"body": [
            {"from": 0.0, "to": 1.5, "content": "Hello world."},
            {"from": 2.0, "to": 3.5, "content": "How are you."},
        ]}), encoding="utf-8")
        v = Video(title="t", source_type="local", align_mode=align_mode)
        db.add(v)
        db.flush()
        db.add(SubtitleTrack(video_id=v.id, kind="en_asr", language="en",
                             source="faster-whisper", file_path=str(sub)))
        db.commit()
        track = db.scalar(select(SubtitleTrack).where(SubtitleTrack.video_id == v.id))
        for i in range(2):
            seg = Segment(video_id=v.id, index=i, start=i * 2.0, end=i * 2.0 + 1.5)
            db.add(seg)
            db.flush()
            db.add(SegmentText(segment_id=seg.id, track_id=track.id,
                               text=["Hello world.", "How are you."][i]))
        db.commit()
        return v

    def _run(self, db, tmp_path, monkeypatch, align_mode):
        v = self._setup(db, tmp_path, align_mode)
        captured: dict = {}

        class FakeProvider:
            name = "kimi-cli"
            model = "fake"

            def chat(self, messages, temperature=0.3, json_mode=False):
                from app.services.llm.base import LLMResponse

                n = messages[0].content.count('"index"')
                return LLMResponse(content=json.dumps(
                    [{"index": i, "text": f"译{i}", "notes": ""} for i in range(n)]
                ))

        async def spy_align(video_id, task, sentence_mode=True, **kw):
            captured["sentence_mode"] = sentence_mode
            captured["correction_mode"] = kw.get("correction_mode")

        monkeypatch.setattr(
            "app.services.llm.translate_service.create_segment_provider", lambda: FakeProvider()
        )
        monkeypatch.setattr("app.services.llm.translate_service.run_align", spy_align)
        asyncio.run(run_translate(v.id, TaskInfo(id="t", title="翻译"), "zh2en"))
        return captured

    def test_llm_video_trailing_align_stays_llm(self, env, monkeypatch):
        db, tmp_path = env
        captured = self._run(db, tmp_path, monkeypatch, "llm")
        assert captured["sentence_mode"] == "llm"
        assert captured["correction_mode"] == "none"  # 翻译收尾不重复校对 ASR

    def test_heuristic_video_unchanged(self, env, monkeypatch):
        db, tmp_path = env
        captured = self._run(db, tmp_path, monkeypatch, "heuristic")
        assert captured["sentence_mode"] == "heuristic"

    def test_never_aligned_uses_default(self, env, monkeypatch):
        db, tmp_path = env
        captured = self._run(db, tmp_path, monkeypatch, None)
        assert captured["sentence_mode"] == "llm"  # 从未对齐过的视频默认 AI 语义断句
