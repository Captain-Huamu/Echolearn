"""OpenAIWhisperProvider：云端 OpenAI 兼容音频转写接口（audio transcriptions API）。

用 httpx 直接调用 POST {base_url}/audio/transcriptions（multipart），
请求 verbose_json 以获取词级/句级时间戳；无需 openai SDK。
"""

import logging
from typing import Any

import httpx

from app.services.asr.base import (
    ASRProgressCallback,
    ASRSegment,
    ASRWord,
    BaseASRProvider,
    register_asr_provider,
)

logger = logging.getLogger(__name__)


class OpenAIWhisperProvider(BaseASRProvider):
    """云端 Whisper（OpenAI 兼容接口）。"""

    name = "openai-whisper"
    label = "OpenAI 兼容云端 ASR"

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "whisper-large-v3") -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model

    def transcribe(
        self,
        audio_path: str,
        language: str = "en",
        model: str = "",
        progress_cb: ASRProgressCallback | None = None,
        should_cancel: Any | None = None,
    ) -> list[ASRSegment]:
        if not self.base_url or not self.api_key:
            raise RuntimeError("云端 ASR 未配置：请在设置中填写 asr.base_url 与 asr.api_key")

        if should_cancel is not None and should_cancel():
            from app.tasks.manager import TaskCancelledError

            raise TaskCancelledError()

        if progress_cb:
            progress_cb(10.0, "上传音频到云端 ASR", None)

        result = self._call_api(audio_path, language, model or self.model)

        if should_cancel is not None and should_cancel():
            from app.tasks.manager import TaskCancelledError

            raise TaskCancelledError()

        if progress_cb:
            progress_cb(90.0, "解析转写结果", None)
        return self._parse_verbose_json(result)

    def _call_api(self, audio_path: str, language: str, model: str) -> dict[str, Any]:
        """构造并发送转写请求（拆出便于单测 mock）。"""
        url = f"{self.base_url}/audio/transcriptions"
        with open(audio_path, "rb") as f:
            files = {"file": (audio_path.split("/")[-1].split("\\")[-1], f, "audio/wav")}
            data = {
                "model": model,
                "language": language,
                "response_format": "verbose_json",
                "timestamp_granularities[]": ["word", "segment"],
            }
            headers = {"Authorization": f"Bearer {self.api_key}"}
            logger.info("调用云端 ASR：%s（model=%s）", url, model)
            resp = httpx.post(url, files=files, data=data, headers=headers, timeout=300)
        if resp.status_code != 200:
            raise RuntimeError(f"云端 ASR 请求失败 {resp.status_code}：{resp.text[:300]}")
        return resp.json()

    @staticmethod
    def _parse_verbose_json(data: dict[str, Any]) -> list[ASRSegment]:
        """解析 verbose_json：segments + words 合并为 ASRSegment 列表。"""
        words = [
            ASRWord(
                word=w.get("word", ""),
                start=float(w.get("start", 0)),
                end=float(w.get("end", 0)),
                probability=float(w.get("confidence", w.get("probability", 0)) or 0),
            )
            for w in data.get("words") or []
        ]
        segments: list[ASRSegment] = []
        for seg in data.get("segments") or []:
            s_start, s_end = float(seg.get("start", 0)), float(seg.get("end", 0))
            seg_words = [w for w in words if w.start >= s_start - 0.01 and w.end <= s_end + 0.01]
            segments.append(
                ASRSegment(
                    start=s_start,
                    end=s_end,
                    text=seg.get("text", ""),
                    words=seg_words,
                )
            )
        return segments


def create_default_provider() -> OpenAIWhisperProvider:
    """按当前设置创建云端 provider 实例。

    key 优先级：设置项 asr.api_key → 环境变量 OPENAI_API_KEY。
    （云端 ASR 独立于 LLM 的 key/base_url，避免串用 DeepSeek/LLM 配置。）
    """
    import os

    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        api_key = (
            get_setting(db, "asr.api_key").strip()
            or os.environ.get("OPENAI_API_KEY", "").strip()
        )
        return OpenAIWhisperProvider(
            base_url=get_setting(db, "asr.base_url"),
            api_key=api_key,
            model=get_setting(db, "asr.cloud_model"),
        )
    finally:
        db.close()


register_asr_provider(OpenAIWhisperProvider())
