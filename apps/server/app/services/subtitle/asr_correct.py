"""基准轨 ASR 纠错（带置信度，最小干预，支持短语级放宽）。

设计（A 模式 / 带置信度挡位 + 放宽「单词→单词」）：
- 只对**带词级时间戳**的基准轨（en_asr）做纠错；LLM 逐段判断「这是不是 ASR 听错的词/短语」，
  给出纠错 + 置信度（high/medium/low）+ 是否非词（original_is_nonword）+ 中文理由；
- 本地按确定性规则决定是否应用：high 一律应用；medium 且原词非词才应用（非词必错，
  换成任何真词都是改善）；low 一律不动。真词 vs 真词的「判断性纠错」默认保守不动；
- **短语级放宽**：英语连读/组合很多，纠错不再强求「一词换一词」。original / corrected 允许
  是短语、且字数可以不等（can not→can't、should of→should've、wanna→want to、a gap→
  the gift of gab），应用时合并/拆分对应 token 并按词长比例摊时间戳；
- **最小干预**：只改词干，保留前导空白 / 首字母大写约定 / 尾随标点，词级时间戳与行 text
  同步更新（text 由 words 重建，保证词流映射逐字一致）；
- 纠错是 best-effort：任何一批 LLM 调用/解析失败即整体放弃纠错（保留原文），不拖垮对齐。

为什么先纠错再断句：LLM 断句的词流映射要求分句文本与 Whisper 词逐字一致；若在断句里
顺手改词（如 honorated→honorated 被改）会破坏映射导致整批降级。因此把「纠错」独立成前置
步骤，改词的同时同步改词级时间戳与行文本，断句随后拿到的就是已一致化的文本。
"""

import json
import logging
import re
from typing import Any

from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt
from app.services.subtitle.llm_segment import (
    BATCH_SIZE,
    MAX_PROMPT_CHARS,
    _extract_json,
    _norm_alnum,
)

logger = logging.getLogger(__name__)

# 提示词/结构版本：correct_asr.md 或置信度规则变化时 bump（无缓存，仅作日志溯源）
PROMPT_VERSION = "v2"


def _split_words(text: str) -> list[str]:
    """按空白切词，丢弃空串。"""
    return [w for w in re.split(r"\s+", text.strip()) if w]


def _clean_stem(word: str) -> str:
    """清理单个词干：剥首尾非字母数字，保留词内撇号/连字符（can't / should've / want-to）。"""
    word = word.strip()
    if not word:
        return ""
    word = re.sub(r"^[^0-9a-zA-Z一-鿿]+", "", word)
    word = re.sub(r"[^0-9a-zA-Z一-鿿]+$", "", word)
    return word


def _should_apply(confidence: str, is_nonword: bool) -> bool:
    """确定性应用规则：high 一律应用；medium 且原词非词才应用；其余不动。"""
    if confidence == "high":
        return True
    if confidence == "medium" and is_nonword:
        return True
    return False


def _merge_correction(orig_word: str, corrected: str) -> str:
    """把 corrected 词干合并回原 token，保留前导空白、首字母大写约定、尾随标点。"""
    if not corrected:
        return orig_word
    leading = orig_word[: len(orig_word) - len(orig_word.lstrip())]
    rest = orig_word.lstrip()
    # 剥尾随标点/引号（如 "skills?" → body "skills" + trailing "?"）
    i = len(rest)
    while i > 0 and not rest[i - 1].isalnum():
        i -= 1
    body, trailing = rest[:i], rest[i:]
    if body and body[0].isupper():
        corrected = corrected[0].upper() + corrected[1:]
    return f"{leading}{corrected}{trailing}"


def parse_corrections_response(content: str) -> list[dict[str, Any]]:
    """解析纠错 JSON：{"corrections": [{line, original, corrected, confidence, original_is_nonword, reason}]}。

    兼容模型直接输出数组的情况。Raises LLMResegmentError（借用断句的错误类型，调用方 best-effort）。
    """
    data = _extract_json(content)
    corrections = data.get("corrections") if isinstance(data, dict) else data
    if not isinstance(corrections, list):
        raise ValueError("纠错响应缺少 corrections 数组")
    return [c for c in corrections if isinstance(c, dict)]


