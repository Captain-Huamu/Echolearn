"""专辑服务：UP 主自动归类 + 手动专辑 CRUD。"""

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Album, Video

logger = logging.getLogger(__name__)


def get_or_create_uploader_album(db: Session, mid: str, name: str | None) -> Album:
    """按 UP 主 mid 取或建「UP 主专辑」（专辑名=昵称）。

    命名规则：
    - 首次创建：用 UP 主昵称命名（拿不到昵称则占位「UP主 {mid}」）；
    - 之后：只把**占位名**补齐为真实昵称，用户手动改过的名字一律不覆盖。
    """
    album = db.scalar(select(Album).where(Album.uploader_mid == mid, Album.kind == "uploader"))
    if album is None:
        album = Album(name=name or f"UP主 {mid}", kind="uploader", uploader_mid=mid)
        db.add(album)
        db.commit()
        db.refresh(album)
        logger.info("自动创建 UP 主专辑：%s（mid=%s）", album.name, mid)
    elif name and album.name == f"UP主 {mid}":
        # 补齐占位名（此前创建时没拿到昵称），不覆盖用户手动改名
        album.name = name
        db.commit()
        logger.info("UP 主专辑占位名补齐：%s（mid=%s）", album.name, mid)
    return album


def assign_uploader_album(db: Session, video: Video) -> None:
    """B 站视频按 uploader_mid 自动建/挂专辑。"""
    if not video.uploader_mid:
        return
    album = get_or_create_uploader_album(db, video.uploader_mid, video.uploader_name)
    if video.album_id != album.id:
        video.album_id = album.id
        db.commit()


def list_albums(db: Session) -> list[dict[str, Any]]:
    """专辑列表（含视频数）。"""
    albums = db.scalars(select(Album).order_by(Album.created_at)).all()
    counts = dict(
        db.execute(
            select(Video.album_id, func.count(Video.id)).group_by(Video.album_id)
        ).all()
    )
    return [
        {
            "id": a.id,
            "name": a.name,
            "kind": a.kind,
            "uploader_mid": a.uploader_mid,
            "video_count": counts.get(a.id, 0),
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in albums
    ]


def create_album(db: Session, name: str) -> Album:
    name = name.strip()
    if not name:
        raise RuntimeError("专辑名不能为空")
    album = Album(name=name, kind="manual")
    db.add(album)
    db.commit()
    db.refresh(album)
    return album


def rename_album(db: Session, album_id: int, name: str) -> Album:
    album = db.get(Album, album_id)
    if album is None:
        raise RuntimeError(f"专辑不存在：{album_id}")
    album.name = name.strip() or album.name
    db.commit()
    db.refresh(album)
    return album


def delete_album(db: Session, album_id: int) -> None:
    """删除专辑（不删视频，只解除归类）。"""
    album = db.get(Album, album_id)
    if album is None:
        raise RuntimeError(f"专辑不存在：{album_id}")
    for v in db.scalars(select(Video).where(Video.album_id == album_id)).all():
        v.album_id = None
    db.delete(album)
    db.commit()


def assign_videos_to_album(db: Session, video_ids: list[int], album_id: int | None) -> int:
    """把视频移入专辑（album_id=None 表示未归类）。返回移动数量。"""
    if album_id is not None and db.get(Album, album_id) is None:
        raise RuntimeError(f"专辑不存在：{album_id}")
    count = 0
    for vid in video_ids:
        v = db.get(Video, vid)
        if v is not None:
            v.album_id = album_id
            count += 1
    db.commit()
    return count
