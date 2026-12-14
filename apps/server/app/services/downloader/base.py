"""下载器抽象基类与注册表（架构原则第 1 条：插件化/接口化）。

新增平台时：继承 BaseDownloader 实现三个方法，然后调用 register_downloader 注册即可，
不需要改动核心代码。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class VideoInfo:
    """fetch_info 返回的统一视频信息结构。"""

    url: str
    title: str
    duration: float | None = None          # 秒
    cover: str | None = None               # 封面图 URL
    # 分 P 列表：[{"index": 1, "title": "...", "duration": 秒}, ...]，单视频为单元素列表
    parts: list[dict[str, Any]] = field(default_factory=list)
    # 可用清晰度：["1080P", "720P", ...]
    formats: list[str] = field(default_factory=list)
    # 可用字幕语言：["zh-CN", "en", "ai-zh", ...]
    subtitles: list[str] = field(default_factory=list)
    # UP 主信息（B 站；本地导入为空）
    uploader_mid: str | None = None
    uploader_name: str | None = None
    # 提示信息（如「该视频需要登录/cookies 才能获取高清」）
    notice: str = ""


@dataclass
class DownloadOptions:
    """下载选项。"""

    part_index: int = 1              # 分 P 序号（从 1 开始）
    quality: str = ""                # 清晰度标识，空为默认最佳
    cookies_path: str | None = None  # cookies.txt 路径（可选）
    output_dir: str = ""             # 输出目录（data/videos/{video_id}/）


# 进度回调：fn(percent: float, stage: str, log: str | None)
ProgressCallback = Callable[[float, str, str | None], None]


class BaseDownloader(ABC):
    """下载器抽象基类。"""

    #: 平台标识（如 "bilibili"）
    name: str = ""

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """判断该下载器能否处理此 URL/BV 号/短链。"""

    @abstractmethod
    def fetch_info(self, url: str, cookies_path: str | None = None) -> VideoInfo:
        """获取视频元信息（不下载）。"""

    @abstractmethod
    def download(
        self,
        url: str,
        options: DownloadOptions,
        progress_cb: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """下载视频与可用字幕。

        Returns:
            {"file_path": 视频路径, "subtitle_files": [字幕文件路径...], "title": 标题,
             "duration": 秒, "cover_url": 封面URL}
        """


# ---------- 注册表 ----------

_REGISTRY: list[BaseDownloader] = []


def register_downloader(downloader: BaseDownloader) -> None:
    """注册下载器实例。"""
    _REGISTRY.append(downloader)


def find_downloader(url: str) -> BaseDownloader | None:
    """按注册顺序找到第一个能处理该 URL 的下载器。"""
    for d in _REGISTRY:
        if d.can_handle(url):
            return d
    return None
