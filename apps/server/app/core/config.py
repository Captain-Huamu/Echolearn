"""配置管理：pydantic-settings 读取 .env，并叠加 data/config.json。"""

import json
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import CONFIG_JSON_PATH, ENV_PATH


def _load_json_config() -> dict[str, Any]:
    """读取 data/config.json 中的用户配置（不存在时返回空字典）。

    优先级：环境变量 / .env > data/config.json > 代码默认值。
    """
    if not CONFIG_JSON_PATH.exists():
        return {}
    try:
        with CONFIG_JSON_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("config.json 顶层必须是 JSON 对象")
        return data
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        # 配置文件损坏时不静默失败：抛出带提示的异常
        raise RuntimeError(f"data/config.json 解析失败，请检查文件内容：{exc}") from exc


class Settings(BaseSettings):
    """应用全局配置。

    说明：本机无 NVIDIA 显卡，Whisper 默认使用 CPU 模式 + small 模型。
    """

    model_config = SettingsConfigDict(
        env_file=str(ENV_PATH),
        env_file_encoding="utf-8",
        env_prefix="ECHOLEARN_",
        extra="ignore",
    )

    # 服务监听地址（仅本机回环，桌面应用内部使用）
    host: str = "127.0.0.1"
    port: int = 8765

    # 数据库 URL（默认 SQLite，位于 data/echolearn.db）
    database_url: str = ""

    # Whisper 语音识别配置（无 GPU，默认 CPU + small）
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"

    # 云端 ASR（OpenAI 兼容音频转写，可选）：默认 Groq（whisper-large-v3，快且省），key 独立于 LLM 配置
    asr_base_url: str = "https://api.groq.com/openai/v1"
    asr_api_key: str = ""

    # 大模型（OpenAI 兼容接口，默认走 OpenAI 官方端点，用户只填 api_key 即可）
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    # OpenAI 独立 key（与 DeepSeek 的 llm_api_key 分开保存；环境变量 ECHOLEARN_OPENAI_API_KEY）
    openai_api_key: str = ""

    # 日志级别
    log_level: str = "INFO"

    @classmethod
    def load(cls) -> "Settings":
        """加载配置：config.json 作为默认值，环境变量优先。"""
        json_defaults = _load_json_config()
        return cls(**json_defaults)


# 全局单例配置
settings = Settings.load()
