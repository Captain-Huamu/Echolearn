"""鲁棒性测试：关键失败路径（记录缺失/文件缺失 → 4xx 而非 5xx 或静默）。"""

import pytest
from fastapi.testclient import TestClient

from app.models import Base, Video
from app.models.database import SessionLocal, engine


@pytest.fixture()
def client():
    Base.metadata.create_all(engine)
    from app.main import app

    with TestClient(app) as c:
        yield c


def _mk_video(file_path=None):
    db = SessionLocal()
    v = Video(title="t", source_type="local", file_path=file_path)
    db.add(v)
    db.commit()
    db.refresh(v)
    vid = v.id
    db.close()
    return vid


def test_video_file_missing_video_404(client):
    """视频记录不存在 → 404（前端据此触发 onError，而不是 500 或挂起）。"""
    assert client.get("/videos/99999/file").status_code == 404


def test_video_file_no_path_404(client):
    vid = _mk_video(file_path=None)
    assert client.get(f"/videos/{vid}/file").status_code == 404


def test_video_file_missing_on_disk_404(client, tmp_path):
    vid = _mk_video(file_path=str(tmp_path / "nope.mp4"))
    assert client.get(f"/videos/{vid}/file").status_code == 404


def test_video_file_exists_200(client, tmp_path):
    f = tmp_path / "ok.mp4"
    f.write_bytes(b"fake-video-bytes")
    vid = _mk_video(file_path=str(f))
    r = client.get(f"/videos/{vid}/file")
    assert r.status_code == 200
    assert r.content == b"fake-video-bytes"


def test_video_detail_missing_404(client):
    """视频详情端点对不存在记录返回 404。"""
    assert client.get("/videos/99999").status_code == 404
