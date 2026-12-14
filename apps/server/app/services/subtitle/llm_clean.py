"""LLM 辅助字幕处理：字幕区域判断（zone_judge）+ OCR 结果清洗（clean_ocr）。

均为「增强可选」路径：LLM 不可用/解析校验失败 → 返回 None 由调用方回退规则逻辑。
"""

import json
import logging
import re
from typing import Any

from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt

logger = logging.getLogger(__name__)

CLEAN_BATCH_SIZE = 120  # 每批行数（DeepSeek 大上下文，少调几次）


def _extract_json(text: str, expect: str) -> Any:
    """剥围栏/前后文字后解析 JSON；expect 为 '{' 或 '['。"""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    start = text.find(expect)
    end_char = "}" if expect == "{" else "]"
    end = text.rfind(end_char)
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


# ---------- a. 字幕区域判断 ----------

def judge_zone_llm(
    probes: list[list[dict[str, Any]]],
    provider: BaseLLMProvider,
) -> tuple[tuple[float, float] | None, list[str]]:
    """把探测帧（文本+垂直坐标）发给 LLM 判断字幕带与常驻文字。

    Args:
        probes: 每个探测帧的 [{"text","y_center","confidence"}, ...]

    Returns:
        (zone 或 None, 常驻文本列表)。LLM 失败/校验不过 → (None, [])，调用方回退规则。
    """
    # 汇总成紧凑清单：{probe_index: [{t, y}]}
    summary = []
    for pi, probe in enumerate(probes):
        for d in probe:
            summary.append({"probe": pi, "text": d["text"][:60], "y": round(d["y_center"], 2)})
    if len(summary) < 3:
        return None, []

    prompt = render_prompt(
        "zone_judge",
        probes_json=json.dumps(summary, ensure_ascii=False, indent=1),
    )
    try:
        resp = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
    except Exception as exc:
        logger.warning("LLM 字幕区域判断调用失败（回退规则）：%s", exc)
        return None, []

    data = _extract_json(resp.content, "{")
    if not isinstance(data, dict):
        logger.warning("LLM 字幕区域判断响应解析失败（回退规则）")
        return None, []

    zone: tuple[float, float] | None = None
    y0, y1 = data.get("zone_ymin"), data.get("zone_ymax")
    if isinstance(y0, (int, float)) and isinstance(y1, (int, float)) and 0 <= y0 < y1 <= 1:
        zone = (float(y0), float(y1))
    persistent = [str(t) for t in data.get("persistent_texts") or [] if str(t).strip()]
    logger.info("LLM 字幕区域判断：zone=%s，常驻文本 %d 条（%s）",
                zone, len(persistent), data.get("reason", ""))
    return zone, persistent


def filter_by_persistent_texts(lines: list[dict[str, Any]], persistent_texts: list[str]) -> list[dict[str, Any]]:
    """按 LLM 给出的常驻文本清单过滤行（相似度 ≥0.85 视为同一常驻元素）。"""
    if not persistent_texts:
        return lines
    from app.services.subtitle.ocr import _text_sim

    return [
        line for line in lines
        if not any(_text_sim(line["text"], p) >= 0.85 for p in persistent_texts)
    ]


# ---------- b. OCR 结果清洗 ----------

def clean_lines_llm(
    lines: list[dict[str, Any]],
    provider: BaseLLMProvider,
    progress_cb: Any | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """LLM 清洗 OCR 行：剔除漏网常驻文字/花字，保守修错别字。

    Returns:
        (清洗后的行列表, 被剔除行数)。LLM 失败/校验不过 → 返回 (原列表, 0)。
    """
    if not lines:
        return lines, 0

    cleaned: list[dict[str, Any]] = []
    dropped = 0
    n = len(lines)
    for lo in range(0, n, CLEAN_BATCH_SIZE):
        batch = lines[lo : lo + CLEAN_BATCH_SIZE]
        payload = [
            {"start": round(l["start"], 2), "end": round(l["end"], 2), "text": l["text"]}
            for l in batch
        ]
        prompt = render_prompt(
            "clean_ocr",
            lines_json=json.dumps(payload, ensure_ascii=False, indent=1),
            count=len(batch),
        )
        try:
            resp = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
        except Exception as exc:
            logger.warning("LLM 清洗调用失败（保留原文，批次 %d~%d）：%s", lo, lo + len(batch), exc)
            cleaned.extend(batch)
            continue

        data = _extract_json(resp.content, "[")
        # 校验：行数/顺序/时间戳一致
        if (
            not isinstance(data, list)
            or len(data) != len(batch)
            or any(
                not isinstance(item, dict)
                or abs(float(item.get("start", -1)) - round(src["start"], 2)) > 0.01
                or abs(float(item.get("end", -1)) - round(src["end"], 2)) > 0.01
                for item, src in zip(data, batch)
            )
        ):
            logger.warning("LLM 清洗响应校验失败（保留原文，批次 %d~%d）", lo, lo + len(batch))
            cleaned.extend(batch)
            continue

        for item, src in zip(data, batch):
            if item.get("drop"):
                dropped += 1
                logger.info("LLM 清洗剔除行：%s", src["text"][:40])
                continue
            text = str(item.get("text", "")).strip() or src["text"]
            cleaned.append({**src, "text": text})
        if progress_cb:
            progress_cb((lo + len(batch)) / n * 100)

    return cleaned, dropped


# ---------- 可选性判断 ----------

def llm_available() -> bool:
    """当前是否有可用 LLM：DeepSeek / OpenAI 兼容已配置 api_key。"""
    from app.models.database import SessionLocal
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        return bool(
            get_setting(db, "llm.api_key") or get_setting(db, "llm.openai_api_key")
        )
    finally:
        db.close()
