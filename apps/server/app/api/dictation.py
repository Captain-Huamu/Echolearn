"""听写练习 API：提交比对、错题查询、参考轨查询、本轮错词聚合。"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.models.database import get_db
from app.services.dictation import service

router = APIRouter(prefix="/dictation", tags=["dictation"])


class SubmitRequest(BaseModel):
    segment_id: int
    user_input: str
    reference_track: str = "en_original"
    replay_count: int = 0
    hint_count: int = 0
    duration_ms: int = 0
    uk_us: bool = True  # 英美拼写统一开关


@router.post("/submit")
async def submit(req: SubmitRequest, db: Session = Depends(get_db)) -> dict:
    """提交听写：比对、评分、入库，返回得分与词级 diff。"""
    try:
        return service.submit_attempt(
            db,
            segment_id=req.segment_id,
            user_input=req.user_input,
            reference_track=req.reference_track,
            replay_count=req.replay_count,
            hint_count=req.hint_count,
            duration_ms=req.duration_ms,
            uk_us=req.uk_us,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/wrong-segments")
async def wrong_segments(
    video_id: int, threshold: float = 80.0, db: Session = Depends(get_db)
) -> dict:
    """只练错题：最近一次得分低于阈值的片段 id 列表（按句子顺序）。"""
    ids = service.get_wrong_segments(db, video_id, threshold)
    return {"segment_ids": ids, "threshold": threshold}


@router.get("/reference-kinds")
async def reference_kinds(video_id: int, db: Session = Depends(get_db)) -> dict:
    """查询视频可用的参考答案轨道（按优先级排序，第一个即推荐默认）。"""
    kinds = service.available_reference_kinds(db, video_id)
    return {"kinds": kinds, "default": kinds[0] if kinds else None}


class SummaryErrorsRequest(BaseModel):
    diffs: list[list[dict[str, Any]]] = Field(default_factory=list)


@router.post("/summary/errors")
async def summary_errors(req: SummaryErrorsRequest) -> dict:
    """聚合本轮错词（纯本地计算）：过滤功能词，返回漏听/听错与时态标签。"""
    return {"errors": service.summarize_error_words(req.diffs)}


class SegmentLLMRequest(BaseModel):
    reference_track: str = "en_original"


@router.post("/segments/{segment_id}/analysis")
async def segment_analysis(segment_id: int, req: SegmentLLMRequest, db: Session = Depends(get_db)) -> dict:
    """整句英语指导（句型/结构/听力难点/亮点），结果按参考文本缓存。"""
    import asyncio

    from app.services.sentence_analysis import analyze_sentence

    try:
        analysis = await asyncio.to_thread(
            analyze_sentence, db, segment_id, req.reference_track
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"segment_id": segment_id, "analysis": analysis}


@router.post("/segments/{segment_id}/chunks")
async def segment_chunks(segment_id: int, req: SegmentLLMRequest, db: Session = Depends(get_db)) -> dict:
    """长句意群视觉分行数据：文本与词级/插值时间轴，不重建 Segment。"""
    import asyncio

    from app.services.sentence_analysis import get_sentence_chunks

    try:
        chunks = await asyncio.to_thread(
            get_sentence_chunks, db, segment_id, req.reference_track
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"segment_id": segment_id, "chunks": chunks}


@router.post("/segments/{segment_id}/translate")
async def segment_translate(segment_id: int, db: Session = Depends(get_db)) -> dict:
    """听写提交后的逐句翻译，与复习共用 segment+文本 hash 缓存。"""
    import asyncio

    from app.services.sentence_analysis import translate_review_sentence

    try:
        translated = await asyncio.to_thread(translate_review_sentence, db, segment_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"segment_id": segment_id, "translation": translated}
