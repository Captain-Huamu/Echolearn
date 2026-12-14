"""批次 D 单测：多义项解析/缓存、出处联查、已入库标记、专辑名标注。"""

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Album, Base, Segment, SegmentText, SubtitleTrack, Video, VocabularyWord
from app.services import vocabulary_service
from app.services.vocabulary_service import _parse_define_json, word_to_dict


class TestMultiMeaningParse:
    def test_multi_meanings(self):
        content = json.dumps({
            "phonetic": "/treɪd/",
            "meanings": [
                {"pos": "n.", "meaning": "贸易；交易", "example": "Trade is good.", "example_zh": "贸易是好事。"},
                {"pos": "v.", "meaning": "交换；交易", "example": "They trade cards.", "example_zh": "他们交换卡片。"},
            ],
        }, ensure_ascii=False)
        data = _parse_define_json(content)
        assert data["phonetic"] == "/treɪd/"
        assert len(data["meanings"]) == 2
        assert data["meaning"] == "贸易；交易"  # 首义项兼容旧字段

    def test_fenced_json(self):
        content = '```json\n{"phonetic": "/x/", "meanings": [{"pos": "n.", "meaning": "测试"}]}\n```'
        data = _parse_define_json(content)
        assert len(data["meanings"]) == 1

    def test_legacy_single_meaning_compat(self):
        """旧格式（单 meaning 字段）包成单义项。"""
        data = _parse_define_json('{"phonetic": "/x/", "meaning": "旧释义", "note": "n"}')
        assert data["meanings"][0]["meaning"] == "旧释义"


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/d.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


class TestContextJoin:
    def test_context_video_and_segment(self, db_session):
        """出处联查：视频标题 + 原句 + segment 定位。"""
        v = Video(title="演讲视频", source_type="bilibili")
        db_session.add(v)
        db_session.flush()
        seg = Segment(video_id=v.id, index=7, start=10.0, end=13.0)
        db_session.add(seg)
        db_session.flush()
        track = SubtitleTrack(video_id=v.id, kind="en_asr", language="en", source="faster-whisper", file_path="x")
        db_session.add(track)
        db_session.flush()
        db_session.add(SegmentText(segment_id=seg.id, track_id=track.id, text="He made a trade."))
        w = VocabularyWord(word="trade", context_segment_id=seg.id)
        db_session.add(w)
        db_session.commit()
        out = word_to_dict(db_session, w)
        assert out["context_video_id"] == v.id
        assert out["context_video_title"] == "演讲视频"
        assert out["context_segment_index"] == 7
        assert out["context"] == "He made a trade."

    def test_no_context_fields_none(self, db_session):
        w = VocabularyWord(word="orphan")
        db_session.add(w)
        db_session.commit()
        out = word_to_dict(db_session, w)
        assert out["context_video_id"] is None
        assert out["context"] == ""


class TestAnnotateLibraryStatus:
    def test_in_library_flag_and_album(self, tmp_path, monkeypatch):
        from app.services import batch_service

        engine = create_engine(f"sqlite:///{tmp_path}/s.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr(batch_service, "SessionLocal", Session)
        db = Session()
        # 已入库视频（source_url 含 BV 号，且带追踪参数——回归：去重须按 BV 提取比对）
        db.add(Video(title="已有", source_type="bilibili",
                     source_url="https://www.bilibili.com/video/BV1aaaaaaaaa/?spm_id_from=333.1387&vd_source=abc",
                     uploader_mid="42"))
        db.add(Album(name="UP甲", kind="uploader", uploader_mid="42"))
        db.commit()
        db.close()

        videos = [
            {"id": "BV1aaaaaaaaa", "title": "t", "url": "https://www.bilibili.com/video/BV1aaaaaaaaa"},
            {"id": "BV1bbbbbbbbb", "title": "t2", "url": "https://www.bilibili.com/video/BV1bbbbbbbbb"},
        ]
        batch_service.annotate_library_status(videos, "42")
        assert videos[0]["in_library"] is True
        assert videos[1]["in_library"] is False
        assert videos[0]["album_name"] == "UP甲"

    def test_no_album(self, tmp_path, monkeypatch):
        from app.services import batch_service

        engine = create_engine(f"sqlite:///{tmp_path}/s.db")
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine)
        monkeypatch.setattr(batch_service, "SessionLocal", Session)
        videos = [{"id": "BV1zzzzzzzzz", "title": "t", "url": "https://www.bilibili.com/video/BV1zzzzzzzzz"}]
        batch_service.annotate_library_status(videos, "999")
        assert videos[0]["in_library"] is False
        assert videos[0]["album_name"] is None
