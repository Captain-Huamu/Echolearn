"""批次 C 单测：专辑 CRUD/自动归类、UP 主搜索匹配、空间列表缓存。"""

import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Album, Base, Video
from app.services import album_service, batch_service


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/a.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


class TestAlbums:
    def test_uploader_album_auto_create_and_reuse(self, db_session):
        a1 = album_service.get_or_create_uploader_album(db_session, "123", "UP甲")
        a2 = album_service.get_or_create_uploader_album(db_session, "123", "UP甲")
        assert a1.id == a2.id  # 同 UP 复用
        a3 = album_service.get_or_create_uploader_album(db_session, "456", "UP乙")
        assert a3.id != a1.id

    def test_assign_uploader_album(self, db_session):
        v = Video(title="t", source_type="bilibili", uploader_mid="123", uploader_name="UP甲")
        db_session.add(v)
        db_session.commit()
        album_service.assign_uploader_album(db_session, v)
        assert v.album_id is not None
        album = db_session.get(Album, v.album_id)
        assert album.kind == "uploader" and album.name == "UP甲"
        # 本地视频（无 mid）不归类的
        v2 = Video(title="local", source_type="local")
        db_session.add(v2)
        db_session.commit()
        album_service.assign_uploader_album(db_session, v2)
        assert v2.album_id is None

    def test_manual_crud_and_delete_keeps_videos(self, db_session):
        a = album_service.create_album(db_session, "我的收藏")
        db_session.add(Video(title="v1", source_type="local", album_id=a.id))
        db_session.commit()
        album_service.rename_album(db_session, a.id, "改名了")
        assert db_session.get(Album, a.id).name == "改名了"
        album_service.delete_album(db_session, a.id)
        assert db_session.get(Album, a.id) is None
        # 视频还在且解除归类
        v = db_session.query(Video).one()
        assert v.album_id is None

    def test_list_with_counts(self, db_session):
        a = album_service.create_album(db_session, "专辑A")
        db_session.add_all([
            Video(title="v1", source_type="local", album_id=a.id),
            Video(title="v2", source_type="local", album_id=a.id),
            Video(title="v3", source_type="local"),
        ])
        db_session.commit()
        out = album_service.list_albums(db_session)
        assert out[0]["video_count"] == 2

    def test_assign_to_album_and_uncategorized(self, db_session):
        a = album_service.create_album(db_session, "A")
        db_session.add_all([Video(title="v1", source_type="local"), Video(title="v2", source_type="local")])
        db_session.commit()
        ids = [v.id for v in db_session.query(Video).all()]
        assert album_service.assign_videos_to_album(db_session, ids, a.id) == 2
        assert all(v.album_id == a.id for v in db_session.query(Video).all())
        # 未归类
        album_service.assign_videos_to_album(db_session, ids, None)
        assert all(v.album_id is None for v in db_session.query(Video).all())
        # 专辑不存在报错
        with pytest.raises(RuntimeError, match="专辑不存在"):
            album_service.assign_videos_to_album(db_session, ids, 999)

    def test_set_album_api(self, db_session):
        """PUT /videos/{id}/album 同步把单个视频移入专辑 / 移回未归类。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        a = album_service.create_album(db_session, "专辑A")
        v = Video(title="v1", source_type="local")
        db_session.add(v)
        db_session.commit()

        def override_db():
            yield db_session

        app.dependency_overrides[get_db] = override_db
        try:
            client = TestClient(app)
            # 移入专辑
            resp = client.put(f"/videos/{v.id}/album", json={"album_id": a.id})
            assert resp.status_code == 200
            assert resp.json()["album_id"] == a.id
            assert db_session.get(Video, v.id).album_id == a.id
            # 移回未归类
            resp = client.put(f"/videos/{v.id}/album", json={"album_id": None})
            assert resp.status_code == 200
            assert db_session.get(Video, v.id).album_id is None
            # 专辑不存在 → 400
            resp = client.put(f"/videos/{v.id}/album", json={"album_id": 999})
            assert resp.status_code == 400
        finally:
            app.dependency_overrides.clear()


class TestSpaceCache:
    def test_cache_hit_no_network(self, tmp_path, monkeypatch):
        """缓存命中时不发网络请求（yt-dlp 未被调用）。"""
        cache_file = tmp_path / "space_cache.json"
        monkeypatch.setattr(batch_service, "SPACE_CACHE_FILE", cache_file)

        call_count = {"n": 0}

        import yt_dlp

        class FakeYDL:
            def __init__(self, opts):
                call_count["n"] += 1

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [{"id": "BV1", "title": "t", "duration": 60}]}

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        out1 = batch_service.fetch_space_videos("999")
        assert call_count["n"] == 1
        out2 = batch_service.fetch_space_videos("999")
        assert call_count["n"] == 1  # 缓存命中，未再请求
        assert out1 == out2

    def test_cache_expired_refetches(self, tmp_path, monkeypatch):
        """过期缓存重新拉取。"""
        import json as _json

        cache_file = tmp_path / "space_cache.json"
        monkeypatch.setattr(batch_service, "SPACE_CACHE_FILE", cache_file)
        # 写入过期缓存
        cache_file.write_text(
            _json.dumps({"999": {"ts": time.time() - 31 * 60, "videos": [{"id": "OLD"}]}}),
            encoding="utf-8",
        )
        called = {"n": 0}

        import yt_dlp

        class FakeYDL:
            def __init__(self, opts):
                called["n"] += 1

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {"entries": [{"id": "NEW", "title": "t"}]}

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        out = batch_service.fetch_space_videos("999")
        assert called["n"] == 1
        assert out[0]["id"] == "NEW"
