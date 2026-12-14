"""ASR 精校准（分支 2）：Fable 只判「这行有没有 ASR 错误」 + 实时 OCR 读画面英文硬字幕，
以 OCR 为准写回。

设计（精校准，Fable + OCR）：
- Fable 只做**检测**：逐行判断「有没有 ASR 听错的地方」，只报行号 + 理由，**不猜正确词**；
- 对每个被报错的行，用 ffmpeg 在该行 [start, end] 窗口内按间隔实时抽帧 OCR，
  只保留**英文**文本（画面硬字幕通常是中英双语，英文行即权威值）；滚动词幕单帧只显示
  一部分，按时间顺序把多帧文本拼接成完整英文行（_merge_sequential）；
- 把拼接出的完整英文行与 ASR 行做**词级 diff**，差异词即以 OCR 为准的纠正；
- **安全护栏**：只应用「等长词替换」（一词换一词，词数相等）——OCR 读到半截/多读时
  词数不等，宁可跳过也不删/插 ASR 词；整体相似度低于阈值视为读到别的字幕，放弃；
- 与分支 1 共用 `_replace_span`（保留首尾空白/大写/标点、时间戳按词长摊分）。

为什么是实时 OCR 而非复用既有 OCR 轨：既有 OCR 轨可能不存在（部分视频只跑过 Whisper），
且实时 OCR 只扫 Fable 报错的少数行（几帧），远快于整片 OCR。精校准是显式用户动作，代价可控。

注意：PaddleOCR 在本进程内加载（`SubtitleOCRExtractor.backend`），单次加载后复用于若干帧；
与整片 OCR 走子进程不同，这里是少量帧的定点读取，GIL 占用可接受（精校准非自动流水线）。
"""

import difflib
import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.ffmpeg import get_ffmpeg
from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt
from app.services.subtitle.asr_correct import _clean_stem, _make_batches, _replace_span, _split_words
from app.services.subtitle.llm_segment import _extract_json, _norm_alnum
from app.services.subtitle.ocr import SubtitleOCRExtractor, detect_language

logger = logging.getLogger(__name__)

# 提示词/结构版本：detect_asr_error.md 或匹配规则变化时 bump（无缓存，仅作日志溯源）
PROMPT_VERSION = "v1"

OCR_MIN_CONFIDENCE = 0.85   # 单框 OCR 置信度下限（低于视为读不清，丢弃）
OCR_LINE_SIM = 0.5          # OCR 行与 ASR 行整体相似度下限（低于视为读到别的字幕，放弃）
OCR_SAMPLE_INTERVAL = 0.8   # 行窗口内抽帧的最小间隔（秒）；滚动词幕需连续多帧拼接
MAX_FRAMES_PER_LINE = 16    # 每行最多抽帧数（长行自动放大间隔，控制 OCR 成本）
MAX_FLAGGED_LINES = 30      # 单次精校准最多 OCR 多少行（安全上限，防 Fable 误报刷屏）


def parse_error_response(content: str) -> list[int]:
    """解析检测 JSON：{"errors": [{"line": 0, "reason": "..."}]} → 行号列表（去重升序）。

    Raises LLMResegmentError（借用断句错误类型，调用方 best-effort）。
    """
    data = _extract_json(content)
    errors = data.get("errors")
    if not isinstance(errors, list):
        raise ValueError("检测响应缺少 errors 数组")
    out: set[int] = set()
    for e in errors:
        if not isinstance(e, dict):
            continue
        line = e.get("line")
        if isinstance(line, bool) or not isinstance(line, (int, float)):
            continue
        out.add(int(line))
    return sorted(out)


def _detect_error_lines(
    lines: list[dict[str, Any]], provider: BaseLLMProvider, progress_cb: Any | None = None
) -> list[dict[str, Any]]:
    """Fable 逐批检测，返回被报「有 ASR 错误」的行 dict 列表。"""
    ordered = sorted(lines, key=lambda x: x["start"])
    n = len(ordered)
    flagged: list[dict[str, Any]] = []
    for lo, hi in _make_batches(ordered):
        batch = ordered[lo:hi]
        payload = [
            {"index": i - lo, "text": l["text"]} for i, l in enumerate(batch, start=lo)
        ]
        prompt = render_prompt(
            "detect_asr_error",
            lines_json=json.dumps(payload, ensure_ascii=False, indent=1),
            count=len(batch),
        )
        resp = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
        for local in parse_error_response(resp.content):
            if 0 <= local < len(batch):
                flagged.append(batch[local])
        if progress_cb:
            progress_cb(hi / n * 100)
    return flagged


