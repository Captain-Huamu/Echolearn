"""转写编排：ASR 引擎转写 → en_asr 字幕轨 → 无英文原字幕时自动重新对齐。"""

import asyncio
import json
import logging
from pathlib import Path

from sqlalchemy import select

from app.core.paths import VIDEOS_DIR, to_abs, to_rel
from app.models import SubtitleTrack, Video
from app.models.database import SessionLocal
from app.services.asr.base import ASRSegment, BaseASRProvider
from app.services.library_service import extract_audio, register_track
from app.services.settings_service import get_setting
from app.services.subtitle.align_service import run_align
from app.tasks.manager import TaskInfo, task_manager

logger = logging.getLogger(__name__)


def _create_provider(db, provider_name: str) -> BaseASRProvider:
    """按名称创建 provider（每次新建以应用最新设置）。"""
    from app.services.asr import faster_whisper_provider, openai_whisper

    name = provider_name or get_setting(db, "asr.provider")
    if name == "faster-whisper":
        return faster_whisper_provider.create_default_provider()
    if name == "openai-whisper":
        return openai_whisper.create_default_provider()
    raise RuntimeError(f"未知的 ASR 引擎：{name}（可选：faster-whisper / openai-whisper）")


def segments_to_lines(segments: list[ASRSegment]) -> list[dict]:
    """ASR 结果转换为字幕行结构（含词级时间戳），供保存为行 JSON 文件。"""
    return [seg.to_dict() for seg in segments if seg.text.strip()]


async def run_transcribe(
    video_id: int,
    task: TaskInfo,
    provider_name: str = "",
    model: str = "",
    language: str = "en",
) -> None:
    """转写流水线（后台任务）：

    1. 确保音频存在（没有则先提取）；
    2. 调用 ASR 引擎转写（进度桥接：子线程 → 事件循环）；
    3. 结果保存为 en_asr 轨（行 JSON 含词级时间戳）；
    4. 若视频没有 en_original 轨，自动重新对齐（ASR 作为基准时间轴）。
    """
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            raise RuntimeError(f"视频不存在：{video_id}")

        # 1. 音频
        audio_path = to_abs(video.audio_path)
        if not audio_path or not Path(audio_path).exists():
            if not video.file_path:
                raise RuntimeError("视频文件缺失，无法提取音频")
            await task_manager.update_progress(task, 2.0, "提取音频中")
            out = VIDEOS_DIR / str(video_id) / "audio.wav"
            await asyncio.to_thread(extract_audio, to_abs(video.file_path), out)
            video.audio_path = to_rel(out)
            db.commit()
            audio_path = str(out)
            await task_manager.append_log(task, "音频已提取")

        # 2. 转写
        provider = _create_provider(db, provider_name)
        await task_manager.update_progress(task, 5.0, f"ASR 引擎：{provider.label}")
        await task_manager.append_log(task, f"开始转写（language={language}，model={model or '默认'}）")

        loop = asyncio.get_running_loop()

        def progress_cb(percent: float, stage: str, log: str | None) -> None:
            asyncio.run_coroutine_threadsafe(task_manager.update_progress(task, percent, stage), loop)
            if log:
                asyncio.run_coroutine_threadsafe(task_manager.append_log(task, log), loop)

        segments = await asyncio.to_thread(
            provider.transcribe, audio_path, language, model, progress_cb,
            lambda: task.cancel_requested,  # 取消检查（线程内安全读取）
        )
        lines = segments_to_lines(segments)
        if not lines:
            raise RuntimeError("转写结果为空（音频可能无有效语音）")

        # 3. 保存 en_asr 轨
        subs_dir = VIDEOS_DIR / str(video_id) / "subs"
        subs_dir.mkdir(parents=True, exist_ok=True)
        asr_file = subs_dir / "asr_en.json"
        asr_file.write_text(json.dumps(lines, ensure_ascii=False, indent=1), encoding="utf-8")
        register_track(db, video_id, kind="en_asr", language="en", source=provider.name,
                       file_path=str(asr_file))
        await task_manager.append_log(task, f"转写完成：{len(lines)} 句，已登记 en_asr 轨")

        # 4. 没有英文原字幕时，用 ASR 结果作为基准重新对齐（断句方式保持视频 align_mode）
        from app.services.subtitle.align_service import (
            trailing_correction_mode,
            trailing_sentence_mode,
        )

        has_en_original = db.scalar(
            select(SubtitleTrack.id).where(
                SubtitleTrack.video_id == video_id, SubtitleTrack.kind == "en_original"
            )
        )
        if not has_en_original:
            await task_manager.append_log(task, "无英文原字幕，以 ASR 结果为基准重新对齐…")
            await run_align(
                video_id, task, sentence_mode=trailing_sentence_mode(video),
                correction_mode=trailing_correction_mode(video),
            )
        else:
            # 有基准轨也要把新 en_asr 轨对齐进既有 Segment
            await task_manager.append_log(task, "将 en_asr 轨对齐到现有片段…")
            await run_align(
                video_id, task, sentence_mode=trailing_sentence_mode(video),
                correction_mode=trailing_correction_mode(video),
            )

        await task_manager.update_progress(task, 100.0, "转写完成")
    finally:
        db.close()
