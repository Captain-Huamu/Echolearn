"""复习卡业务逻辑：自动建卡、到期查询、答题更新 SM-2、错词分类。"""

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DictationAttempt, ReviewCard, Segment, SegmentText, SubtitleTrack, Video, VocabularyWord
from app.services.srs.sm2 import AUTO_CARD_THRESHOLD, review, score_to_quality

logger = logging.getLogger(__name__)


def upsert_segment_card(db: Session, segment_id: int, score: float) -> ReviewCard | None:
    """听写低分时自动创建/重置句子复习卡；高分则推进已有卡片的 SM-2 状态。

    每次提交都会更新卡片（若存在）；无卡片且低分时创建。
    """
    quality = score_to_quality(score)
    card = db.scalar(select(ReviewCard).where(ReviewCard.segment_id == segment_id))
    if card is None:
        if score >= AUTO_CARD_THRESHOLD:
            return None  # 高分且无卡：无需创建
        card = ReviewCard(segment_id=segment_id)
        db.add(card)
        db.flush()  # 让 ORM 默认值（ease_factor=2.5 等）生效
        logger.info("低分（%.1f）自动创建复习卡：segment=%d", score, segment_id)
        # 新建的卡立即到期（当天即可复习），SM-2 状态仍按本次得分推进
        state = review(quality, card.ease_factor, card.interval, card.repetitions)
        card.ease_factor = state["ease_factor"]
        card.interval = state["interval"]
        card.repetitions = state["repetitions"]
        card.due_at = datetime.now()
        db.commit()
        db.refresh(card)
        return card
    state = review(quality, card.ease_factor, card.interval, card.repetitions)
    card.ease_factor = state["ease_factor"]
    card.interval = state["interval"]
    card.repetitions = state["repetitions"]
    card.due_at = state["due_at"]
    db.commit()
    db.refresh(card)
    return card


def create_word_card(db: Session, word_id: int) -> ReviewCard:
    """生词加入时创建单词复习卡（已存在则复用）。"""
    card = db.scalar(select(ReviewCard).where(ReviewCard.word_id == word_id))
    if card is None:
        card = ReviewCard(word_id=word_id, due_at=datetime.now())
        db.add(card)
        db.commit()
        db.refresh(card)
    return card


def tag_words_from_diff(db: Session, diff: list[dict[str, Any]]) -> int:
    """听写提交时把已有错词卡标记为拼写/听错或漏听；返回实际改标卡数。"""
    latest: dict[str, str] = {}
    for entry in diff:
        word = str(entry.get("ref") or "").lower()
        kind = entry.get("type")
        if word and kind in ("spelling", "wrong", "missing"):
            latest[word] = "missing" if kind == "missing" else "spelling"
    changed = 0
    for word, error_type in latest.items():
        entry = db.scalar(select(VocabularyWord).where(VocabularyWord.word == word))
        if entry is None:
            continue
        card = db.scalar(select(ReviewCard).where(ReviewCard.word_id == entry.id))
        if card is not None and card.error_type != error_type:
            card.error_type = error_type
            changed += 1
    if changed:
        db.commit()
    return changed


def _error_type_from_attempt(attempt: DictationAttempt, word: str) -> str | None:
    try:
        diff = json.loads(attempt.diff_json or "[]")
    except json.JSONDecodeError:
        return None
    for entry in diff:
        if str(entry.get("ref") or "").lower() == word.lower():
            kind = entry.get("type")
            if kind == "missing":
                return "missing"
            if kind in ("wrong", "spelling"):
                return "spelling"
    return None


def backfill_error_types(db: Session) -> dict[str, int]:
    """按带出处生词的历史听写 diff 回填错词卡分类；返回分类总数与变更数。"""
    rows = db.execute(
        select(ReviewCard, VocabularyWord)
        .join(VocabularyWord, ReviewCard.word_id == VocabularyWord.id)
        .where(VocabularyWord.context_segment_id.isnot(None))
    ).all()
    changed = 0
    counts = {"spelling": 0, "missing": 0, "unknown": 0}
    for card, word in rows:
        error_type = "unknown"
        attempts = db.scalars(
            select(DictationAttempt)
            .where(DictationAttempt.segment_id == word.context_segment_id)
            .order_by(DictationAttempt.created_at.desc(), DictationAttempt.id.desc())
        ).all()
        for attempt in attempts:
            found = _error_type_from_attempt(attempt, word.word)
            if found:
                error_type = found
                break
        if card.error_type != error_type:
            card.error_type = error_type
            changed += 1
        counts[error_type] += 1
    if changed:
        db.commit()
    return {"total": len(rows), "changed": changed, **counts}


def delete_card(db: Session, card_id: int) -> None:
    card = db.get(ReviewCard, card_id)
    if card is None:
        raise RuntimeError(f"复习卡不存在：{card_id}")
    db.delete(card)
    db.commit()


def answer_card(
    db: Session, card_id: int, quality: int | None = None, score: float | None = None
) -> ReviewCard:
    """答题后按 SM-2 更新卡片。score 优先映射为 quality。"""
    card = db.get(ReviewCard, card_id)
    if card is None:
        raise RuntimeError(f"复习卡不存在：{card_id}")
    if quality is None:
        if score is None:
            raise RuntimeError("answer 需要 quality 或 score 之一")
        quality = score_to_quality(score)
    state = review(quality, card.ease_factor, card.interval, card.repetitions)
    card.ease_factor = state["ease_factor"]
    card.interval = state["interval"]
    card.repetitions = state["repetitions"]
    card.due_at = state["due_at"]
    db.commit()
    db.refresh(card)
    logger.info("复习卡 %d 答题：quality=%d → interval=%d 天，due=%s",
                card_id, quality, card.interval, card.due_at.date())
    return card


