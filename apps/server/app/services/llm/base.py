"""大模型（LLM）抽象基类与注册表（架构原则第 1 条：插件化）。

新增服务时：继承 BaseLLMProvider 实现 chat，register_llm_provider 注册即可。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class LLMResponse:
    """一次调用的结果。"""

    content: str
    # token 用量（可能缺失，默认 0）
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class LLMMessage:
    role: str  # system / user / assistant
    content: str


class BaseLLMProvider(ABC):
    """LLM 服务抽象基类。"""

    name: str = ""
    label: str = ""

    @abstractmethod
    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float = 0.3,
        json_mode: bool = False,
    ) -> LLMResponse:
        """对话调用。json_mode=True 时要求模型输出 JSON（OpenAI response_format）。"""


# ---------- 注册表 ----------

_LLM_REGISTRY: dict[str, BaseLLMProvider] = {}


def register_llm_provider(provider: BaseLLMProvider) -> None:
    _LLM_REGISTRY[provider.name] = provider


def get_llm_provider(name: str) -> BaseLLMProvider | None:
    return _LLM_REGISTRY.get(name)
