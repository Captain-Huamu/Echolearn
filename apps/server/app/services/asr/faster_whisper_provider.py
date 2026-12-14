"""FasterWhisperProvider：本地 faster-whisper 引擎。

- 模型可选 tiny/base/small/medium/large-v3；本机无 NVIDIA 显卡 → 默认 cpu + small + int8；
- 开启 word_timestamps（词级时间戳）与 VAD 过滤；
- 模型缓存到 data/models/whisper（首次自动下载）；
- 国内网络默认 HF_ENDPOINT=https://hf-mirror.com（设置项 asr.hf_endpoint 可改）。
"""

import logging
import os
from pathlib import Path
from typing import Any

from app.core.paths import MODELS_DIR
from app.services.asr.base import (
    ASRProgressCallback,
    ASRSegment,
    ASRWord,
    BaseASRProvider,
    register_asr_provider,
)

logger = logging.getLogger(__name__)

WHISPER_MODELS_DIR = MODELS_DIR / "whisper"

# 允许的模型大小
AVAILABLE_MODELS = ["tiny", "base", "small", "medium", "large-v3"]


class FasterWhisperProvider(BaseASRProvider):
    """本地 faster-whisper 引擎（CPU/GPU 可配）。"""

    name = "faster-whisper"
    label = "faster-whisper（本地，默认 CPU + small）"

    def __init__(self, model: str = "small", device: str = "cpu", compute_type: str = "int8",
                 hf_endpoint: str = "https://hf-mirror.com", cpu_threads: int | None = None) -> None:
        self.model_size = model if model in AVAILABLE_MODELS else "small"
        self.device = device
        self.compute_type = compute_type
        self.hf_endpoint = hf_endpoint
        # 默认给其他工作（视频播放等）留 2 核：faster-whisper 默认吃满全部 CPU 核，
        # 转写时会挤占视频解码导致背景播放卡顿/被打断
        self.cpu_threads = cpu_threads or max(1, (os.cpu_count() or 4) - 2)
        self._model: Any | None = None  # 延迟加载

    def _ensure_model(self, progress_cb: ASRProgressCallback | None) -> Any:
        """加载模型；首次使用时自动下载（经 HF 镜像），进度以阶段日志反馈。"""
        if self._model is not None:
            return self._model

        # HF 镜像（须在 import faster_whisper / huggingface_hub 下载前设置）
        if self.hf_endpoint:
            os.environ.setdefault("HF_ENDPOINT", self.hf_endpoint)
        # hf-mirror 不支持 xet CAS 协议（401），禁用 xet 走普通 HTTP 下载
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

        WHISPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        # 判断是否已缓存：HF 缓存目录名形如 models--Systran--faster-whisper-<size>，
        # 模型快照在 snapshots/<hash>/model.bin 下，须逐目录判定是否真含 model.bin
        _model_dirs = [d for d in WHISPER_MODELS_DIR.iterdir()
                       if d.is_dir() and d.name.startswith("models--") and self.model_size in d.name]
        cached = any(list(d.rglob("model.bin")) for d in _model_dirs)
        if not cached:
            if progress_cb:
                progress_cb(2.0, f"首次使用，正在下载 {self.model_size} 模型（modelscope 快线，约 30 秒）", None)
            self._download_from_modelscope()
            _model_dirs = [d for d in WHISPER_MODELS_DIR.iterdir()
                           if d.is_dir() and d.name.startswith("models--") and self.model_size in d.name]
            cached = any(list(d.rglob("model.bin")) for d in _model_dirs)

        from faster_whisper import WhisperModel

        logger.info(
            "加载 Whisper 模型：%s（device=%s, compute_type=%s, 缓存=%s）",
            self.model_size, self.device, self.compute_type, WHISPER_MODELS_DIR,
        )
        self._model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
            download_root=str(WHISPER_MODELS_DIR),
            cpu_threads=self.cpu_threads,
            # 模型已随依赖包打包在本地缓存时，完全离线加载，绝不联网检查/下载
            local_files_only=cached,
        )
        if progress_cb:
            progress_cb(8.0, "模型加载完成", None)
        return self._model

    def _download_from_modelscope(self) -> None:
        """从 modelscope（国内快线，实测 ~16MB/s，远快于 HF 镜像的 ~0.3MB/s）下载模型，
        并按 huggingface_hub 缓存结构落盘，供 local_files_only 离线加载。"""
        import urllib.request
        repo = f"Systran/faster-whisper-{self.model_size}"
        files = ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"]
        snapshot = "modelscope-master"
        target = WHISPER_MODELS_DIR / f"models--Systran--faster-whisper-{self.model_size}"
        snap = target / "snapshots" / snapshot
        snap.mkdir(parents=True, exist_ok=True)
        for name in files:
            url = f"https://modelscope.cn/models/{repo}/resolve/master/{name}"
            dst = snap / name
            if dst.exists() and name != "model.bin":
                continue  # 小文件已存在则跳过，重新下载大模型即可
            logger.info("从 modelscope 下载模型文件 %s", name)
            req = urllib.request.Request(url, headers={"User-Agent": "EchoLearn"})
            with urllib.request.urlopen(req, timeout=600) as resp, open(dst, "wb") as out:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
        # 写 refs/main 指向快照，让 huggingface_hub 离线识别
        refs = target / "refs"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "main").write_text(snapshot)

    def transcribe(
        self,
        audio_path: str,
        language: str = "en",
        model: str = "",
        progress_cb: ASRProgressCallback | None = None,
        should_cancel: Any | None = None,
    ) -> list[ASRSegment]:
        """转写音频，按已处理时长估算进度。should_cancel 返回 True 时在句边界取消。"""
        if model and model != self.model_size:
            # 请求了不同模型：重建（不覆盖默认实例缓存策略，简单处理）
            self.model_size = model if model in AVAILABLE_MODELS else self.model_size
            self._model = None

        whisper = self._ensure_model(progress_cb)

        # 用音频总时长估算进度
        duration = _audio_duration(audio_path)

        segments_iter, info = whisper.transcribe(
            audio_path,
            language=language,
            word_timestamps=True,
            vad_filter=True,  # VAD 过滤静音段
        )
        logger.info("Whisper 识别语言：%s（置信度 %.2f）", info.language, info.language_probability)

        results: list[ASRSegment] = []
        for seg in segments_iter:
            # 取消检查（句边界优雅退出）
            if should_cancel is not None and should_cancel():
                from app.tasks.manager import TaskCancelledError

                raise TaskCancelledError()
            words = [
                ASRWord(word=w.word, start=w.start, end=w.end, probability=w.probability)
                for w in (seg.words or [])
            ]
            results.append(ASRSegment(start=seg.start, end=seg.end, text=seg.text, words=words))
            if progress_cb and duration > 0:
                # 转写进度：8%（模型就绪）→ 95%，按已处理音频时长估算
                percent = 8.0 + min(seg.end / duration, 1.0) * 87.0
                progress_cb(percent, f"转写中（已处理 {int(seg.end)}s/{int(duration)}s）", None)

        logger.info("转写完成：%d 句", len(results))
        return results


def _audio_duration(audio_path: str) -> float:
    """ffprobe 读音频时长（秒）；失败返回 0（进度条退化为不定量）。"""
    import subprocess

    from app.core.ffmpeg import get_ffprobe

    try:
        proc = subprocess.run(
            [get_ffprobe(), "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", audio_path],
            capture_output=True, text=True, timeout=30,
        )
        return float(proc.stdout.strip() or 0)
    except (subprocess.SubprocessError, ValueError):
        return 0.0


def create_default_provider() -> FasterWhisperProvider:
    """按当前设置创建 provider 实例（转写任务每次新建以应用最新设置）。"""
    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        return FasterWhisperProvider(
            model=get_setting(db, "asr.model"),
            device=get_setting(db, "asr.device"),
            compute_type=get_setting(db, "asr.compute_type"),
            hf_endpoint=get_setting(db, "asr.hf_endpoint"),
        )
    finally:
        db.close()


# 注册默认实例（设置页列表展示用；实际转写用 create_default_provider 按最新设置实例化）
register_asr_provider(FasterWhisperProvider())
