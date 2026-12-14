"""语音识别（ASR）抽象基类与注册表（架构原则第 1 条：插件化）。

新增引擎时：继承 BaseASRProvider 实现 transcribe，然后 register_asr_provider 注册，
在设置中切换 provider 名称即可，无需改动核心代码。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ASRWord:
    """词级时间戳。"""

    word: str
    start: float
    end: float
    probability: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "word": self.word,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "probability": round(self.probability, 3),
        }


@dataclass
class ASRSegment:
    """一句转写结果。"""

    start: float
    end: float
    text: str
    words: list[ASRWord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text.strip(),
            "words": [w.to_dict() for w in self.words],
        }


# 进度回调：fn(percent, stage, log)
ASRProgressCallback = Callable[[float, str, str | None], None]


class BaseASRProvider(ABC):
    """ASR 引擎抽象基类。"""

    #: 引擎标识（如 "faster-whisper" / "openai-whisper"）
    name: str = ""
    #: 展示名
    label: str = ""

    @abstractmethod
    def transcribe(
        self,
        audio_path: str,
        language: str = "en",
        model: str = "",
        progress_cb: ASRProgressCallback | None = None,
        should_cancel: Any | None = None,
    ) -> list[ASRSegment]:
        """转写音频文件，返回带词级时间戳的句子列表。

        Args:
            audio_path: 音频路径（16kHz wav 最佳）
            language: 语言代码（默认 en）
            model: 模型名（本地为模型大小，云端为 API model 名；空为配置默认）
            progress_cb: 进度回调
            should_cancel: 可选取消检查回调 fn() -> bool（任务停止用）
        """


# ---------- 注册表 ----------

_ASR_REGISTRY: dict[str, BaseASRProvider] = {}


def register_asr_provider(provider: BaseASRProvider) -> None:
    _ASR_REGISTRY[provider.name] = provider


def get_asr_provider(name: str) -> BaseASRProvider | None:
    return _ASR_REGISTRY.get(name)


def list_asr_providers() -> list[dict[str, str]]:
    """供设置页展示的可选引擎列表。"""
    return [{"name": p.name, "label": p.label} for p in _ASR_REGISTRY.values()]
