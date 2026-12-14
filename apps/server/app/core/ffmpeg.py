"""ffmpeg / ffprobe 路径探测。

探测顺序：
1. 环境变量 ECHOLEARN_FFMPEG_PATH 指定的 bin 目录（可选覆盖）；
2. 项目内便携目录 tools/ffmpeg/bin（setup 脚本下载的便携版）；
3. 系统 PATH；
4. winget 安装目录（%LOCALAPPDATA%/Microsoft/WinGet/Packages/Gyan.FFmpeg*/ffmpeg-*/bin）。

解析结果缓存并写日志；找不到时抛错并给出安装提示，不静默失败。
"""

import glob
import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

_ffmpeg_path: str | None = None
_ffprobe_path: str | None = None


def _candidate_dirs() -> list[Path]:
    """按优先级返回可能的 ffmpeg bin 目录列表。"""
    dirs: list[Path] = []

    # 1. 环境变量显式指定
    env_dir = os.environ.get("ECHOLEARN_FFMPEG_PATH")
    if env_dir:
        dirs.append(Path(env_dir))

    # 2. 项目内便携目录 tools/ffmpeg/bin（setup 脚本下载的便携版）
    dirs.append(Path(__file__).resolve().parents[4] / "tools" / "ffmpeg" / "bin")

    # 3. PATH（shutil.which 处理）
    if shutil.which("ffmpeg"):
        which_path = Path(shutil.which("ffmpeg") or "").parent
        dirs.append(which_path)

    # 4. winget 安装目录（Gyan.FFmpeg）
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if local_appdata:
        pattern = str(
            Path(local_appdata)
            / "Microsoft"
            / "WinGet"
            / "Packages"
            / "Gyan.FFmpeg*"
            / "ffmpeg-*"
            / "bin"
        )
        for match in sorted(glob.glob(pattern), reverse=True):  # 版本号降序，取最新
            dirs.append(Path(match))

    return dirs


def resolve_ffmpeg() -> tuple[str, str]:
    """解析 ffmpeg 与 ffprobe 的绝对路径，结果缓存。

    Returns:
        (ffmpeg_path, ffprobe_path)

    Raises:
        RuntimeError: 两个工具任一找不到时抛出，附安装提示。
    """
    global _ffmpeg_path, _ffprobe_path
    if _ffmpeg_path and _ffprobe_path:
        return _ffmpeg_path, _ffprobe_path

    exe = ".exe" if os.name == "nt" else ""
    for directory in _candidate_dirs():
        ffmpeg = directory / f"ffmpeg{exe}"
        ffprobe = directory / f"ffprobe{exe}"
        if ffmpeg.exists() and ffprobe.exists():
            _ffmpeg_path, _ffprobe_path = str(ffmpeg), str(ffprobe)
            logger.info("ffmpeg 解析成功: %s", _ffmpeg_path)
            logger.info("ffprobe 解析成功: %s", _ffprobe_path)
            return _ffmpeg_path, _ffprobe_path

    raise RuntimeError(
        "未找到 ffmpeg/ffprobe。请安装（winget install Gyan.FFmpeg）并重启终端使 PATH 生效，"
        "或设置环境变量 ECHOLEARN_FFMPEG_PATH 指向 ffmpeg 的 bin 目录。"
    )


def get_ffmpeg() -> str:
    return resolve_ffmpeg()[0]


def get_ffprobe() -> str:
    return resolve_ffmpeg()[1]
