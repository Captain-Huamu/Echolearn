"""B 站下载器：基于 yt-dlp 的 Python API。

支持：BV 号、完整链接、b23.tv 短链、分 P 选择、清晰度选择、cookies.txt；
下载视频的同时尝试获取全部 CC 字幕（中文 / 英文 / AI 字幕）。
"""

import logging
import re
from pathlib import Path
from typing import Any

import yt_dlp

from app.services.downloader.base import (
    BaseDownloader,
    DownloadOptions,
    ProgressCallback,
    VideoInfo,
    register_downloader,
)

logger = logging.getLogger(__name__)

# B 站常见清晰度代码 → 展示名（yt-dlp format note）
_QUALITY_LABELS = ["127", "120", "116", "112", "80", "64", "32", "16"]

_BV_PATTERN = re.compile(r"^(BV[0-9A-Za-z]{10})$")
# 从任意文本（完整链接/带追踪参数/短链展开结果）中正则提取 BV 号
_BV_SEARCH = re.compile(r"BV[0-9A-Za-z]{10}(?![0-9A-Za-z])")
_BILI_HOSTS = ("bilibili.com", "b23.tv")


def extract_bvid(text: str | None) -> str | None:
    """从任意 B 站链接/纯 BV 字符串中提取 BV 号；取不到返回 None。

    兼容：完整链接、带 ?spm_id_from 等追踪参数的链接、纯 BV 号。
    b23.tv 短链本身不含 BV，需先展开（见 library_service.resolve_bvid）。
    """
    if not text:
        return None
    m = _BV_SEARCH.search(text)
    return m.group(0) if m else None


