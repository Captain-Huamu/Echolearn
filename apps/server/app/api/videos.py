"""素材库 API：视频列表/详情/本地导入/B站下载/删除/重新 OCR。"""

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.paths import to_abs
from app.models import SubtitleTrack, Video
from app.models.database import get_db, SessionLocal
from app.services import library_service
from app.services.downloader.base import find_downloader
from app.tasks.manager import task_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/videos", tags=["videos"])


# ---------- Pydantic 模型 ----------

class FetchInfoRequest(BaseModel):
    url: str = Field(min_length=1)
    cookies_path: str | None = None


class DownloadRequest(BaseModel):
    url: str = Field(min_length=1)
    part_index: int = 1
    quality: str = ""
    cookies_path: str | None = None
    # 前端解析时已拿到的标题/封面，立即入库展示（避免等下载任务预取）
    title: str | None = None
    cover_url: str | None = None
    # 下载前置选择的专辑（None=按 UP 主自动归类）
    album_id: int | None = None


class ImportLocalRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    file_path: str = Field(min_length=1)
    # copy_file=True 复制到 data/videos/，False 引用原路径；JSON 字段名为 copy
    copy_file: bool = Field(default=True, alias="copy")


# ---------- 序列化 ----------

def _track_to_dict(track: SubtitleTrack) -> dict:
    return {
        "id": track.id,
        "kind": track.kind,
        "language": track.language,
        "source": track.source,
        "file_path": track.file_path,
        "created_at": track.created_at.isoformat() if track.created_at else None,
    }


def _video_to_dict(video: Video, tracks: list[SubtitleTrack]) -> dict:
    kinds = {t.kind for t in tracks}
    return {
        "id": video.id,
        "title": video.title,
        "source_type": video.source_type,
        "source_url": video.source_url,
        # 分 P 序号（B 站多 P；本地导入/旧数据为 null）
        "part_index": video.part_index,
        "duration": video.duration,
        "uploader_name": video.uploader_name,
        # UP 主 mid（批量下载「反推 UP 主」用）
        "uploader_mid": video.uploader_mid,
        "album_id": video.album_id,
        "cover_url": f"/media/videos/{video.id}/cover.jpg" if video.cover else None,
        # 是否有视频文件（下载失败时 file_path 为空，前端据此展示「重新下载」）
        "has_file": bool(video.file_path),
        "created_at": video.created_at.isoformat() if video.created_at else None,
        # 字幕轨状态标签：原始 / CC / OCR / AI听写 / AI翻译
        "track_flags": {
            "original": any(k in ("zh_original", "en_original") for k in kinds),
            "cc": any(t.source == "cc" for t in tracks),
            "ocr": any(k in ("zh_ocr", "en_ocr") for k in kinds),
            "asr": "en_asr" in kinds,            # 阶段 4 实现
            "ai_translate": any(k in ("en_ai_translate", "zh_ai_translate") for k in kinds),  # 双向翻译都算
        },
        # 断句方式/来源/校准模式（素材库卡片标签；启发式或降级时来源与校准置空）
        "align_mode": video.align_mode,
        "align_provider": video.align_provider,
        "align_correction": video.align_correction,
    }


# ---------- 路由 ----------

@router.post("/fetch-info")
async def fetch_info(req: FetchInfoRequest) -> dict:
    """获取 B 站视频元信息预览（标题/分P/清晰度/字幕），不下载。"""
    downloader = find_downloader(req.url)
    if downloader is None:
        raise HTTPException(status_code=400, detail=f"暂不支持该链接：{req.url}")
    try:
        info = await asyncio.to_thread(downloader.fetch_info, req.url, req.cookies_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"获取视频信息失败：{exc}") from exc
    return {
        "url": info.url,
        "title": info.title,
        "duration": info.duration,
        "cover": info.cover,
        "parts": info.parts,
        "formats": info.formats,
        "subtitles": info.subtitles,
        "notice": info.notice,
        "uploader_mid": info.uploader_mid,
        "uploader_name": info.uploader_name,
    }


