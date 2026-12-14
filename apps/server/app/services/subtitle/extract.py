"""内嵌字幕轨提取工具（ffprobe 探测 + ffmpeg 提取）。

解析功能已迁移到 parser.py（阶段 3：SubtitleParser 抽象基类 + 注册表）；
本模块保留阶段 2 的解析函数作为兼容包装，接口不变。
"""

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from app.core.ffmpeg import get_ffmpeg, get_ffprobe
from app.services.subtitle import parser as _parser

logger = logging.getLogger(__name__)

# 可复制提取的字幕编码 → 输出扩展名
_SUBTITLE_CODECS: dict[str, str] = {
    "subrip": ".srt",
    "srt": ".srt",
    "webvtt": ".vtt",
    "ass": ".ass",
    "ssa": ".ssa",
    "mov_text": ".srt",
}


def probe_subtitle_streams(video_path: str) -> list[dict[str, Any]]:
    """ffprobe 探测字幕轨，返回 [{index, codec, language}, ...]。"""
    cmd = [
        get_ffprobe(),
        "-v", "error",
        "-select_streams", "s",
        "-show_entries", "stream=index,codec_name:stream_tags=language,title",
        "-of", "json",
        video_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 探测字幕轨失败：{proc.stderr[-500:]}")
    data = json.loads(proc.stdout or "{}")
    streams: list[dict[str, Any]] = []
    for s in data.get("streams", []):
        codec = (s.get("codec_name") or "").lower()
        streams.append(
            {
                "index": s.get("index"),
                "codec": codec,
                "language": (s.get("tags") or {}).get("language", "und"),
                "extractable": codec in _SUBTITLE_CODECS,
            }
        )
    return streams


def extract_subtitle_stream(video_path: str, stream_index: int, codec: str, out_dir: Path) -> Path:
    """用 ffmpeg 把指定字幕轨提取为原始文件。"""
    ext = _SUBTITLE_CODECS.get(codec, ".srt")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"embedded_stream{stream_index}{ext}"
    cmd = [
        get_ffmpeg(), "-y", "-i", video_path,
        "-map", f"0:{stream_index}",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"提取字幕轨 {stream_index} 失败：{proc.stderr[-500:]}")
    logger.info("内嵌字幕轨 %d 已提取：%s", stream_index, out_path)
    return out_path


# ---------- 兼容包装：解析已迁移到 parser.py ----------

def parse_subtitle_file(path: str) -> list[dict[str, Any]]:
    """解析字幕文件（兼容接口）：失败返回空列表。"""
    return _parser.parse_subtitle_safe(path)


def parse_srt(path: str) -> list[dict[str, Any]]:
    """兼容接口：解析 SRT/VTT。"""
    from app.services.subtitle.parser import SrtParser

    return SrtParser().parse_file(path)


def parse_bilibili_json(path: str) -> list[dict[str, Any]]:
    """兼容接口：解析 B 站 CC 字幕 JSON。"""
    from app.services.subtitle.parser import BilibiliJsonParser

    return BilibiliJsonParser().parse_file(path)


def parse_json3(path: str) -> list[dict[str, Any]]:
    """兼容接口：解析 json3 字幕。"""
    from app.services.subtitle.parser import Json3Parser

    return Json3Parser().parse_file(path)