def _extract_frame(video_path: str, timestamp: float, out_dir: Path) -> str | None:
    """ffmpeg 抽一帧到 out_dir，返回图片路径；失败返回 None。"""
    out = out_dir / f"frame_{timestamp:.2f}.jpg"
    cmd = [
        get_ffmpeg(), "-y", "-ss", str(round(timestamp, 2)),
        "-i", video_path, "-frames:v", "1", "-q:v", "3", str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out.exists():
        return None
    return str(out)


def _ocr_english_texts(backend: Any, image_path: str) -> list[tuple[str, float]]:
    """OCR 一帧，返回 (英文文本, 置信度) 列表，按从上到下排序（已按语言/置信度过滤）。

    滚动词幕/换行字幕一帧可能出多个英文框，按 y 中心排序保证阅读顺序正确。
    """
    results = backend.recognize(image_path)
    out: list[tuple[float, str, float]] = []
    for box, text, conf in results:
        text = (text or "").strip()
        if not text:
            continue
        if detect_language(text) != "en":
            continue
        if conf < OCR_MIN_CONFIDENCE:
            continue
        ys = [p[1] for p in box]
        out.append((sum(ys) / len(ys), text, float(conf)))
    out.sort(key=lambda x: x[0])  # y 中心升序 = 从上到下
    return [(text, conf) for _, text, conf in out]


def _merge_sequential(texts: list[str]) -> str:
    """按时间顺序拼接滚动词幕的多帧文本：去重重叠后缀/前缀，无重叠则用空格衔接。

    例：["how to master", "how to master the most underrated", "yet vital social skills"]
      → "how to master the most underrated yet vital social skills"。
    """
    merged = ""
    for t in texts:
        t = " ".join(t.split())  # 归一内部空白
        if not t or t in merged:
            continue
        max_ov = min(len(merged), len(t))
        overlap = 0
        for k in range(max_ov, 0, -1):
            if merged[-k:] == t[:k]:
                overlap = k
                break
        suffix = t[overlap:]
        if overlap == 0 and merged:
            merged += " " + suffix
        else:
            merged += suffix
    return merged.strip()


def _read_subtitle_line(
    backend: Any, video_path: str, line: dict[str, Any], work_dir: Path
) -> str | None:
    """在该行 [start, end] 窗口内按间隔抽帧 OCR，拼接成完整英文硬字幕行。

    滚动词幕单帧只显示一部分，需连续多帧按时间顺序拼接（_merge_sequential）。
    """
    start, end = line["start"], line["end"]
    dur = max(end - start, 0.01)
    interval = max(OCR_SAMPLE_INTERVAL, dur / MAX_FRAMES_PER_LINE)
    texts_in_order: list[str] = []
    ts = start
    while ts <= end + 1e-6:
        img = _extract_frame(video_path, ts, work_dir)
        if img:
            try:
                texts_in_order.extend(t for t, _ in _ocr_english_texts(backend, img))
            except Exception as exc:
                logger.warning("OCR 单帧失败：%s", exc)
        ts += interval
    if not texts_in_order:
        return None
    return _merge_sequential(texts_in_order)


def _diff_ocr_to_asr(
    line: dict[str, Any], ocr_text: str
) -> list[tuple[int, int, list[str]]]:
    """词级 diff OCR 行 vs ASR 行，返回「以 OCR 为准」的替换 (start_idx, count, new_stems)。

    安全护栏：整体相似度 < OCR_LINE_SIM 视为读到别的字幕 → 返回空；只应用**等长替换**
    （词数相等），OCR 半截/多读导致的词数不等一律跳过（不删、不插 ASR 词）。
    """
    words = line.get("words") or []
    if not words:
        return []
    asr_alnum = [_norm_alnum(str(w.get("word", ""))) for w in words]
    ocr_tokens = _split_words(ocr_text)
    ocr_alnum = [_norm_alnum(t) for t in ocr_tokens]
    sm = difflib.SequenceMatcher(None, asr_alnum, ocr_alnum)
    if sm.ratio() < OCR_LINE_SIM:
        return []
    changes: list[tuple[int, int, list[str]]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace":
            continue
        if i2 - i1 != j2 - j1:  # 词数不等：OCR 半截/多读，跳过（安全）
            continue
        new_stems = [_clean_stem(t) for t in ocr_tokens[j1:j2]]
        new_stems = [s for s in new_stems if s]
        if not new_stems or len(new_stems) != (i2 - i1):
            continue
        changes.append((i1, i2 - i1, new_stems))
    return changes


def correct_lines_with_ocr(
    lines: list[dict[str, Any]],
    video_path: str,
    provider: BaseLLMProvider,
    progress_cb: Any | None = None,
) -> dict[str, int]:
    """精校准：Fable 检测错误行 → 实时 OCR 读硬字幕 → 以 OCR 为准替换差异词（就地改 lines）。

    Returns:
        {"applied": 应用处数, "skipped": 报错但未应用行数, "detected": Fable 报错行数}
    """
    if not lines:
        return {"applied": 0, "skipped": 0, "detected": 0}
    flagged = _detect_error_lines(lines, provider, progress_cb)[:MAX_FLAGGED_LINES]
    detected = len(flagged)
    if not flagged:
        return {"applied": 0, "skipped": 0, "detected": 0}

    extractor = SubtitleOCRExtractor()
    backend = extractor.backend  # 懒加载 PaddleOCR（一次性）

    applied = 0
    skipped = 0
    modified: set[int] = set()
    with tempfile.TemporaryDirectory(prefix="echolearn_ocr_correct_") as tmp:
        work_dir = Path(tmp)
        for line in flagged:
            if not line.get("words"):
                skipped += 1
                continue
            ocr_text = _read_subtitle_line(backend, video_path, line, work_dir)
            if not ocr_text:
                skipped += 1
                continue
            changes = _diff_ocr_to_asr(line, ocr_text)
            if not changes:
                skipped += 1
                continue
            # 同一行按起始下标降序应用，避免前置替换改变后续下标
            for start_idx, count, stems in sorted(changes, key=lambda c: -c[0]):
                _replace_span(line, start_idx, count, stems)
                applied += 1
            modified.add(id(line))

    for line in flagged:
        if id(line) in modified and line.get("words"):
            line["text"] = "".join(w.get("word", "") for w in line["words"]).strip()

    logger.info(
        "ASR 精校准（OCR）：检测 %d 行，应用 %d 处，未应用 %d 行（版本 %s）",
        detected, applied, skipped, PROMPT_VERSION,
    )
    return {"applied": applied, "skipped": skipped, "detected": detected}
