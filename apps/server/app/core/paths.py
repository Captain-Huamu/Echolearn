"""路径管理：统一解析项目内各数据目录。"""

import os
import sys
from pathlib import Path

# 本文件位于 echolearn/apps/server/app/core/paths.py
# 向上 5 级即为项目根目录 echolearn/
PROJECT_ROOT: Path = Path(__file__).resolve().parents[4]
SERVER_ROOT: Path = PROJECT_ROOT / "apps" / "server"


def _resolve_data_dir() -> Path:
    """数据目录解析顺序：ECHOLEARN_DATA_DIR 环境变量 > 项目内 data/。

    生产模式（PyInstaller 打包）下由 Electron 主进程设置 ECHOLEARN_DATA_DIR
    指向用户数据目录（如 %APPDATA%/EchoLearn/data），避免写入安装目录。
    """
    env = os.environ.get("ECHOLEARN_DATA_DIR")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        # 兜底：exe 同级的 data/（不应走到——Electron 会设置环境变量）
        return Path(sys.executable).parent / "data"
    return PROJECT_ROOT / "data"


DATA_DIR: Path = _resolve_data_dir()

# data 下的各子目录
VIDEOS_DIR: Path = DATA_DIR / "videos"
AUDIO_DIR: Path = DATA_DIR / "audio"
SUBTITLES_DIR: Path = DATA_DIR / "subtitles"
MODELS_DIR: Path = DATA_DIR / "models"
LOGS_DIR: Path = DATA_DIR / "logs"

# 关键文件
CONFIG_JSON_PATH: Path = DATA_DIR / "config.json"
DATABASE_PATH: Path = DATA_DIR / "echolearn.db"
ENV_PATH: Path = SERVER_ROOT / ".env"


def to_rel(path: str | None) -> str | None:
    """绝对路径 → 相对 DATA_DIR 的路径（posix 分隔符），免疫数据目录迁移。

    - 已是相对路径 / None / 空串：原样返回
    - DATA_DIR 之外的路径（引用模式的本地导入等）：保留绝对路径（无法相对化）
    - 不同盘符（relpath 会抛 ValueError）：保留原值
    """
    if not path:
        return path
    p = Path(path)
    if not p.is_absolute():
        return path
    try:
        return p.relative_to(DATA_DIR).as_posix()
    except ValueError:
        return path  # DATA_DIR 之外（引用模式原文件）：保持绝对


def to_abs(path: str | None) -> str | None:
    """相对 DATA_DIR 的路径 → 绝对路径；已是绝对路径 / None / 空串原样返回。"""
    if not path:
        return path
    p = Path(path)
    if p.is_absolute():
        return path
    return str(DATA_DIR / p)


def ensure_data_dirs() -> None:
    """确保运行时所需的数据目录全部存在。"""
    for directory in (DATA_DIR, VIDEOS_DIR, AUDIO_DIR, SUBTITLES_DIR, MODELS_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)
