"""听写整句解析与句内意群拆分：LLM 结果按片段和参考文本缓存。"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.core.paths import DATA_DIR
from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt

ANALYSIS_CACHE_DIR = DATA_DIR / "cache" / "sentence_analysis"
CHUNKS_CACHE_DIR = DATA_DIR / "cache" / "sentence_chunks"
TRANSLATE_CACHE_DIR = DATA_DIR / "cache" / "sentence_translate"
PROMPT_VERSION = "v2"


def _extract_json(content: str) -> dict[str, Any]:
    text = content.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if match:
        text = match.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"响应中未找到 JSON 对象：{text[:100]}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("响应不是 JSON 对象")
    return data


def _format_explanation(item: Any) -> str:
    if not isinstance(item, dict):
        return str(item).strip()
    # 模型常把结构项返回成 {segment, explanation}，转成可读文本而非 Python dict 字符串
    text = next(
        (str(item[k]).strip() for k in ("segment", "text", "part", "phrase") if item.get(k)),
        "",
    )
    explanation = next(
        (str(item[k]).strip() for k in ("explanation", "note", "meaning", "description") if item.get(k)),
        "",
    )
    if text and explanation:
        return f"{text}：{explanation}"
    return explanation or text or json.dumps(item, ensure_ascii=False)


def parse_sentence_analysis(content: str) -> dict[str, Any]:
    """解析并校验整句解析输出，列表项统一为可读讲解字符串。"""
    data = _extract_json(content)
    pattern = str(data.get("pattern") or "").strip()
    if not pattern:
        raise RuntimeError("整句解析缺少 pattern")
    result: dict[str, Any] = {"pattern": pattern}
    for key in ("structure", "difficulties", "highlights"):
        value = data.get(key) or []
        if not isinstance(value, list):
            raise RuntimeError(f"整句解析的 {key} 不是数组")
        result[key] = [_format_explanation(item) for item in value if _format_explanation(item)]
    return result


def parse_sentence_chunks(content: str) -> list[str]:
    data = _extract_json(content)
    clauses = data.get("clauses")
    if not isinstance(clauses, list) or not clauses:
        raise RuntimeError("句内拆分缺少 clauses 数组")
    return [str(c).strip() for c in clauses if str(c).strip()]


def _cache_path(directory: Path, segment_id: int, reference: str) -> Path:
    digest = hashlib.sha256(reference.encode("utf-8")).hexdigest()[:16]
    return directory / f"{segment_id}_{digest}_{PROMPT_VERSION}.json"


def _read_cache(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_cache(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _reference(db, segment_id: int, reference_track: str) -> str:
    from app.services.dictation.service import get_reference_text

    return get_reference_text(db, segment_id, reference_track)


def analyze_sentence(
    db, segment_id: int, reference_track: str, provider: BaseLLMProvider | None = None
) -> dict[str, Any]:
    """整句英语指导；同一 segment_id + 参考文本 hash 命中缓存时零 LLM 调用。"""
    reference = _reference(db, segment_id, reference_track)
    path = _cache_path(ANALYSIS_CACHE_DIR, segment_id, reference)
    cached = _read_cache(path)
    if isinstance(cached, dict) and cached.get("pattern"):
        return cached
    if provider is None:
        from app.services.llm.openai_compatible import create_segment_provider

        provider = create_segment_provider()
    prompt = render_prompt("sentence_analysis", sentence=reference)
    response = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
    analysis = parse_sentence_analysis(response.content)
    _write_cache(path, analysis)
    return analysis


def _norm_alnum(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def _interpolated_spans(
    reference: str, clauses: list[str], start: float, end: float
) -> list[tuple[float, float]]:
    """按参考文本字符比例估算每个意群的时间跨度（最后兜底）。"""
    total = max(1, len(_norm_alnum(reference)))
    consumed = 0
    spans: list[tuple[float, float]] = []
    for clause in clauses:
        span_start = start + (end - start) * consumed / total
        consumed += len(_norm_alnum(clause))
        span_end = start + (end - start) * consumed / total
        spans.append((round(span_start, 3), round(span_end, 3)))
    return spans


def _text_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def _map_by_asr_alignment(
    clauses: list[str], words: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """按 ASR 词序列与分句文本的相似度切分，容忍个别 ASR 词形差异。"""
    import difflib

    asr_tokens = [_text_tokens(str(w.get("word") or "")) for w in words]
    wi = 0
    result: list[dict[str, Any]] = []
    for clause in clauses:
        target = _text_tokens(clause)
        best_j = 0
        best_score = 0.0
        for j in range(wi + 1, len(words) + 1):
            tokens = [token for word_tokens in asr_tokens[wi:j] for token in word_tokens]
            score = difflib.SequenceMatcher(None, " ".join(target), " ".join(tokens)).ratio()
            if score > best_score:
                best_j, best_score = j, score
        if best_score < 0.7 or best_j == 0:
            return None
        matched = words[wi:best_j]
        result.append({
            "text": clause,
            "start": float(matched[0]["start"]),
            "end": float(matched[-1]["end"]),
        })
        wi = best_j
    if wi != len(words):
        return None
    return result


def _map_by_time_overlap(
    reference: str,
    clauses: list[str],
    words: list[dict[str, Any]],
    start: float,
    end: float,
) -> list[dict[str, Any]] | None:
    """文本不完全一致时，按估算跨度与 ASR 词时间戳的时间重叠归属各词。"""
    spans = _interpolated_spans(reference, clauses, start, end)
    result: list[dict[str, Any]] = []
    for clause, (span_start, span_end) in zip(clauses, spans):
        kept = [
            w for w in words
            if span_start <= (float(w["start"]) + float(w["end"])) / 2 < span_end
        ]
        if not kept:
            midpoint = (span_start + span_end) / 2
            kept = [min(words, key=lambda w: abs((float(w["start"]) + float(w["end"])) / 2 - midpoint))]
        result.append({
            "text": clause,
            "start": float(kept[0]["start"]),
            "end": float(kept[-1]["end"]),
        })
    return result


def compute_chunk_timings(
    reference: str,
    clauses: list[str],
    words: list[dict[str, Any]] | None,
    start: float,
    end: float,
) -> list[dict[str, Any]]:
    """把连续意群映射到原句时间轴；有词级时间戳精确取首尾词，否则按字符插值。"""
    if not clauses or _norm_alnum("".join(clauses)) != _norm_alnum(reference):
        raise RuntimeError("分句文本未完整覆盖原句")
    if words:
        result: list[dict[str, Any]] = []
        wi = 0
        exact = True
        for clause in clauses:
            target = _norm_alnum(clause)
            matched: list[dict[str, Any]] = []
            while wi < len(words):
                matched.append(words[wi])
                wi += 1
                text = "".join(str(w.get("word") or "") for w in matched)
                if _norm_alnum(text) == target:
                    break
            else:
                exact = False
                break
            result.append({
                "text": clause,
                "start": float(matched[0]["start"]),
                "end": float(matched[-1]["end"]),
            })
        if exact and wi == len(words):
            return result
        # 参考轨无词时间戳、改用 en_asr 词时间戳时，ASR 与参考文本可能有个别词差异：
        # 先按 ASR 词序列文本相似对齐，失败再按估算跨度与 ASR 词时间戳的时间重叠映射。
        aligned = _map_by_asr_alignment(clauses, words)
        if aligned:
            return aligned
        overlapped = _map_by_time_overlap(reference, clauses, words, start, end)
        if overlapped:
            return overlapped

    # 无词级时间戳时沿用 AI 断句的字符比例插值策略
    return [
        {"text": clause, "start": span[0], "end": span[1]}
        for clause, span in zip(clauses, _interpolated_spans(reference, clauses, start, end))
    ]


def get_sentence_chunks(
    db, segment_id: int, reference_track: str, provider: BaseLLMProvider | None = None
) -> list[dict[str, Any]]:
    """获取句内意群及其时间轴，不改变 Segment 本身。"""
    import json as _json

    from sqlalchemy import select

    from app.models import Segment, SegmentText, SubtitleTrack

    segment = db.get(Segment, segment_id)
    if segment is None:
        raise RuntimeError(f"片段不存在：{segment_id}")
    reference = _reference(db, segment_id, reference_track)
    path = _cache_path(CHUNKS_CACHE_DIR, segment_id, reference)
    clauses = _read_cache(path)
    if not isinstance(clauses, list) or not clauses:
        if provider is None:
            from app.services.llm.openai_compatible import create_segment_provider

            provider = create_segment_provider()
        prompt = render_prompt("sentence_chunks", sentence=reference)
        response = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
        clauses = parse_sentence_chunks(response.content)
        _write_cache(path, clauses)

    rows = db.execute(
        select(SubtitleTrack.kind, SegmentText.words_json)
        .join(SegmentText, SegmentText.track_id == SubtitleTrack.id)
        .where(SegmentText.segment_id == segment_id, SegmentText.words_json.isnot(None))
    ).all()
    by_kind = {kind: _json.loads(words_json) for kind, words_json in rows if words_json}
    words = by_kind.get(reference_track) or by_kind.get("en_asr") or next(iter(by_kind.values()), None)
    return compute_chunk_timings(reference, clauses, words, segment.start, segment.end)


def translate_review_sentence(
    db, segment_id: int, provider: BaseLLMProvider | None = None
) -> str:
    """听写/复习共用的逐句即时翻译；segment + 参考文本 hash 缓存。"""
    from app.models import Segment

    if db.get(Segment, segment_id) is None:
        raise RuntimeError(f"片段不存在：{segment_id}")
    from app.services.dictation.service import get_reference_text

    reference = ""
    for kind in ("en_original", "en_asr", "en_ai_translate"):
        try:
            reference = get_reference_text(db, segment_id, kind)
            break
        except RuntimeError:
            continue
    if not reference:
        raise RuntimeError("该句没有可翻译的英文文本")
    path = _cache_path(TRANSLATE_CACHE_DIR, segment_id, reference)
    cached = _read_cache(path)
    if isinstance(cached, str) and cached.strip():
        return cached
    if provider is None:
        from app.services.llm.openai_compatible import create_segment_provider

        provider = create_segment_provider()
    prompt = render_prompt("review_translate", sentence=reference)
    response = provider.chat([LLMMessage(role="user", content=prompt)], temperature=0.2)
    translated = response.content.strip()
    if not translated:
        raise RuntimeError("AI 翻译返回为空")
    _write_cache(path, translated)
    return translated


def parse_selection_analysis(content: str) -> dict[str, Any]:
    """解析划句翻译输出：translation + pattern + structure/difficulties/highlights。"""
    data = _extract_json(content)
    translation = str(data.get("translation") or "").strip()
    if not translation:
        raise RuntimeError("划句翻译缺少 translation")
    result: dict[str, Any] = {"translation": translation}
    pattern = str(data.get("pattern") or "").strip()
    if pattern:
        result["pattern"] = pattern
    for key in ("structure", "difficulties", "highlights"):
        value = data.get(key) or []
        if not isinstance(value, list):
            raise RuntimeError(f"划句翻译的 {key} 不是数组")
        result[key] = [_format_explanation(item) for item in value if _format_explanation(item)]
    return result


def analyze_selection(
    text: str, context: str = "", provider: BaseLLMProvider | None = None
) -> dict[str, Any]:
    """划句翻译：翻译选中的英文片段，并给出句型/结构/难点/亮点（投喂上下文求准确）。"""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("选中文本为空")
    if provider is None:
        from app.services.llm.openai_compatible import create_segment_provider

        provider = create_segment_provider()
    prompt = render_prompt(
        "selection_analysis", text=text, context=(context or "").strip() or "（无）"
    )
    response = provider.chat([LLMMessage(role="user", content=prompt)], temperature=0.2, json_mode=True)
    return parse_selection_analysis(response.content)