class BilibiliDownloader(BaseDownloader):
    """B 站视频下载器。"""

    name = "bilibili"

    # ---------- 工具 ----------

    @staticmethod
    def _normalize_url(url: str) -> str:
        """把 BV 号规范化为完整链接；其他形式原样返回（yt-dlp 会解析 b23.tv）。"""
        url = url.strip()
        m = _BV_PATTERN.match(url)
        if m:
            return f"https://www.bilibili.com/video/{m.group(1)}/"
        return url

    def can_handle(self, url: str) -> bool:
        url = url.strip()
        return bool(_BV_PATTERN.match(url)) or any(h in url for h in _BILI_HOSTS)

    def _base_opts(self, cookies_path: str | None = None) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": False,
            "restrictfilenames": False,
            "sleep_requests": 1.5,  # 风控缓解：请求间隔
        }
        # cookies：显式传入 > 设置页上传的 data/cookies.txt
        effective = cookies_path
        if not effective:
            from app.services.batch_service import default_cookies_path

            effective = default_cookies_path()
        if effective and Path(effective).exists():
            opts["cookiefile"] = effective
        return opts

    # ---------- 元信息 ----------

    def fetch_info(self, url: str, cookies_path: str | None = None) -> VideoInfo:
        """获取标题、时长、封面、分 P 列表、可用清晰度、可用字幕。"""
        url = self._normalize_url(url)
        opts = self._base_opts(cookies_path)
        opts["extract_flat"] = False
        opts["skip_download"] = True
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        # 分 P：entries 存在则为多 P
        parts: list[dict[str, Any]] = []
        entries = info.get("entries")
        if entries:
            for i, entry in enumerate(entries, start=1):
                if entry is None:
                    continue
                parts.append(
                    {
                        "index": i,
                        "title": entry.get("title", f"P{i}"),
                        "duration": entry.get("duration"),
                    }
                )
        else:
            parts.append(
                {"index": 1, "title": info.get("title", ""), "duration": info.get("duration")}
            )

        # 清晰度：汇总各 format 的 format_note/height
        formats: set[str] = set()
        target = entries[0] if entries else info
        for f in target.get("formats") or []:
            note = f.get("format_note")
            height = f.get("height")
            if note and note != "unknown":
                formats.add(note)
            elif height:
                formats.add(f"{height}P")

        # 字幕：subtitles（CC）+ automatic_captions（AI 字幕）
        subtitles = sorted(
            set((target.get("subtitles") or {}).keys())
            | set((target.get("automatic_captions") or {}).keys())
        )

        notice = ""
        effective_cookies = cookies_path
        if not effective_cookies:
            from app.services.batch_service import default_cookies_path

            effective_cookies = default_cookies_path()
        if not (effective_cookies and Path(effective_cookies).exists()):
            notice = "未登录 B 站，可能只能下载低清晰度；需要高清/会员字幕请扫码登录"

        return VideoInfo(
            url=url,
            title=info.get("title", ""),
            duration=info.get("duration"),
            cover=info.get("thumbnail"),
            parts=parts,
            formats=sorted(formats),
            subtitles=list(subtitles),
            notice=notice,
            uploader_mid=str(info.get("uploader_id") or info.get("channel_id") or "") or None,
            uploader_name=info.get("uploader") or None,
        )

    # ---------- 下载 ----------

    def download(
        self,
        url: str,
        options: DownloadOptions,
        progress_cb: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """下载指定分 P 的视频与全部可用字幕到 options.output_dir。"""
        url = self._normalize_url(url)
        output_dir = Path(options.output_dir)
        subs_dir = output_dir / "subs"
        subs_dir.mkdir(parents=True, exist_ok=True)

        def hook(d: dict[str, Any]) -> None:
            """yt-dlp 进度钩子 → 任务系统回调。"""
            if not progress_cb:
                return
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes", 0)
                percent = downloaded / total * 100 if total else 0.0
                progress_cb(percent, "下载视频中", None)
            elif d.get("status") == "finished":
                progress_cb(95.0, "下载完成，整理文件中", None)

        opts: dict[str, Any] = {
            **self._base_opts(options.cookies_path),
            "outtmpl": str(output_dir / "video.%(ext)s"),
            # 优先 mp4 容器，清晰度按选项限制高度
            "format": self._build_format_selector(options.quality),
            "merge_output_format": "mp4",
            # 网络中断中继：续传（.part）+ 整片/分片重试，避免断网直接失败
            "continuedl": True,
            "retries": 10,
            "fragment_retries": 10,
            # 下载全部 CC 字幕 + AI 自动字幕，保存原始文件（json/xml/vtt 都保留）
            "writesubtitles": True,
            "writeautomaticsub": True,
            "allsubtitles": True,
            "subtitlesformat": "json3/srv3/vtt/best",
            "progress_hooks": [hook],
            "ffmpeg_location": str(Path(self._ffmpeg_dir())),
        }
        # 分 P 选择（playlist_items 从 1 开始）
        opts["playlist_items"] = str(options.part_index)

        logger.info("开始下载：%s（分P=%s，清晰度=%s）", url, options.part_index, options.quality or "默认")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)

        # 分 P 时 extract_info 返回 playlist，取目标分 P 的 entry
        entry = info
        if info.get("entries"):
            entries = [e for e in info["entries"] if e]
            idx = min(options.part_index, len(entries)) - 1
            entry = entries[idx]

        # 定位视频文件
        video_path = self._locate_video_file(output_dir)
        # 收集字幕原始文件并移入 subs/
        subtitle_files = self._collect_subtitle_files(output_dir, subs_dir)

        if progress_cb:
            progress_cb(100.0, "下载完成", f"字幕文件 {len(subtitle_files)} 个")

        return {
            "file_path": str(video_path),
            "subtitle_files": subtitle_files,
            "title": entry.get("title") or info.get("title", ""),
            "duration": entry.get("duration") or info.get("duration"),
            "cover_url": entry.get("thumbnail") or info.get("thumbnail"),
            "uploader_mid": str(info.get("uploader_id") or info.get("channel_id") or "") or None,
            "uploader_name": info.get("uploader") or None,
        }

    @staticmethod
    def _build_format_selector(quality: str) -> str:
        """根据清晰度选项构造 yt-dlp format 选择器。"""
        m = re.search(r"(\d{3,4})[Pp]", quality or "")
        if m:
            height = m.group(1)
            return f"bestvideo[height<={height}]+bestaudio/best[height<={height}]/best"
        return "bestvideo+bestaudio/best"

    @staticmethod
    def _ffmpeg_dir() -> str:
        """返回 ffmpeg bin 目录（yt-dlp 合并音视频需要）。"""
        from app.core.ffmpeg import get_ffmpeg

        return str(Path(get_ffmpeg()).parent)

    @staticmethod
    def _locate_video_file(output_dir: Path) -> Path:
        """在输出目录中找到下载的视频文件（排除字幕文件）。"""
        for ext in (".mp4", ".mkv", ".webm", ".flv"):
            candidates = sorted(output_dir.glob(f"video*{ext}"))
            if candidates:
                return candidates[0]
        raise RuntimeError(f"下载完成后未在 {output_dir} 找到视频文件")

    @staticmethod
    def _collect_subtitle_files(output_dir: Path, subs_dir: Path) -> list[str]:
        """把 yt-dlp 下载的字幕文件（video.*.json3/vtt/srv3 等）归入 subs/ 目录。"""
        subtitle_files: list[str] = []
        sub_exts = (".json3", ".srv3", ".srv2", ".srv1", ".vtt", ".srt", ".ass", ".ttml")
        for f in sorted(output_dir.glob("video*.*")):
            if f.suffix.lower() in sub_exts:
                target = subs_dir / f.name
                f.replace(target)
                subtitle_files.append(str(target))
        return subtitle_files


# 注册到下载器注册表
register_downloader(BilibiliDownloader())
