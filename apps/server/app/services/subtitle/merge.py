"""字幕合并策略：内嵌字幕为主，OCR 结果补充，相似度去重（阶段 2 第 6 条）。

- 内嵌字幕轨为主；OCR 行与内嵌行时间重叠且文本相似度 >= 阈值 → 视为重复，丢弃 OCR 行；
- 保留下来的 OCR 行按语言检测登记为 zh_ocr / en_ocr 轨；
- 纯函数设计，便于单元测试。
"""

import logging
from typing import Any

from app.services.subtitle.ocr import _text_sim, detect_language

logger = logging.getLogger(__name__)

# 与内嵌字幕去重的相似度阈值
DEDUP_SIMILARITY = 0.80
# 时间重叠判定容差（秒）
TIME_OVERLAP_TOLERANCE = 0.5


def _time_overlap(a: dict[str, Any], b: dict[str, Any], tolerance: float = TIME_OVERLAP_TOLERANCE) -> bool:
    """两条字幕的时间区间是否重叠（含容差）。"""
    return a["start"] <= b["end"] + tolerance and b["start"] <= a["end"] + tolerance


def merge_ocr_with_embedded(
    embedded: list[dict[str, Any]],
    ocr_lines: list[dict[str, Any]],
    similarity_threshold: float = DEDUP_SIMILARITY,
) -> list[dict[str, Any]]:
    """合并内嵌字幕与 OCR 字幕：内嵌为主，OCR 补充不重复的行。

    Args:
        embedded: 内嵌字幕行 [{start,end,text,...}]
        ocr_lines: OCR 字幕行 [{start,end,text,confidence}]
        similarity_threshold: 文本相似度阈值（>= 视为重复）

    Returns:
        需要保留的 OCR 行（去重后的补充部分）。
    """
    kept: list[dict[str, Any]] = []
    for line in ocr_lines:
        duplicate = False
        for emb in embedded:
            if not _time_overlap(line, emb):
                continue
            if _text_sim(line["text"], emb["text"]) >= similarity_threshold:
                duplicate = True
                break
        if not duplicate:
            kept.append(line)
    logger.info("OCR 合并去重：%d 行 OCR → 保留 %d 行（内嵌 %d 行为主）",
                len(ocr_lines), len(kept), len(embedded))
    return kept


def split_by_language(lines: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按语言把字幕行分成中文、英文两组。"""
    zh: list[dict[str, Any]] = []
    en: list[dict[str, Any]] = []
    for line in lines:
        (zh if detect_language(line["text"]) == "zh" else en).append(line)
    return zh, en
