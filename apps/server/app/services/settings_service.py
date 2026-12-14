"""应用设置服务：AppSetting 表（键值）覆盖默认配置。

优先级：AppSetting（数据库，设置页写入） > .env / data/config.json > 代码默认值。
"""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AppSetting

logger = logging.getLogger(__name__)

# 设置项定义：key → (分组, 默认值来源, 说明)
# 默认值 None 表示从 core.config.settings 的同名属性取
SETTING_SCHEMA: dict[str, dict[str, Any]] = {
    # 语音识别
    "asr.provider": {"section": "asr", "default": "faster-whisper", "label": "ASR 引擎"},
    "asr.model": {"section": "asr", "default": None, "label": "模型大小", "settings_attr": "whisper_model"},
    "asr.device": {"section": "asr", "default": None, "label": "设备 cpu/cuda", "settings_attr": "whisper_device"},
    "asr.compute_type": {"section": "asr", "default": None, "label": "计算类型", "settings_attr": "whisper_compute_type"},
    "asr.base_url": {"section": "asr", "default": None, "label": "云端 API 地址", "settings_attr": "asr_base_url"},
    "asr.api_key": {"section": "asr", "default": None, "label": "云端 API Key", "settings_attr": "asr_api_key"},
    "asr.cloud_model": {"section": "asr", "default": "whisper-large-v3", "label": "云端模型名"},
    "asr.hf_endpoint": {"section": "asr", "default": "https://hf-mirror.com", "label": "HF 镜像"},
    # 大模型（阶段 5 使用，先提供配置读写）
    "llm.base_url": {"section": "llm", "default": None, "settings_attr": "llm_base_url"},
    "llm.api_key": {"section": "llm", "default": None, "settings_attr": "llm_api_key"},
    "llm.model": {"section": "llm", "default": None, "settings_attr": "llm_model"},
    "llm.openai_api_key": {"section": "llm", "default": None, "settings_attr": "openai_api_key", "label": "OpenAI API Key（独立于 DeepSeek）"},
    "llm.provider": {"section": "llm", "default": "deepseek", "label": "LLM 供应商（deepseek/openai）"},
    "llm.deepseek_model": {"section": "llm", "default": "deepseek-v4-pro", "label": "DeepSeek 模型"},
    # 断句/翻译/ASR 校对专用模型（结构化 JSON 输出，非推理模型更快更省更守「词忠实」）
    "llm.segment_model": {"section": "llm", "default": "deepseek-chat", "label": "断句/翻译/校对模型"},
    # OCR 增强（批次 3）
    "ocr.llm_clean": {"section": "ocr", "default": "auto", "label": "OCR 结果 LLM 清洗（auto/off）"},
    "ocr.zone_strategy": {"section": "ocr", "default": "auto", "label": "OCR 字幕区域策略（auto/top/bottom/full）"},
    # AI 断句学习等级（批次 E）：auto（按听写历史自动）/ 1 新手 / 2 进阶 / 3 熟练
    "llm.segment_level": {"section": "llm", "default": "auto", "label": "断句学习等级（auto/1/2/3）"},
    # 下载后自动执行（流水线编排）：Whisper 听写 / AI 语义断句 / AI 翻译校对
    "pipeline.auto_asr": {"section": "pipeline", "default": "on", "label": "下载后自动 Whisper 听写"},
    "pipeline.auto_resegment": {"section": "pipeline", "default": "on", "label": "下载后自动 AI 语义断句"},
    "pipeline.auto_translate": {"section": "pipeline", "default": "off", "label": "下载后自动 AI 翻译/校对"},
    # 每日目标（阶段 8）
    "goal.daily_sentences": {"section": "goal", "default": "20", "label": "每日目标句数"},
    "goal.daily_minutes": {"section": "goal", "default": "15", "label": "每日目标分钟"},
}


def _default_for(key: str, meta: dict[str, Any]) -> str:
    """取默认值：schema 显式 default 优先，否则读 core 配置同名属性。"""
    if meta.get("default") is not None:
        return str(meta["default"])
    attr = meta.get("settings_attr")
    if attr:
        return str(getattr(settings, attr, ""))
    return ""


def get_all_settings(db: Session) -> dict[str, str]:
    """返回全部设置项的有效值（DB 覆盖 > 默认）。"""
    rows = db.scalars(select(AppSetting)).all()
    stored = {r.key: r.value for r in rows}
    return {key: stored.get(key) or _default_for(key, meta) for key, meta in SETTING_SCHEMA.items()}


def update_settings(db: Session, values: dict[str, str]) -> dict[str, str]:
    """写入设置项（仅接受 schema 中定义的 key），返回更新后的全量有效值。"""
    for key, value in values.items():
        if key not in SETTING_SCHEMA:
            raise RuntimeError(f"未知设置项：{key}")
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    logger.info("设置已更新：%s", list(values.keys()))
    return get_all_settings(db)


def get_setting(db: Session, key: str) -> str:
    """读取单个设置项的有效值。"""
    if key not in SETTING_SCHEMA:
        raise RuntimeError(f"未知设置项：{key}")
    row = db.get(AppSetting, key)
    if row is not None and row.value:
        return row.value
    return _default_for(key, SETTING_SCHEMA[key])
