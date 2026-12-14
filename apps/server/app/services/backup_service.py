"""数据备份与恢复（阶段 8）。

- 导出：data/ 打 zip（数据库、字幕、配置、exports；可选排除 videos/audio 大文件，models 默认排除——可重新下载）
- 导入：上传 zip 恢复；恢复前自动把当前数据库备份到 data/backups/
"""

import logging
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# 始终包含的项（相对 data/）
_ALWAYS_INCLUDE = ("echolearn.db", "config.json", "exports", "subtitles")
# 可选包含（大文件）
_MEDIA_DIRS = ("videos", "audio")
# 永不包含（可重新下载的模型缓存、日志、备份自身）
_EXCLUDE_DIRS = ("models", "logs", "backups")


def export_backup(data_dir: Path, include_media: bool = False) -> Path:
    """打包 data/ 为 zip，返回文件路径（存 data/backups/）。"""
    backups_dir = data_dir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    out = backups_dir / f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"

    include_media = bool(include_media)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(data_dir.iterdir()):
            if item.name in _EXCLUDE_DIRS:
                continue
            if item.name in _MEDIA_DIRS and not include_media:
                continue
            if item.is_file() and (item.name in _ALWAYS_INCLUDE or item.name == "echolearn.db"):
                zf.write(item, item.name)
            elif item.is_dir():
                for f in item.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(data_dir))
    logger.info("备份导出完成：%s（含媒体=%s）", out, include_media)
    return out


def import_backup(zip_path: Path, data_dir: Path) -> dict[str, str]:
    """从 zip 恢复 data/；恢复前自动备份当前数据库。

    Returns:
        {"restored_from": zip 名, "previous_db_backup": 自动备份路径}
    """
    # 1. 恢复前自动备份当前数据库
    prev_backup = ""
    current_db = data_dir / "echolearn.db"
    backups_dir = data_dir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    if current_db.exists():
        prev = backups_dir / f"pre_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        shutil.copy2(current_db, prev)
        prev_backup = str(prev)
        logger.info("恢复前已自动备份当前数据库：%s", prev)

    # 2. 解压恢复（zip 内为相对 data/ 的路径）
    with zipfile.ZipFile(zip_path, "r") as zf:
        # 安全校验：拒绝路径穿越
        for name in zf.namelist():
            if ".." in Path(name).parts:
                raise RuntimeError(f"备份包包含非法路径：{name}")
        zf.extractall(data_dir)
    logger.info("备份恢复完成：%s → %s", zip_path, data_dir)
    return {"restored_from": zip_path.name, "previous_db_backup": prev_backup}
