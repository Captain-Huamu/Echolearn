"""字幕轨去重规则单测：生成类轨（en_ai_translate/zh_ai_translate/en_asr）按 video+kind
去重（重跑更新原轨、清旧 segment_texts）；原始素材轨保持 kind+source 去重。"""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.library_service import register_track


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Video(title="v", source_type="local"))
    db.commit()
    yield db
    db.close()


class TestGeneratedTrackDedup:
    def test_rerun_updates_not_duplicates(self, db):
        """同 kind 重跑（换模型 source 不同）：更新原轨不新建。"""
        t1 = register_track(db, 1, "en_ai_translate", "en", "llm:kimi-cli", "/a.json")
        t2 = register_track(db, 1, "en_ai_translate", "en", "llm:claude-opus-5.5", "/b.json")
        assert t1.id == t2.id
        assert db.scalar(select(func.count(SubtitleTrack.id)).where(
            SubtitleTrack.video_id == 1, SubtitleTrack.kind == "en_ai_translate")) == 1
        assert t2.source == "llm:claude-opus-5.5"  # source 标签更新
        assert t2.file_path == "/b.json"           # file_path 覆盖

    def test_old_segment_texts_cleared(self, db):
        """重跑更新轨时清掉该轨旧 segment_texts（不留孤儿）。"""
        t = register_track(db, 1, "en_asr", "en", "faster-whisper")
        seg = Segment(video_id=1, index=0, start=0.0, end=1.0)
        db.add(seg)
        db.flush()
        db.add(SegmentText(segment_id=seg.id, track_id=t.id, text="old"))
        db.commit()
        assert db.scalar(select(func.count(SegmentText.id)).where(SegmentText.track_id == t.id)) == 1

        t2 = register_track(db, 1, "en_asr", "en", "faster-whisper:large")
        assert t2.id == t.id
        assert db.scalar(select(func.count(SegmentText.id)).where(SegmentText.track_id == t.id)) == 0

    def test_other_track_texts_untouched(self, db):
        """清理只针对被更新的轨，其他轨的 segment_texts 不动。"""
        t_asr = register_track(db, 1, "en_asr", "en", "faster-whisper")
        t_cc = register_track(db, 1, "en_original", "en", "cc")
        seg = Segment(video_id=1, index=0, start=0.0, end=1.0)
        db.add(seg)
        db.flush()
        db.add(SegmentText(segment_id=seg.id, track_id=t_asr.id, text="asr"))
        db.add(SegmentText(segment_id=seg.id, track_id=t_cc.id, text="cc"))
        db.commit()

        register_track(db, 1, "en_asr", "en", "faster-whisper:large")
        assert db.scalar(select(func.count(SegmentText.id)).where(SegmentText.track_id == t_cc.id)) == 1


class TestRawTrackDedupUnchanged:
    def test_cc_tracks_kind_source_dedup(self, db):
        """原始素材轨（cc/embedded/ocr）：kind+source 去重逻辑不变。"""
        t1 = register_track(db, 1, "en_original", "en", "cc", "/x.srt")
        t2 = register_track(db, 1, "en_original", "en", "cc", "/y.srt")
        assert t1.id == t2.id and t2.file_path == "/y.srt"
        # 不同 source 仍是不同轨
        t3 = register_track(db, 1, "en_original", "en", "embedded", "/z.vtt")
        assert t3.id != t1.id
        assert db.scalar(select(func.count(SubtitleTrack.id)).where(
            SubtitleTrack.video_id == 1, SubtitleTrack.kind == "en_original")) == 2

    def test_ocr_tracks_keep_kind_source_dedup(self, db):
        t1 = register_track(db, 1, "zh_ocr", "zh", "ocr")
        t2 = register_track(db, 1, "zh_ocr", "zh", "ocr+llm:sider")
        assert t1.id != t2.id  # OCR 轨保持原逻辑（本任务不改动）
