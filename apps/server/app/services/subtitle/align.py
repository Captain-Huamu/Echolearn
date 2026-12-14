"""字幕对齐算法（阶段 3 第 2 条）。

- 基准轨选择：英文原字幕 > AI 听写轨 > AI 翻译轨 > 中文原字幕 > 任一可用轨；
- 基准轨时间轴生成 Segment（写 Segment 表），支持：
  - 合并过短句：时长 < 0.8s 或与上一句间隔 < 0.3s → 并入上一句；
  - 拆分过长句：时长 > 8s → 按标点（最接近中点者）拆分，无标点则按文本长度二分，
    时间按字符比例分配；拆分后仍超限则递归；
- 其他轨按时间重叠度对齐到 Segment（写 SegmentText），同段多行拼接。

核心函数均为纯函数，便于单元测试。
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# 可调参数
MIN_SEGMENT_DURATION = 0.8   # 短于此秒数的句子并入上一句
MAX_GAP_TO_MERGE = 0.3       # 与上一句间隔小于此秒数则合并
MAX_SEGMENT_DURATION = 8.0   # 长于此秒数的句子拆分
SPLIT_PUNCTUATION = "。！？；.!?;，,"  # 拆分候选标点

Line = dict[str, Any]  # {start,end,text}
SegmentDraft = dict[str, Any]  # {start,end,text}


# ---------- 基准轴生成：合并与拆分 ----------

def merge_short_lines(lines: list[Line]) -> list[SegmentDraft]:
    """合并过短句与间隔过小的相邻句。"""
    merged: list[SegmentDraft] = []
    for line in sorted(lines, key=lambda x: x["start"]):
        text = line["text"].strip()
        if not text:
            continue
        if merged:
            prev = merged[-1]
            duration = line["end"] - line["start"]
            gap = line["start"] - prev["end"]
            # 浮点容差：避免 0.3-0.2=0.2999… 误判为 < 0.3
            if duration < MIN_SEGMENT_DURATION - 1e-6 or gap < MAX_GAP_TO_MERGE - 1e-6:
                prev["end"] = max(prev["end"], line["end"])
                prev["text"] = f"{prev['text']} {text}".strip()
                continue
        merged.append({"start": line["start"], "end": line["end"], "text": text})
    return merged


# 句末标点（AI 路径的警告性拆分只在句末断，绝不在逗号/从句间断出半截句）
SENTENCE_END_PUNCTUATION = "。！？.!?"


def _find_split_pos(text: str, sentence_end_only: bool = False) -> int | None:
    """找拆分点：最接近文本中点的标点之后；无标点返回中点。

    sentence_end_only=True（AI 路径）时只在句末标点断；找不到句末标点返回 None
    （调用方保留长句不拆，绝不按字符二分制造半截句）。
    """
    mid = len(text) / 2
    puncs = SENTENCE_END_PUNCTUATION if sentence_end_only else SPLIT_PUNCTUATION
    best_pos = -1
    best_dist = float("inf")
    for i, ch in enumerate(text):
        if ch in puncs:
            dist = abs(i + 1 - mid)
            if dist < best_dist:
                best_dist = dist
                best_pos = i + 1
    if best_pos > 0:
        return best_pos
    return None if sentence_end_only else int(mid)


def split_long_segment(
    seg: SegmentDraft,
    _depth: int = 0,
    max_duration: float = MAX_SEGMENT_DURATION,
    sentence_end_only: bool = False,
) -> list[SegmentDraft]:
    """拆分过长句（递归，防止极端长句）。

    max_duration 可调：AI 语义断句路径放宽（机械强拆会破坏 AI 按语义合并的句子）。
    sentence_end_only：AI 路径为 True——超长句只在句末标点处警告性拆分，
    无句末标点则保留完整长句（宁长不断，半截句比长句更毁听写体验）。
    """
    duration = seg["end"] - seg["start"]
    if duration <= max_duration or _depth >= 4 or len(seg["text"]) < 2:
        return [seg]

    pos = _find_split_pos(seg["text"], sentence_end_only=sentence_end_only)
    if pos is None:
        logger.warning("超长句（%.1fs）无句末标点可断，保留完整：%s", duration, seg["text"][:40])
        return [seg]
    pos = max(1, min(len(seg["text"]) - 1, pos))

    words = seg.get("words") or []
    if words:
        # 词级对齐：拆分点落到词尾（字符比例插值与真实词时间戳有偏差，
        # 会把句末词裁掉留下逗号尾）；文本也从词重建，保证与裁剪后一致
        cum = 0
        split_wi = len(words)
        for wi, w in enumerate(words):
            cum += len(str(w["word"]))
            if cum >= pos:
                split_wi = wi + 1
                break
        if split_wi >= len(words) or split_wi <= 0:
            return [seg]  # 拆分点贴边，拆了没意义
        left_words, right_words = words[:split_wi], words[split_wi:]
        split_time = left_words[-1]["end"]
        left_text = "".join(str(w["word"]) for w in left_words).strip()
        right_text = "".join(str(w["word"]) for w in right_words).strip()
    else:
        ratio = pos / len(seg["text"])
        split_time = seg["start"] + duration * ratio
        left_words, right_words = [], []
        left_text = seg["text"][:pos].strip()
        right_text = seg["text"][pos:].strip()

    left: SegmentDraft = {"start": seg["start"], "end": split_time, "text": left_text}
    right: SegmentDraft = {"start": split_time, "end": seg["end"], "text": right_text}
    if left_words:
        left["words"] = left_words
    if right_words:
        right["words"] = right_words

    result: list[SegmentDraft] = []
    for part in (left, right):
        if part["text"]:
            result.extend(
                split_long_segment(part, _depth + 1, max_duration, sentence_end_only)
            )
    return result


def build_segments(
    base_lines: list[Line],
    max_duration: float = MAX_SEGMENT_DURATION,
    merge_short: bool = True,
    sentence_end_only: bool = False,
) -> list[SegmentDraft]:
    """从基准轨生成 Segment 草稿：合并短句 → 拆分长句 → 重新编号前的有序列表。

    max_duration：长句强拆阈值（秒）。启发式路径用默认 8s；AI 语义断句路径放宽到
    20s（极端保护），中间的句长由 LLM 按学习等级决定。
    merge_short：是否做过短句/小间隙合并。启发式路径需要；AI 路径关闭——
    信任 AI 的边界判断（gap<0.3s 的自然停顿会把独立句链成大块，制造半截句）。
    sentence_end_only：AI 路径为 True——警告性拆分只在句末标点处断。
    """
    merged = merge_short_lines(base_lines) if merge_short else [
        {**l, "text": l["text"].strip()}
        for l in sorted(base_lines, key=lambda x: x["start"])
        if l["text"].strip()
    ]
    segments: list[SegmentDraft] = []
    for seg in merged:
        segments.extend(
            split_long_segment(seg, max_duration=max_duration, sentence_end_only=sentence_end_only)
        )
    segments.sort(key=lambda s: s["start"])
    return segments


# ---------- 其他轨对齐 ----------

def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    """两个时间区间的重叠长度（秒）。"""
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _assign_lines(track_lines: list[Line], segments: list[SegmentDraft]) -> dict[int, list[Line]]:
    """把轨道行分配到段（最大重叠度；零重叠归入最近段），返回 {段序号: [行...]}（同段按时间排序）。"""
    assigned: dict[int, list[Line]] = {}
    for line in track_lines:
        if not segments:
            break
        best_idx = -1
        best_overlap = 0.0
        for idx, seg in enumerate(segments):
            ov = _overlap(line["start"], line["end"], seg["start"], seg["end"])
            if ov > best_overlap:
                best_overlap = ov
                best_idx = idx
        if best_idx < 0:
            # 零重叠：归入中点时间上最近的段
            mid = (line["start"] + line["end"]) / 2
            best_idx = min(
                range(len(segments)),
                key=lambda i: abs((segments[i]["start"] + segments[i]["end"]) / 2 - mid),
            )
        assigned.setdefault(best_idx, []).append(line)
    for idx in assigned:
        assigned[idx].sort(key=lambda l: l["start"])
    return assigned


def align_track_to_segments(track_lines: list[Line], segments: list[SegmentDraft]) -> dict[int, str]:
    """把一条字幕轨对齐到 Segment：每行归入重叠度最大的段，同段多行按时间拼接。

    Returns:
        {segment_index: 拼接后的文本}（无重叠的行归入时间上最近的段）
    """
    assigned = _assign_lines(track_lines, segments)
    return {
        idx: " ".join(l["text"].strip() for l in parts if l["text"].strip())
        for idx, parts in assigned.items()
        if any(l["text"].strip() for l in parts)
    }


def align_track_with_words(
    track_lines: list[Line], segments: list[SegmentDraft], clip_words: bool = False
) -> dict[int, dict[str, Any]]:
    """对齐并聚合词级时间戳（行带可选 words 字段时，如 en_asr 轨）。

    clip_words=True（AI 断句路径）：段边界可能落在原始行内部（句末拆分），
    此时用词级时间戳把文本裁剪到段范围，保证段文本与段时间轴一致；
    无 words 的行无法裁剪，整行保留。

    Returns:
        {段序号: {"text": 拼接文本, "words": [词级时间戳...]}}（无 words 时为空列表）
    """
    if clip_words:
        # 词级裁剪模式：段边界可能落在原始行内部（句末拆分），整行归属会丢词/越界，
        # 改为每个段收集所有有重叠的行并按词级时间戳裁剪到段范围
        result: dict[int, dict[str, Any]] = {}
        for idx, seg in enumerate(segments):
            lo, hi = seg["start"] - 0.05, seg["end"] + 0.05
            text_parts: list[str] = []
            words: list[dict[str, Any]] = []
            notes: list[str] = []
            for l in track_lines:
                if _overlap(l["start"], l["end"], seg["start"], seg["end"]) <= 0:
                    continue
                ws = l.get("words") or []
                if ws:
                    kept = [w for w in ws if lo <= (w["start"] + w["end"]) / 2 <= hi]
                    if kept:
                        text_parts.append("".join(str(w["word"]) for w in kept).strip())
                        words.extend(kept)
                elif l["text"].strip():
                    # 无词级时间戳的行无法裁剪，整行保留
                    text_parts.append(l["text"].strip())
                if l.get("notes"):
                    notes.append(str(l["notes"]))
            text = " ".join(t for t in text_parts if t)
            if not text:
                continue
            result[idx] = {"text": text, "words": words, "notes": " / ".join(notes)}
        return result

    assigned = _assign_lines(track_lines, segments)
    result = {}
    for idx, parts in assigned.items():
        text = " ".join(l["text"].strip() for l in parts if l["text"].strip())
        if not text:
            continue
        words = []
        notes = []
        for l in parts:
            words.extend(l.get("words") or [])
            if l.get("notes"):
                notes.append(str(l["notes"]))
        result[idx] = {"text": text, "words": words, "notes": " / ".join(notes)}
    return result


# ---------- 基准轨选择 ----------

# 基准轨优先级（越靠前越优先作为时间轴基准）
BASE_TRACK_PRIORITY = ["en_original", "en_asr", "en_ai_translate", "zh_original", "zh_ocr", "en_ocr"]


def choose_base_track(tracks: list[Any]) -> Any | None:
    """按优先级选择基准轨（tracks 为 SubtitleTrack ORM 或含 kind 属性的对象）。"""
    by_kind: dict[str, Any] = {}
    for t in tracks:
        by_kind.setdefault(t.kind, t)
    for kind in BASE_TRACK_PRIORITY:
        if kind in by_kind:
            return by_kind[kind]
    return tracks[0] if tracks else None
