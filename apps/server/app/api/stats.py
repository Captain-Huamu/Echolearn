"""统计与备份 API（阶段 8）。"""

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.paths import DATA_DIR
from app.models.database import get_db
from app.services import backup_service
from app.services.stats_service import compute_overview

stats_router = APIRouter(tags=["stats"])
backup_router = APIRouter(prefix="/backup", tags=["backup"])


@stats_router.get("/stats/overview")
async def stats_overview(days: int = 90, db: Session = Depends(get_db)) -> dict:
    """统计总览：趋势/热力图数据、连续打卡、今日进度、易错词 top10。"""
    days = max(7, min(365, days))
    return compute_overview(db, days)


@backup_router.post("/export")
async def backup_export(include_media: bool = False) -> dict:
    """导出 data/ 为 zip（可选含视频/音频大文件），返回下载路径（专用端点，不经静态 /media）。"""
    path = backup_service.export_backup(DATA_DIR, include_media)
    return {"file": str(path), "download": f"/backup/download/{path.name}"}


@backup_router.get("/download/{filename}")
async def backup_download(filename: str) -> FileResponse:
    """下载备份 zip（专用端点，校验文件名，不通过静态 /media 暴露备份目录）。"""
    if Path(filename).name != filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法文件名")
    path = DATA_DIR / "backups" / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="备份不存在")
    return FileResponse(path, filename=filename)


@backup_router.post("/import")
async def backup_import(file: UploadFile) -> dict:
    """上传 zip 恢复 data/（恢复前自动备份当前数据库）。"""
    if not file.filename or not file.filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="请上传 zip 备份包")
    # 先存临时文件再恢复
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        tmp.write(await file.read())
        tmp_path = Path(tmp.name)
    try:
        result = backup_service.import_backup(tmp_path, DATA_DIR)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)
    return result