@router.post("/download")
async def download(req: DownloadRequest) -> dict:
    """创建 B 站下载任务（含后处理流水线），返回 task_id 与 video_id。

    同 BV 号已入库时不重复下载：返回 existed=True 与已有 video_id（无 task_id）。
    """
    try:
        video, task = await library_service.create_download_task(
            req.url, req.part_index, req.quality, title=req.title, cover_url=req.cover_url,
            album_id=req.album_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if task is None:
        return {"existed": True, "video_id": video.id, "title": video.title}
    return {"existed": False, "task_id": task.id, "video_id": video.id}


class DownloadPartsRequest(BaseModel):
    url: str = Field(min_length=1)
    part_indexes: list[int] = Field(min_length=1, max_length=60)
    quality: str = ""
    title: str | None = None
    cover_url: str | None = None
    # 下载前置选择的专辑（None=按 UP 主自动归类）
    album_id: int | None = None


@router.post("/download-parts")
async def download_parts(req: DownloadPartsRequest) -> dict:
    """一键下载同一视频的多个分 P（串行，一个父任务逐个下）。"""
    from app.services.batch_service import run_download_parts

    async def job(task):
        await run_download_parts(
            req.url, req.part_indexes, task,
            quality=req.quality, title=req.title, cover_url=req.cover_url,
            album_id=req.album_id,
        )

    task = await task_manager.create_task(
        f"下载 {len(req.part_indexes)} 个分 P", job,
        metadata={"batch": True, "action": "download_parts", "url": req.url},
    )
    return {"task_id": task.id}


@router.post("/redownload-failed")
async def redownload_failed() -> dict:
    """串行重新下载所有「下载失败」（无视频文件）的 B 站记录（一个父任务）。"""
    from app.services.batch_service import run_redownload_failed

    async def job(task):
        await run_redownload_failed(task)

    task = await task_manager.create_task(
        "重新下载失败项", job,
        metadata={"batch": True, "action": "redownload_failed"},
    )
    return {"task_id": task.id}


@router.post("/resegment-degraded")
async def resegment_degraded() -> dict:
    """串行重跑所有「AI 断句失败/未对齐」的视频（断点继续：LLM 欠费恢复后重试）。"""
    from app.services.batch_service import run_resegment_degraded

    async def job(task):
        await run_resegment_degraded(task)

    task = await task_manager.create_task(
        "重新 AI 断句失败项", job,
        metadata={"batch": True, "action": "resegment_degraded"},
    )
    return {"task_id": task.id}


@router.post("/import-local")
async def import_local(req: ImportLocalRequest) -> dict:
    """本地导入视频，随后自动启动后处理流水线任务。"""
    try:
        video = await asyncio.to_thread(library_service.import_local_video, req.file_path, req.copy_file)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def job(task):
        await library_service.run_postprocess_pipeline(video.id, task)

    task = await task_manager.create_task(f"本地导入后处理：{video.title}", job, metadata={"video_id": video.id})
    return {"video_id": video.id, "task_id": task.id}


@router.get("")
async def list_videos(album_ids: str | None = None, db: Session = Depends(get_db)) -> list[dict]:
    """视频列表（含字幕轨状态标签、封面 URL 与听写进度）。

    album_ids：逗号分隔的专辑 id（背景播放按专辑筛选用）；None/空 = 全部视频。
    """
    from app.services.dictation.service import dictation_progress_map

    videos = db.scalars(select(Video).order_by(Video.created_at.desc())).all()
    if album_ids is not None and album_ids.strip():
        wanted = {int(x) for x in album_ids.split(",") if x.strip().isdigit()}
        if wanted:
            videos = [v for v in videos if v.album_id in wanted]
    progress = dictation_progress_map(db, [v.id for v in videos])
    result = []
    for v in videos:
        tracks = db.scalars(
            select(SubtitleTrack).where(SubtitleTrack.video_id == v.id)
        ).all()
        item = _video_to_dict(v, list(tracks))
        item["dictation"] = progress[v.id]
        result.append(item)
    return result


@router.get("/uploaders")
async def list_uploaders(db: Session = Depends(get_db)) -> list[dict]:
    """下载过的视频中的去重 UP 主列表（批量下载「选 UP 主」用；按 UP 主，非专辑名）。"""
    rows = db.execute(
        select(Video.uploader_mid, Video.uploader_name)
        .where(Video.source_type == "bilibili", Video.uploader_mid.isnot(None))
        .order_by(Video.id.desc())
    ).all()
    seen: dict[str, str] = {}
    for mid, name in rows:
        if mid not in seen:
            seen[mid] = name or f"UP主 {mid}"
    return [
        {"uploader_mid": mid, "uploader_name": name}
        for mid, name in seen.items()
    ]


@router.get("/{video_id}")
async def get_video(video_id: int, db: Session = Depends(get_db)) -> dict:
    """视频详情：信息 + 字幕轨列表 + 对齐状态（Segment 数与基准轨来源）。"""
    from app.models import Segment, SegmentText

    video = db.get(Video, video_id)
    if video is None:
        raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    tracks = db.scalars(
        select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)
    ).all()
    data = _video_to_dict(video, list(tracks))
    data["file_path"] = video.file_path
    data["audio_path"] = video.audio_path
    data["tracks"] = [_track_to_dict(t) for t in tracks]

    # 对齐状态：Segment 数与基准轨来源（有对齐文本的轨按优先级取最高者）
    from sqlalchemy import func

    count = db.scalar(
        select(func.count(Segment.id)).where(Segment.video_id == video_id)
    ) or 0
    base_kind = None
    if count > 0:
        kinds_with_text = {
            row[0]
            for row in db.execute(
                select(SubtitleTrack.kind)
                .join(SegmentText, SegmentText.track_id == SubtitleTrack.id)
                .where(SubtitleTrack.video_id == video_id)
                .distinct()
            )
        }
        from app.services.subtitle.align import BASE_TRACK_PRIORITY

        base_kind = next((k for k in BASE_TRACK_PRIORITY if k in kinds_with_text), None)
    data["segment_count"] = count
    data["base_track_kind"] = base_kind
    # 断句方式/来源/校准已在 _video_to_dict 提供（列表与详情同口径）
    return data


