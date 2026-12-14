"""专辑 API + cookies.txt 上传。"""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.paths import DATA_DIR
from app.models.database import get_db
from app.services import album_service

router = APIRouter(tags=["albums"])

COOKIES_PATH = DATA_DIR / "cookies.txt"


class AlbumCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class AlbumRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class UploaderAlbumCreate(BaseModel):
    uploader_mid: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=200)


@router.get("/albums")
async def list_albums(db: Session = Depends(get_db)) -> list[dict]:
    """专辑列表（含视频数）。"""
    return album_service.list_albums(db)


@router.post("/albums")
async def create_album(req: AlbumCreate, db: Session = Depends(get_db)) -> dict:
    try:
        a = album_service.create_album(db, req.name)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": a.id, "name": a.name, "kind": a.kind}


@router.post("/albums/uploader")
async def create_uploader_album(req: UploaderAlbumCreate, db: Session = Depends(get_db)) -> dict:
    """按 UP 主创建/复用「UP 主专辑」（kind=uploader，后续该 UP 主视频自动归入）。"""
    if not req.uploader_mid:
        raise HTTPException(status_code=400, detail="缺少 UP 主 mid")
    a = album_service.get_or_create_uploader_album(db, req.uploader_mid, req.name)
    return {"id": a.id, "name": a.name, "kind": a.kind}


@router.put("/albums/{album_id}")
async def rename_album(album_id: int, req: AlbumRename, db: Session = Depends(get_db)) -> dict:
    try:
        a = album_service.rename_album(db, album_id, req.name)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"id": a.id, "name": a.name}


@router.delete("/albums/{album_id}")
async def delete_album(album_id: int, db: Session = Depends(get_db)) -> dict:
    """删除专辑（不删视频，只解除归类）。"""
    try:
        album_service.delete_album(db, album_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": album_id}


# ---------- cookies.txt ----------

@router.post("/settings/cookies")
async def upload_cookies(file: UploadFile) -> dict:
    """上传 B 站 cookies.txt（存 data/cookies.txt，下载与空间拉取自动使用）。"""
    if not file.filename or not file.filename.endswith(".txt"):
        raise HTTPException(status_code=400, detail="请上传 cookies.txt 文件")
    content = await file.read()
    COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
    COOKIES_PATH.write_bytes(content)
    return {"saved": str(COOKIES_PATH), "size": len(content)}


@router.get("/settings/cookies/status")
async def cookies_status() -> dict:
    """cookies.txt 是否已配置。"""
    return {"configured": COOKIES_PATH.exists(), "path": str(COOKIES_PATH) if COOKIES_PATH.exists() else None}


@router.delete("/settings/cookies")
async def delete_cookies() -> dict:
    if COOKIES_PATH.exists():
        COOKIES_PATH.unlink()
    return {"deleted": True}


# ---------- B 站扫码登录（批次 E） ----------

@router.post("/auth/bilibili/qrcode")
async def bilibili_qrcode() -> dict:
    """生成 B 站扫码登录二维码（返回 png base64 + qrcode_key）。"""
    from app.services import bilibili_login

    try:
        return bilibili_login.generate_qrcode()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"生成二维码失败：{exc}") from exc


@router.get("/auth/bilibili/poll")
async def bilibili_poll(qrcode_key: str) -> dict:
    """轮询扫码状态（waiting/scanned/success/expired/failed）。"""
    from app.services import bilibili_login

    return bilibili_login.poll_qrcode(qrcode_key)
