"""图片导入 OCR 结果的批量 LLM 校验：标出疑似误识词与建议修正。"""

import json
import re
from typing import Any

from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt


def _parse_review_json(content: str) -> list[dict[str, str]]:
    text = content.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if match:
        text = match.group(1).strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise RuntimeError(f"OCR 校验响应缺少 JSON 数组：{text[:100]}")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, list):
        raise RuntimeError("OCR 校验响应不是 JSON 数组")
    out = []
    for item in data:
        if not isinstance(item, dict) or not item.get("word"):
            continue
        out.append({
            "word": str(item["word"]),
            "suggestion": str(item.get("suggestion") or "").strip(),
            "reason": str(item.get("reason") or "").strip(),
        })
    return out


def review_ocr_words(
    items: list[dict[str, Any]], provider: BaseLLMProvider
) -> list[dict[str, Any]]:
    """批量校验 OCR 词表；给疑似项附加 ai_suspicious/ai_suggestion/ai_reason。"""
    if not items:
        return items
    payload = [item.get("word", "") for item in items if item.get("word")]
    prompt = render_prompt(
        "vocabulary_ocr_review",
        words_json=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )
    response = provider.chat([LLMMessage(role="user", content=prompt)], temperature=0.2, json_mode=True)
    suspicious = {entry["word"].lower(): entry for entry in _parse_review_json(response.content)}
    reviewed = []
    for item in items:
        result = dict(item)
        hit = suspicious.get(str(item.get("word", "")).lower())
        if hit:
            result["ai_suspicious"] = True
            result["ai_suggestion"] = hit["suggestion"]
            result["ai_reason"] = hit["reason"]
        reviewed.append(result)
    return reviewed