def _make_batches(lines: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """按行数上限 + 提示词字符预算双重切批（与断句一致）。"""
    n = len(lines)
    batches: list[tuple[int, int]] = []
    lo = 0
    while lo < n:
        hi = lo
        chars = 0
        while hi < n and hi - lo < BATCH_SIZE:
            line_len = len(lines[hi]["text"]) + 32
            if chars + line_len > MAX_PROMPT_CHARS and hi > lo:
                break
            chars += line_len
            hi += 1
        batches.append((lo, hi))
        lo = hi
    return batches


def _find_span(line: dict[str, Any], original_alnums: list[str]) -> tuple[int, int] | None:
    """在行的词级时间戳里定位 original 短语覆盖的连续 token span。

    返回 (起始下标, 覆盖 token 数)；找不到返回 None。
    优先逐词精确匹配；兜底用「连续 token 的 alnum 拼接」匹配（模型分词组与 Whisper token 不一致时）。
    """
    words = line.get("words") or []
    n = len(words)
    m = len(original_alnums)
    if not words or m == 0:
        return None
    alnums = [_norm_alnum(str(w.get("word", ""))) for w in words]
    # 1) 逐词精确匹配
    for i in range(n - m + 1):
        if alnums[i : i + m] == original_alnums:
            return i, m
    # 2) 连续拼接兜底
    target = "".join(original_alnums)
    for i in range(n):
        acc = ""
        for j in range(i, n):
            acc += alnums[j]
            if acc == target:
                return i, j - i + 1
            if len(acc) > len(target):
                break
    return None


def _replace_span(
    line: dict[str, Any], start_idx: int, count: int, new_stems: list[str]
) -> None:
    """把 [start_idx, start_idx+count) 的 token span 替换为 new_stems（就地改 line["words"]）。

    保留首 token 的前导空白与首字母大写约定、末 token 的尾随标点；时间戳按词长比例摊到新词上。
    """
    words = line["words"]
    span = words[start_idx : start_idx + count]
    first_word = span[0]["word"]
    last_word = span[-1]["word"]
    leading = first_word[: len(first_word) - len(first_word.lstrip())]
    body_first = first_word.lstrip()
    body_last = last_word.lstrip()
    i = len(body_last)
    while i > 0 and not body_last[i - 1].isalnum():
        i -= 1
    trailing = body_last[i:]
    cap = bool(body_first) and body_first[0].isupper()

    start_ts = span[0]["start"]
    end_ts = span[-1]["end"]
    total_len = sum(len(s) for s in new_stems) or 1
    new_tokens: list[dict[str, Any]] = []
    t = start_ts
    last = len(new_stems) - 1
    for j, stem in enumerate(new_stems):
        if j == 0 and cap:
            stem = stem[:1].upper() + stem[1:]
        word_str = (leading if j == 0 else " ") + stem + (trailing if j == last else "")
        dur = (end_ts - start_ts) * len(stem) / total_len
        new_tokens.append(
            {
                "word": word_str,
                "start": round(t, 3),
                "end": round(t + dur, 3),
                "probability": span[0].get("probability", 0.0)
                if j == 0
                else span[-1].get("probability", 0.0),
            }
        )
        t += dur
    new_tokens[-1]["end"] = end_ts
    words[start_idx : start_idx + count] = new_tokens


def correct_lines(
    lines: list[dict[str, Any]],
    provider: BaseLLMProvider,
    progress_cb: Any | None = None,
) -> dict[str, int]:
    """对基准轨做带置信度 ASR 纠错（支持短语级放宽），**就地**修正 lines 的 text 与 words。

    两阶段：先收集所有「应应用」的纠错决策（不落盘不改原文），全部批成功后统一应用——
    任一批失败则整体放弃（保留原文），避免出现「改了一半却报失败」的不一致状态。

    Returns:
        {"applied": 应用数, "skipped": 提出但未应用数}
    """
    if not lines:
        return {"applied": 0, "skipped": 0}
    ordered = sorted(lines, key=lambda x: x["start"])
    n = len(ordered)

    # 阶段一：收集决策 (line, start_idx, count, corrected_stems)
    decisions: list[tuple[dict[str, Any], int, int, list[str]]] = []
    skipped = 0
    for lo, hi in _make_batches(ordered):
        batch = ordered[lo:hi]
        payload = [
            {"index": i - lo, "text": l["text"]}
            for i, l in enumerate(batch, start=lo)
        ]
        prompt = render_prompt(
            "correct_asr",
            lines_json=json.dumps(payload, ensure_ascii=False, indent=1),
            count=len(batch),
        )
        resp = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
        corrections = parse_corrections_response(resp.content)
        for c in corrections:
            line_idx = c.get("line")
            if isinstance(line_idx, bool) or not isinstance(line_idx, (int, float)):
                continue
            line_idx = int(line_idx)
            if not (0 <= line_idx < len(batch)):
                continue
            original_alnums = [
                _norm_alnum(w) for w in _split_words(str(c.get("original") or ""))
            ]
            original_alnums = [w for w in original_alnums if w]
            corrected_stems = [
                _clean_stem(w) for w in _split_words(str(c.get("corrected") or ""))
            ]
            corrected_stems = [w for w in corrected_stems if w]
            confidence = str(c.get("confidence") or "low").lower()
            is_nonword = bool(c.get("original_is_nonword"))
            if not original_alnums or not corrected_stems:
                continue
            if not _should_apply(confidence, is_nonword):
                skipped += 1
                continue
            span = _find_span(batch[line_idx], original_alnums)
            if span is not None:
                decisions.append((batch[line_idx], span[0], span[1], corrected_stems))
        if progress_cb:
            progress_cb(hi / n * 100)

    # 阶段二：应用 + 重建被改动行的 text（保证 text 与 words 逐字一致）。
    # 同一行内按起始下标降序应用，避免前置 span 改动 token 数导致后续下标漂移。
    decisions.sort(key=lambda d: (id(d[0]), -d[1]))
    applied = 0
    modified: list[dict[str, Any]] = []
    seen: set[int] = set()
    for line, start_idx, count, stems in decisions:
        _replace_span(line, start_idx, count, stems)
        applied += 1
        if id(line) not in seen:
            seen.add(id(line))
            modified.append(line)
    for line in modified:
        if line.get("words"):
            line["text"] = "".join(w.get("word", "") for w in line["words"]).strip()

    logger.info("ASR 纠错完成：应用 %d 处，跳过 %d 处（版本 %s）", applied, skipped, PROMPT_VERSION)
    return {"applied": applied, "skipped": skipped}
