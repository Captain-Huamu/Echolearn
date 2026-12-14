"""LLM provider 统一工厂：按设置项 llm.provider 创建实例。

各调用方统一 `from app.services.llm.factory import create_default_provider`；
provider 实现（openai_compatible）不反向依赖本模块，杜绝循环 import。
"""

import logging

from app.services.llm.base import BaseLLMProvider

logger = logging.getLogger(__name__)


def create_default_provider() -> BaseLLMProvider:
    """按当前设置创建 LLM provider（统一工厂，调用方不变）。

    设置项 llm.provider：
    - deepseek（默认）：DeepSeek 直连（OpenAI 兼容，api.deepseek.com/v1）
    - openai：OpenAI 兼容接口（自定义 base_url/api_key/model，含 Moonshot 等）
    - 其它/历史值（auto / sider / kimi-cli 等）：回退 DeepSeek 并记录 warning（兼容旧数据）
    """
    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        want = (get_setting(db, "llm.provider") or "deepseek").strip()
    finally:
        db.close()

    from app.services.llm.openai_compatible import (
        create_deepseek_provider,
        create_openai_provider,
    )

    if want == "openai":
        return create_openai_provider()
    if want != "deepseek":
        logger.warning("未知/历史 LLM provider 值 %r，回退 DeepSeek", want)
    return create_deepseek_provider()
