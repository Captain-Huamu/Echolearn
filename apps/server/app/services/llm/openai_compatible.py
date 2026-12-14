"""OpenAICompatibleProvider：OpenAI 兼容 /chat/completions 接口。

base_url / api_key / model / temperature 均可配置。httpx 直连，含超时与重试。
"""

import logging
import time

import httpx

from app.services.llm.base import LLMMessage, LLMResponse, BaseLLMProvider, register_llm_provider

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(BaseLLMProvider):
    """OpenAI 兼容 LLM 服务。"""

    name = "openai-compatible"
    label = "OpenAI 兼容接口"

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "gpt-4o-mini",
        timeout: float = 120.0,
        max_retries: int = 2,
        max_tokens: int | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        # max_tokens 可选：None = 不发送（推理模型如 v4-pro 交给 API 默认，避免思考
        # 链撞上限）；给非推理模型（chat/flash）设 8192 允许更长输出
        self.max_tokens = max_tokens

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float = 0.3,
        json_mode: bool = False,
    ) -> LLMResponse:
        if not self.api_key:
            raise RuntimeError("大模型未配置：请在设置页填写 llm.api_key")
        payload = self._build_payload(messages, temperature, json_mode)
        data = self._post_with_retry(payload)
        resp = self._parse_response(data)
        return resp

    def _build_payload(
        self, messages: list[LLMMessage], temperature: float, json_mode: bool
    ) -> dict:
        """构造请求体（拆出便于单测）。"""
        payload: dict = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
        }
        # 仅在显式给了 max_tokens 时发送（推理模型不要设，否则思考链撞上限正文为空）
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _post_with_retry(self, payload: dict) -> dict:
        """POST /chat/completions，指数退避重试（网络错误与 429/5xx）。"""
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = httpx.post(url, json=payload, headers=headers, timeout=self.timeout)
                if resp.status_code == 200:
                    return resp.json()
                # 429/5xx 可重试；4xx 其他直接失败
                if resp.status_code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(f"LLM 请求失败 {resp.status_code}：{resp.text[:300]}")
                last_error = RuntimeError(f"LLM 请求失败 {resp.status_code}：{resp.text[:200]}")
            except httpx.HTTPError as exc:
                last_error = exc
            if attempt < self.max_retries:
                wait = 2 ** attempt
                logger.warning("LLM 请求失败（%s），%ds 后重试（%d/%d）",
                               last_error, wait, attempt + 1, self.max_retries)
                time.sleep(wait)
        raise RuntimeError(f"LLM 请求多次失败：{last_error}")

    @staticmethod
    def _parse_response(data: dict) -> LLMResponse:
        """解析 chat/completions 响应（拆出便于单测）。"""
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"LLM 响应无 choices：{str(data)[:200]}")
        content = choices[0].get("message", {}).get("content") or ""
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        # DeepSeek 推理模型会把思考链算进 completion_tokens 但放在 reasoning_content
        # 字段里（本 App 只用 content，思考链被丢弃）——单独记录便于诊断「又贵又慢」。
        details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = int(details.get("reasoning_tokens", 0) or 0)
        if reasoning_tokens:
            logger.info(
                "LLM 用量：prompt=%d completion=%d（含思考 %d）",
                prompt_tokens, completion_tokens, reasoning_tokens,
            )
        else:
            logger.info("LLM 用量：prompt=%d completion=%d", prompt_tokens, completion_tokens)
        return LLMResponse(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def create_openai_provider() -> OpenAICompatibleProvider:
    """按当前设置创建 OpenAI 兼容 provider（llm.provider=openai 时用）。

    key 优先级：设置项 llm.openai_api_key → 环境变量 OPENAI_API_KEY。
    """
    import os

    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        api_key = (
            get_setting(db, "llm.openai_api_key").strip()
            or os.environ.get("OPENAI_API_KEY", "").strip()
        )
        return OpenAICompatibleProvider(
            # 默认走 OpenAI 官方端点：开源用户只填 api_key 即可，无需改 base_url/model
            base_url=get_setting(db, "llm.base_url") or "https://api.openai.com/v1",
            api_key=api_key,
            model=get_setting(db, "llm.model") or "gpt-4o-mini",
        )
    finally:
        db.close()


# DeepSeek 直连（OpenAI 兼容端点）：默认 LLM，openai_compatible 通道改 base_url/model 即可
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_DEFAULT_MODEL = "deepseek-v4-pro"


def create_deepseek_provider() -> OpenAICompatibleProvider:
    """DeepSeek 直连 provider（默认 LLM）。

    key 优先级：设置项 llm.api_key → 环境变量 DEEPSEEK_API_KEY。
    模型：设置项 llm.deepseek_model（默认 deepseek-v4-pro）。
    """
    import os

    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        api_key = (
            get_setting(db, "llm.api_key").strip()
            or os.environ.get("DEEPSEEK_API_KEY", "").strip()
        )
        model = get_setting(db, "llm.deepseek_model").strip() or DEEPSEEK_DEFAULT_MODEL
    finally:
        db.close()
    return OpenAICompatibleProvider(base_url=DEEPSEEK_BASE_URL, api_key=api_key, model=model)


def create_segment_provider() -> OpenAICompatibleProvider:
    """断句/翻译/ASR 校对专用 provider（结构化 JSON 任务）。

    - 默认 DeepSeek：模型取 llm.segment_model（默认 deepseek-chat，非推理、更快
      更省、更守「词逐字忠实」铁律）；
    - llm.provider=openai 时走自定义 base_url/model（供测试/自定义端点）；
    - max_tokens=32768：允许大批次（一次性录入整段字幕）的大输出，8192 会截断。
    """
    import os

    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        want = (get_setting(db, "llm.provider") or "deepseek").strip()
        if want == "openai":
            # 默认 OpenAI 官方端点：开源用户只填 api_key，base_url/model 用官方默认即可
            api_key = (
                get_setting(db, "llm.openai_api_key").strip()
                or os.environ.get("OPENAI_API_KEY", "").strip()
            )
            base_url = get_setting(db, "llm.base_url") or "https://api.openai.com/v1"
            model = get_setting(db, "llm.model") or "gpt-4o-mini"
        else:
            api_key = (
                get_setting(db, "llm.api_key").strip()
                or os.environ.get("DEEPSEEK_API_KEY", "").strip()
            )
            base_url = DEEPSEEK_BASE_URL
            model = get_setting(db, "llm.segment_model").strip() or "deepseek-chat"
    finally:
        db.close()
    return OpenAICompatibleProvider(
        base_url=base_url, api_key=api_key, model=model, max_tokens=32768
    )


register_llm_provider(OpenAICompatibleProvider())
