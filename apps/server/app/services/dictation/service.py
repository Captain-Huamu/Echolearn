"""听写业务逻辑：提交比对评分入库、错题查询。"""

import json
import logging
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import DictationAttempt, Segment, SegmentText, SubtitleTrack
from app.services.dictation.diff import diff_words
from app.services.dictation.score import WRONG_SEGMENT_THRESHOLD, compute_score

logger = logging.getLogger(__name__)

# 参考答案轨道优先级（前端默认选择也按此）
# OCR 英文是真实烧录字幕但可能有识别噪声，排在 ASR 后
REFERENCE_KIND_PRIORITY = ["en_original", "en_asr", "en_ocr", "en_ai_translate"]


def get_reference_text(db: Session, segment_id: int, kind: str) -> str:
    """取指定片段在指定轨道上的参考文本。"""
    row = db.scalar(
        select(SegmentText.text)
        .join(SubtitleTrack, SegmentText.track_id == SubtitleTrack.id)
        .where(SegmentText.segment_id == segment_id, SubtitleTrack.kind == kind)
    )
    if row is None:
        raise RuntimeError(f"片段 {segment_id} 没有 {kind} 轨文本（请先对齐字幕）")
    return row


def available_reference_kinds(db: Session, video_id: int) -> list[str]:
    """查询视频可用的参考答案轨道（有对齐文本的轨道，按优先级排序）。"""
    rows = db.scalars(
        select(SubtitleTrack.kind)
        .join(SegmentText, SegmentText.track_id == SubtitleTrack.id)
        .where(SubtitleTrack.video_id == video_id)
        .distinct()
    ).all()
    kinds = set(rows)
    return [k for k in REFERENCE_KIND_PRIORITY if k in kinds]


