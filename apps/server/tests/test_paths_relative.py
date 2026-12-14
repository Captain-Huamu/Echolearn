"""路径相对化存储单测：to_rel/to_abs 边界、迁移幂等、登记-读取闭环。"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.core.paths import DATA_DIR, to_abs, to_rel
from app.models import Base, SubtitleTrack, Video
from app.services.library_service import register_track


class TestToRelToAbs:
    def test_absolute_under_data_dir(self):
        abs_p = str(DATA_DIR / "videos" / "1" / "video.mp4")
        assert to_rel(abs_p) == "videos/1/video.mp4"
        assert to_abs("videos/1/video.mp4") == str(DATA_DIR / "videos" / "1" / "video.mp4")

    def test_roundtrip(self):
        abs_p = str(DATA_DIR / "videos" / "42" / "subs" / "asr_en.json")
        assert to_abs(to_rel(abs_p)) == abs_p

    def test_already_relative_unchanged(self):
        assert to_rel("videos/1/video.mp4") == "videos/1/video.mp4"

    def test_outside_data_dir_kept_absolute(self):
        """引用模式的本地导入原文件在 data 之外：保留绝对路径。"""
        outside = str(Path("D:/elsewhere/movie.mp4"))
        assert to_rel(outside) == outside

    def test_none_empty_passthrough(self):
        assert to_rel(None) is None
        assert to_rel("") == ""
        assert to_abs(None) is None
        assert to_abs("") == ""

    def test_abs_outside_passthrough(self):
        outside = str(Path("D:/elsewhere/movie.mp4"))
        assert to_abs(outside) == outside


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/p.db")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


class TestRegisterReadRoundtrip:
    def test_register_track_stores_relative(self, db):
        """登记存相对；读出来 to_abs 后文件可定位。"""
        db.add(Video(title="v", source_type="local"))
        db.commit()
        abs_p = str(DATA_DIR / "videos" / "1" / "subs" / "asr_en.json")
        t = register_track(db, 1, "en_asr", "en", "whisper", file_path=abs_p)
        assert t.file_path == "videos/1/subs/asr_en.json"
        assert to_abs(t.file_path) == abs_p


class TestMigrationIdempotent:
    def test_migration_rewrite_and_idempotent(self, db):
        """迁移把绝对路径改写为相对；已是相对的跳过；跑两次结果一致。"""
        abs_video = str(DATA_DIR / "videos" / "1" / "video.mp4")
        outside = str(Path("D:/elsewhere/ref.mp4"))
        db.add(Video(title="v1", source_type="bilibili",
                     file_path=abs_video, audio_path=str(DATA_DIR / "videos/1/audio.wav"),
                     cover=str(DATA_DIR / "videos/1/cover.jpg")))
        db.add(Video(title="v2", source_type="local", source_url=None,
                     file_path=outside))  # data 之外：保持绝对
        db.add(Video(title="v3", source_type="local", file_path="videos/3/video.mp4"))  # 已相对
        db.commit()

        # 内联执行迁移逻辑（alembic 迁移本体在真实库验证；这里验证 to_rel 语义等价）
        for table_col in (("videos", "file_path"), ("videos", "audio_path"), ("videos", "cover")):
            table, col = table_col
            rows = db.execute(text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL")).all()
            for row_id, val in rows:
                rel = to_rel(val)
                if rel != val:
                    db.execute(text(f"UPDATE {table} SET {col} = :rel WHERE id = :id"),
                               {"rel": rel, "id": row_id})
        db.commit()

        v1, v2, v3 = db.scalars(select(Video).order_by(Video.id)).all()
        assert v1.file_path == "videos/1/video.mp4"
        assert v1.audio_path == "videos/1/audio.wav"
        assert v1.cover == "videos/1/cover.jpg"
        assert v2.file_path == outside  # data 之外保持绝对
        assert v3.file_path == "videos/3/video.mp4"  # 已相对不动

        # 幂等：再跑一轮无变化
        before = [ (v.id, v.file_path, v.audio_path, v.cover) for v in db.scalars(select(Video)).all()]
        for table, col in (("videos", "file_path"), ("videos", "audio_path"), ("videos", "cover")):
            rows = db.execute(text(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL")).all()
            for row_id, val in rows:
                rel = to_rel(val)
                if rel != val:
                    db.execute(text(f"UPDATE {table} SET {col} = :rel WHERE id = :id"),
                               {"rel": rel, "id": row_id})
        db.commit()
        after = [(v.id, v.file_path, v.audio_path, v.cover) for v in db.scalars(select(Video)).all()]
        assert before == after