def _segment_context(db: Session, segment_id: int | None) -> dict[str, Any] | None:
    """复习卡溯源：视频标题、视频 id 与句序号（0 基，前端显示时 +1）。"""
    if segment_id is None:
        return None
    seg = db.get(Segment, segment_id)
    if seg is None:
        return None
    video = db.get(Video, seg.video_id)
    return {
        "video_id": seg.video_id,
        "video_title": video.title if video else f"视频 {seg.video_id}",
        "segment_id": seg.id,
        "segment_index": seg.index,
    }


def _fallback_word_contexts(db: Session, words: list[VocabularyWord]) -> dict[int, dict[str, Any]]:
    """错词出处为空或指向已删除 Segment 时，按历史听写/现有字幕反查可用位置。"""
    remaining = {
        w.id: w.word.lower()
        for w in words
        if _segment_context(db, w.context_segment_id) is None
    }
    contexts: dict[int, dict[str, Any]] = {}
    if not remaining:
        return contexts
    attempts = db.scalars(
        select(DictationAttempt)
        .order_by(DictationAttempt.created_at.desc(), DictationAttempt.id.desc())
    ).all()
    for attempt in attempts:
        try:
            diff = json.loads(attempt.diff_json or "[]")
        except json.JSONDecodeError:
            continue
        tokens = {
            str(entry.get("ref") or "").lower()
            for entry in diff
            if entry.get("ref")
        } | {
            str(entry.get("input") or "").lower()
            for entry in diff
            if entry.get("input")
        }
        for word_id, word in list(remaining.items()):
            if word in tokens:
                context = _segment_context(db, attempt.segment_id)
                if context:
                    contexts[word_id] = context
                    del remaining[word_id]
        if not remaining:
            break
    # 旧尝试对应的 Segment 可能已被重新对齐删除：在现有字幕文本里补查可用出处
    for word_id, word in remaining.items():
        segment_id = db.scalar(
            select(SegmentText.segment_id)
            .where(SegmentText.text.like(f"%{word}%"))
            .limit(1)
        )
        if segment_id:
            context = _segment_context(db, segment_id)
            if context:
                contexts[word_id] = context
    return contexts


def get_due_cards(
    db: Session,
    now: datetime | None = None,
    card_type: str | None = None,
    error_type: str | None = None,
) -> list[dict[str, Any]]:
    """今日待复习卡片；可按卡类型与错词错误类型过滤。"""
    now = now or datetime.now()
    cards = db.scalars(
        select(ReviewCard)
        .where(ReviewCard.due_at.isnot(None), ReviewCard.due_at <= now)
        .order_by(ReviewCard.due_at)
    ).all()
    word_ids = [card.word_id for card in cards if card.word_id is not None]
    word_rows = db.scalars(
        select(VocabularyWord).where(VocabularyWord.id.in_(word_ids))
    ).all() if word_ids else []
    fallback_contexts = _fallback_word_contexts(db, list(word_rows))
    result: list[dict[str, Any]] = []
    for card in cards:
        actual_type = "segment" if card.segment_id is not None else "word"
        if card_type and actual_type != card_type:
            continue
        if error_type and (actual_type != "word" or card.error_type != error_type):
            continue
        if card.segment_id is not None:
            seg = db.get(Segment, card.segment_id)
            if seg is None:
                continue  # 片段已删除的孤儿卡跳过
            texts = db.execute(
                select(SubtitleTrack.kind, SegmentText.text)
                .join(SegmentText, SegmentText.track_id == SubtitleTrack.id)
                .where(SegmentText.segment_id == seg.id)
            ).all()
            last_score = db.scalar(
                select(DictationAttempt.score)
                .where(DictationAttempt.segment_id == seg.id)
                .order_by(DictationAttempt.created_at.desc(), DictationAttempt.id.desc())
                .limit(1)
            )
            result.append({
                "id": card.id,
                "type": "segment",
                "segment": {
                    "id": seg.id, "video_id": seg.video_id, "index": seg.index,
                    "start": seg.start, "end": seg.end,
                    "texts": {kind: text for kind, text in texts},
                },
                "last_score": last_score,
                "context": _segment_context(db, seg.id),
                "repetitions": card.repetitions,
                "interval": card.interval,
                "due_at": card.due_at.isoformat() if card.due_at else None,
            })
        elif card.word_id is not None:
            word = db.get(VocabularyWord, card.word_id)
            if word is None:
                continue
            display_meaning = word.meaning
            if not display_meaning and word.meanings_json:
                try:
                    meanings = json.loads(word.meanings_json)
                    display_meaning = meanings[0].get("meaning") if meanings else None
                except (json.JSONDecodeError, AttributeError):
                    display_meaning = None
            result.append({
                "id": card.id,
                "type": "word",
                "word": {
                    "id": word.id, "word": word.word, "phonetic": word.phonetic,
                    "meaning": display_meaning, "context_segment_id": word.context_segment_id,
                },
                "error_type": card.error_type,
                "last_score": None,  # 单词卡自评没有百分制分数
                "context": _segment_context(db, word.context_segment_id) or fallback_contexts.get(word.id),
                "repetitions": card.repetitions,
                "interval": card.interval,
                "due_at": card.due_at.isoformat() if card.due_at else None,
            })
    return result