def submit_attempt(
    db: Session,
    segment_id: int,
    user_input: str,
    reference_track: str,
    replay_count: int = 0,
    hint_count: int = 0,
    duration_ms: int = 0,
    uk_us: bool = True,
) -> dict[str, Any]:
    """比对评分并写入 DictationAttempt，返回 {score, diff, attempt_id}。"""
    segment = db.get(Segment, segment_id)
    if segment is None:
        raise RuntimeError(f"片段不存在：{segment_id}")
    reference = get_reference_text(db, segment_id, reference_track)

    diff = diff_words(reference, user_input, uk_us=uk_us)
    score = compute_score(diff, replay_count, hint_count)

    attempt = DictationAttempt(
        segment_id=segment_id,
        user_input=user_input,
        reference_track=reference_track,
        score=score,
        diff_json=json.dumps(diff, ensure_ascii=False),
        duration_ms=duration_ms,
        replay_count=replay_count,
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    logger.info("听写提交：segment=%d score=%.1f replay=%d hint=%d",
                segment_id, score, replay_count, hint_count)

    # 联动复习系统：已有错词卡记录错误类型；低分自动建句卡/重置
    from app.services.srs.service import tag_words_from_diff, upsert_segment_card

    tag_words_from_diff(db, diff)
    upsert_segment_card(db, segment_id, score)

    return {
        "attempt_id": attempt.id,
        "score": score,
        "diff": diff,
        "reference": reference,
    }


def get_wrong_segments(
    db: Session, video_id: int, threshold: float = WRONG_SEGMENT_THRESHOLD
) -> list[int]:
    """只练错题：返回视频中「最近一次提交得分 < 阈值」的片段 id 列表（按片段序号排序）。"""
    # 每句最近一次尝试
    attempts = db.scalars(
        select(DictationAttempt)
        .join(Segment, DictationAttempt.segment_id == Segment.id)
        .where(Segment.video_id == video_id)
        .order_by(DictationAttempt.created_at.desc())
    ).all()
    latest: dict[int, float] = {}
    for a in attempts:
        if a.segment_id not in latest:
            latest[a.segment_id] = a.score
    wrong_ids = [sid for sid, score in latest.items() if score < threshold]
    # 按片段 index 排序
    if not wrong_ids:
        return []
    order = {
        row.id: row.index
        for row in db.execute(
            select(Segment.id, Segment.index).where(Segment.id.in_(wrong_ids))
        )
    }
    return sorted(wrong_ids, key=lambda sid: order.get(sid, 0))


def dictation_progress_map(db: Session, video_ids: list[int]) -> dict[int, dict[str, Any]]:
    """批量计算素材库卡片的听写进度（一次分组联查，不随视频数增加查询）。

    last_index 为已练到的 1 基序号；最大片段 index=0 时也显示「第 1/M 句」。
    """
    if not video_ids:
        return {}
    rows = db.execute(
        select(
            Segment.video_id,
            func.count(func.distinct(Segment.id)),
            func.max(case((DictationAttempt.id.is_not(None), Segment.index), else_=None)),
        )
        .outerjoin(DictationAttempt, DictationAttempt.segment_id == Segment.id)
        .where(Segment.video_id.in_(video_ids))
        .group_by(Segment.video_id)
    ).all()
    stats = {vid: (total, max_index) for vid, total, max_index in rows}
    result: dict[int, dict[str, Any]] = {}
    for vid in video_ids:
        total, max_index = stats.get(vid, (0, None))
        if max_index is None or total <= 0:
            result[vid] = {"practiced": False, "last_index": 0, "total": total, "percent": 0}
            continue
        last_index = min(max_index + 1, total)
        result[vid] = {
            "practiced": True,
            "last_index": last_index,
            "total": total,
            "percent": round(last_index / total * 100),
        }
    return result


# 听写总结中无需反复强调的冠词、助动词、系动词与常见介/连词
FUNCTION_WORDS = {
    "a", "an", "the", "and", "or", "but", "nor", "so", "yet",
    "of", "to", "in", "on", "at", "by", "for", "from", "with", "as",
    "is", "are", "am", "was", "were", "be", "been", "being",
    "do", "does", "did", "have", "has", "had",
    "will", "would", "shall", "should", "can", "could", "may", "might", "must",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them",
    "my", "your", "his", "its", "our", "their", "this", "that", "these", "those",
}


def _verb_form_stems(word: str) -> set[str]:
    """提取规则动词 -ed/-ing 形态的可能词干，用于可识别的时态/形态错误。"""
    stems = {word}
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) > len(suffix) + 2:
            root = word[: -len(suffix)]
            stems.update({root, root + "e"})
            if len(root) > 2 and root[-1] == root[-2]:
                stems.add(root[:-1])
    if word.endswith("ied"):
        stems.add(word[:-3] + "y")
    return stems


def _is_tense_form_error(ref: str, user_input: str) -> bool:
    ref, user_input = ref.lower(), user_input.lower()
    return bool(
        (ref.endswith(("ed", "ing")) or user_input.endswith(("ed", "ing")))
        and _verb_form_stems(ref) & _verb_form_stems(user_input)
    )


def summarize_error_words(
    attempt_diffs: list[list[dict[str, Any]]], limit: int = 5
) -> list[dict[str, Any]]:
    """汇总本轮错词：过滤功能词，保留漏听/听错类型并标注可识别的时态错误。"""
    grouped: dict[str, dict[str, Any]] = {}
    for diff in attempt_diffs:
        for entry in diff:
            kind = entry.get("type")
            word = entry.get("ref")
            if kind not in ("wrong", "spelling", "missing") or not word:
                continue
            word = str(word).lower()
            if word in FUNCTION_WORDS:
                continue
            item = grouped.setdefault(word, {"word": word, "count": 0, "kinds": set(), "tense": False})
            item["count"] += 1
            item["kinds"].add(kind)
            if kind != "missing" and entry.get("input") and _is_tense_form_error(
                word, str(entry["input"])
            ):
                item["tense"] = True
    ranked = sorted(grouped.values(), key=lambda item: item["count"], reverse=True)
    return [
        {**item, "kinds": sorted(item["kinds"])}
        for item in ranked[:limit]
    ]