@router.get("/{video_id}/file")
async def get_video_file(video_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """提供视频文件（引用模式下载体在 data/ 之外，故走接口而非静态路由）。"""
    video = db.get(Video, video_id)
    abs_path = to_abs(video.file_path) if video else None
    if video is None or not abs_path or not Path(abs_path).exists():
        raise HTTPException(status_code=404, detail="视频文件不存在")
    return FileResponse(abs_path)


@router.delete("/{video_id}")
async def delete_video(video_id: int, db: Session = Depends(get_db)) -> dict:
    """删除视频记录、关联数据（片段/听写/复习卡）与 data/videos/{id}/ 目录
    （引用模式的原文件不删除）。"""
    if not library_service.delete_video_fully(db, video_id):
        raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    return {"deleted": video_id}


class SetAlbumRequest(BaseModel):
    album_id: int | None = None  # None = 移回未归类


@router.put("/{video_id}/album")
async def set_video_album(video_id: int, req: SetAlbumRequest, db: Session = Depends(get_db)) -> dict:
    """把单个视频移入专辑（album_id=None 表示移回未归类）。同步返回。"""
    from app.services.album_service import assign_videos_to_album

    if db.get(Video, video_id) is None:
        raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    try:
        assign_videos_to_album(db, [video_id], req.album_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"video_id": video_id, "album_id": req.album_id}


@router.post("/{video_id}/reocr")
async def reocr(video_id: int, resume: bool = False) -> dict:
    """重新执行 OCR 烧录字幕提取（后台任务）。

    resume=False：清除旧断点从头提取；resume=True：保留断点续跑（任务被取消后的「继续」）。
    """
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    finally:
        db.close()

    if not resume:
        # 全新提取：清除断点工作目录
        import shutil

        from app.services.library_service import video_dir

        shutil.rmtree(video_dir(video_id) / "ocr_work", ignore_errors=True)

    async def job(task):
        await library_service.run_postprocess_pipeline(video_id, task, run_ocr=True)

    task = await task_manager.create_task(
        f"{'继续 ' if resume else '重新执行 '}OCR：video_id={video_id}",
        job, metadata={"video_id": video_id},
    )
    return {"task_id": task.id}


# ---------- 阶段 4：AI 听写（ASR） ----------

class TranscribeRequest(BaseModel):
    provider: str = ""       # 空为设置中的默认引擎
    model: str = ""          # 空为设置中的默认模型
    language: str = "en"


@router.post("/{video_id}/transcribe")
async def transcribe_video(video_id: int, req: TranscribeRequest) -> dict:
    """AI 听写转写（后台任务）：生成 en_asr 字幕轨并按需自动重对齐。"""
    from app.services.asr.transcribe_service import run_transcribe

    db = SessionLocal()
    try:
        if db.get(Video, video_id) is None:
            raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    finally:
        db.close()

    async def job(task):
        await run_transcribe(video_id, task, req.provider, req.model, req.language)

    task = await task_manager.create_task(f"AI 听写转写：video_id={video_id}", job, metadata={"video_id": video_id})
    return {"task_id": task.id}


# ---------- 阶段 5：AI 翻译 ----------

class TranslateRequest(BaseModel):
    # auto（自动判断）/ zh2en（中文参考校对英文）/ en2zh（英译中）
    direction: str = "auto"


@router.post("/{video_id}/translate")
async def translate_video(video_id: int, req: TranslateRequest) -> dict:
    """AI 翻译字幕（后台任务）：生成 en_ai_translate 或 zh_ai_translate 轨。"""
    from app.services.llm.translate_service import run_translate

    db = SessionLocal()
    try:
        if db.get(Video, video_id) is None:
            raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    finally:
        db.close()

    async def job(task):
        await run_translate(video_id, task, req.direction)

    task = await task_manager.create_task(
        f"AI 翻译字幕：video_id={video_id}",
        job,
        metadata={"video_id": video_id,
                  "resume": {"kind": "translate", "video_id": video_id, "direction": req.direction}},
    )
    return {"task_id": task.id}


# ---------- 阶段 3：对齐 / 片段查询 / 导出 ----------

class ExportRequest(BaseModel):
    # 要导出的字幕轨 kind 列表（顺序即 merged 模式下行顺序）
    kinds: list[str] = Field(min_length=1)
    format: str = "srt"          # srt / vtt / ass
    mode: str = "merged"         # merged（双语合并）/ separate（每轨一文件）


class AlignRequest(BaseModel):
    # 断句方式：heuristic（启发式，默认）/ llm（AI 语义，LLM 不可用自动降级启发式）/ none（不拼句）
    sentence_mode: str = "heuristic"
    # AI 语义断句前的 ASR 校对分支：llm（微校准，默认）/ ocr（精校准）/ none（跳过校对）
    correction_mode: str = "llm"


@router.post("/{video_id}/align")
async def align_video(video_id: int, req: AlignRequest | None = None) -> dict:
    """执行字幕对齐（后台任务）：断句 → 生成 Segment 基准轴 → 对齐全部字幕轨。

    重复调用即重新分段（resegment）；历史听写记录保留但关联可能悬空。
    """
    from app.services.subtitle.align_service import run_align

    db = SessionLocal()
    try:
        if db.get(Video, video_id) is None:
            raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    finally:
        db.close()

    mode = req.sentence_mode if req else "heuristic"
    if mode not in ("heuristic", "llm", "none"):
        raise HTTPException(status_code=400, detail=f"未知断句方式：{mode}")
    correction_mode = req.correction_mode if req else "llm"
    if correction_mode not in ("llm", "ocr", "none"):
        raise HTTPException(status_code=400, detail=f"未知校对方式：{correction_mode}")

    async def job(task):
        await run_align(video_id, task, sentence_mode=mode, correction_mode=correction_mode,
                        rechain_translate=True)

    mode_label = "AI 语义断句" if mode == "llm" else "启发式断句"
    if mode == "llm" and correction_mode != "none":
        correction_label = "微校准" if correction_mode == "llm" else "精校准"
        title = f"字幕对齐（{mode_label} · {correction_label}）：video_id={video_id}"
    else:
        title = f"字幕对齐（{mode_label}）：video_id={video_id}"
    task = await task_manager.create_task(
        title,
        job,
        metadata={"video_id": video_id,
                  "resume": {"kind": "align", "video_id": video_id,
                             "sentence_mode": mode, "correction_mode": correction_mode}},
    )
    return {"task_id": task.id}


@router.get("/{video_id}/segments")
async def get_segments(video_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """返回对齐后的句子片段：index/start/end + 各轨文本（按 kind 分键）。"""
    from app.models import Segment, SegmentText

    if db.get(Video, video_id) is None:
        raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    segments = db.scalars(
        select(Segment).where(Segment.video_id == video_id).order_by(Segment.index)
    ).all()
    if not segments:
        return []
    seg_ids = [s.id for s in segments]
    texts = db.scalars(select(SegmentText).where(SegmentText.segment_id.in_(seg_ids))).all()
    tracks = {
        t.id: t
        for t in db.scalars(
            select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)
        ).all()
    }
    # segment_id → {kind: text} / {kind: notes}
    text_map: dict[int, dict[str, str]] = {}
    notes_map: dict[int, dict[str, str]] = {}
    for t in texts:
        track = tracks.get(t.track_id)
        if track:
            text_map.setdefault(t.segment_id, {})[track.kind] = t.text
            if t.notes:
                notes_map.setdefault(t.segment_id, {})[track.kind] = t.notes
    return [
        {
            "id": s.id,
            "index": s.index,
            "start": s.start,
            "end": s.end,
            "texts": text_map.get(s.id, {}),
            "notes": notes_map.get(s.id, {}),
        }
        for s in segments
    ]


@router.post("/{video_id}/export")
async def export_video_subtitles(
    video_id: int, req: ExportRequest, db: Session = Depends(get_db)
) -> dict:
    """导出字幕为 SRT/VTT（双语合并或分开），输出到 data/exports/。"""
    from app.services.subtitle.exporter import export_subtitles

    if db.get(Video, video_id) is None:
        raise HTTPException(status_code=404, detail=f"视频不存在：{video_id}")
    try:
        files = export_subtitles(db, video_id, req.kinds, req.format, req.mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 返回 /media 下载路径（data/ 已挂载为 /media）
    from pathlib import Path as _P

    downloads = [f"/media/exports/{_P(f).name}" for f in files]
    return {"files": files, "downloads": downloads}


# ---------- 批量下载 / 批量操作（批次 B） ----------

class SpaceVideosRequest(BaseModel):
    url: str = Field(min_length=1)
    limit: int = 50
    cookies_path: str | None = None


@router.post("/batch/space-videos")
async def space_videos(req: SpaceVideosRequest) -> dict:
    """拉取 UP 主投稿列表（只拉元数据不下载；标注已入库/已有专辑）。合规：单次最多 100 个。"""
    from app.services.batch_service import (
        BATCH_LIMIT,
        annotate_library_status,
        fetch_space_videos,
        parse_space_uid,
    )

    uid = parse_space_uid(req.url)
    if uid is None:
        raise HTTPException(status_code=400, detail=f"无法从链接解析 UP 主 uid：{req.url}")
    try:
        videos = await asyncio.to_thread(
            fetch_space_videos, uid, min(req.limit, BATCH_LIMIT), req.cookies_path
        )
        # 标注已入库/已有专辑（读库，很快）
        await asyncio.to_thread(annotate_library_status, videos, uid)
    except Exception as exc:
        msg = str(exc)
        if "412" in msg:
            msg = "B 站风控限流（412），请稍后再试或在设置中配置 cookies.txt"
        raise HTTPException(status_code=400, detail=f"拉取 UP 主列表失败：{msg}") from exc
    album_name = videos[0].get("album_name") if videos else None
    return {"uid": uid, "count": len(videos), "videos": videos, "album_name": album_name}


class BatchDownloadRequest(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=100)  # 合规：单次最多 100 个
    quality: str = ""
    # 本批「自动 Whisper」覆盖：None=跟设置页「下载后自动执行」，False=本批不听写
    auto_asr: bool | None = None
    cookies_path: str | None = None


@router.post("/batch-download")
async def batch_download(req: BatchDownloadRequest) -> dict:
    """批量下载父任务（串行，失败不中断，视频边界可停止）。"""
    from app.services.batch_service import run_batch_download

    async def job(task):
        await run_batch_download(req.urls, task, req.quality, req.auto_asr, req.cookies_path)

    task = await task_manager.create_task(
        f"批量下载：{len(req.urls)} 个视频", job,
        metadata={"batch": True,
                  "resume": {"kind": "batch_download"},
                  "urls": req.urls, "quality": req.quality, "auto_asr": req.auto_asr,
                  "done_count": 0},
    )
    return {"task_id": task.id}


class BatchActionRequest(BaseModel):
    video_ids: list[int] = Field(min_length=1, max_length=100)
    action: str  # ocr / transcribe / translate / delete / album / resegment（AI 语义断句）
    album_id: int | None = None  # action=album 时目标专辑（None=未归类）


@router.post("/batch-action")
async def batch_action(req: BatchActionRequest) -> dict:
    """批量操作父任务（OCR/转写/翻译/删除，串行队列）。"""
    from app.services.batch_service import run_batch_action

    async def job(task):
        await run_batch_action(req.video_ids, req.action, task, req.album_id)

    task = await task_manager.create_task(
        f"批量操作（{req.action}）：{len(req.video_ids)} 个视频",
        job, metadata={"batch": True, "action": req.action},
    )
    return {"task_id": task.id}
