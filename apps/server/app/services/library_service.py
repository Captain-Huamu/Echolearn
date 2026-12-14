"""视频素材业务逻辑层：本地导入、下载编排、查询、删除。

API 层只做参数校验，实际工作在这里完成；耗时操作统一封装为后台任务。
"""

import asyncio
import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.ffmpeg import get_ffmpeg, get_ffprobe
from app.core.paths import VIDEOS_DIR, ensure_data_dirs, to_abs, to_rel
from app.models import SubtitleTrack, Video
from app.models.database import SessionLocal
from app.services.downloader.base import DownloadOptions, find_downloader
from app.services.subtitle import extract as sub_extract
from app.services.subtitle.merge import merge_ocr_with_embedded, split_by_language
from app.services.subtitle.ocr import SubtitleOCRExtractor, detect_language
from app.tasks.manager import TaskCancelledError, TaskInfo, task_manager

logger = logging.getLogger(__name__)

# 支持的视频扩展名
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".flv", ".avi", ".mov")

# ISO 639-2（ffmpeg 三字码）→ 本项目语言码
_LANG_MAP = {"eng": "en", "chi": "zh", "zho": "zh", "chs": "zh", "cht": "zh", "und": ""}


def normalize_language(code: str) -> str:
    """把 ffprobe 的语言标签规范化为 zh/en；无法识别返回空串（交给内容检测）。"""
    code = (code or "").lower()
    if code in ("zh", "en"):
        return code
    return _LANG_MAP.get(code, "")


def video_dir(video_id: int) -> Path:
    """视频的专属数据目录：data/videos/{video_id}/。"""
    path = VIDEOS_DIR / str(video_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup_partial_files(video_dir_path) -> None:
    """删除下载的半截文件（.part / .ytdl）。"""
    d = Path(video_dir_path)
    if not d.is_dir():
        return
    for f in d.iterdir():
        if f.is_file() and (".part" in f.name or f.name.endswith(".ytdl")):
            try:
                f.unlink()
            except OSError:
                pass


def _snapshot_video_state(video_id: int) -> tuple[str | None, str | None, set[int], set[int]]:
    """记录下载前的标题/封面/字幕轨/片段 id（取消时回滚用）。"""
    from app.models import Segment

    db = SessionLocal()
    try:
        v = db.get(Video, video_id)
        if v is None:
            return (None, None, set(), set())
        track_ids = {t.id for t in db.scalars(
            select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)
        ).all()}
        seg_ids = {s.id for s in db.scalars(
            select(Segment).where(Segment.video_id == video_id)
        ).all()}
        return (v.title, v.cover, track_ids, seg_ids)
    finally:
        db.close()


def _rollback_video_state(
    video_id: int,
    pre_title: str | None,
    pre_cover: str | None,
    pre_track_ids: set[int],
    pre_seg_ids: set[int],
) -> None:
    """回滚下载任务的部分改动：恢复标题/封面，删除处理阶段新增的字幕轨/片段，清理半截文件。"""
    from app.models import Segment

    db = SessionLocal()
    try:
        v = db.get(Video, video_id)
        if v is not None:
            if pre_title is not None:
                v.title = pre_title
            v.cover = pre_cover  # 恢复到下载前（可能为 None）
        # 删除本次处理新增的字幕轨（cascade 连带其 SegmentText）
        for t in db.scalars(select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)).all():
            if t.id not in pre_track_ids:
                db.delete(t)
        # 删除本次处理新增的片段（cascade 连带其 SegmentText）
        for s in db.scalars(select(Segment).where(Segment.video_id == video_id)).all():
            if s.id not in pre_seg_ids:
                db.delete(s)
        db.commit()
    finally:
        db.close()
    _cleanup_partial_files(video_dir(video_id))


# ---------- ffprobe / ffmpeg 工具 ----------

def probe_video(video_path: str) -> dict[str, Any]:
    """ffprobe 读取视频时长、分辨率。"""
    cmd = [
        get_ffprobe(),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration",
        "-of", "json",
        video_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 读取视频信息失败：{proc.stderr[-500:]}")
    import json

    data = json.loads(proc.stdout or "{}")
    duration = float((data.get("format") or {}).get("duration", 0) or 0)
    streams = data.get("streams") or [{}]
    return {
        "duration": duration,
        "width": streams[0].get("width"),
        "height": streams[0].get("height"),
    }


def generate_cover(video_path: str, out_path: Path) -> Path:
    """ffmpeg 抽取第 1 秒画面生成封面 jpg。"""
    cmd = [
        get_ffmpeg(), "-y",
        "-ss", "1",
        "-i", video_path,
        "-frames:v", "1",
        "-q:v", "3",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"封面生成失败：{proc.stderr[-500:]}")
    return out_path


def download_cover(cover_url: str, out_path: Path) -> None:
    """下载网络封面图到本地。"""
    import urllib.request

    try:
        req = urllib.request.Request(cover_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp, out_path.open("wb") as f:
            shutil.copyfileobj(resp, f)
    except Exception as exc:
        logger.warning("封面下载失败（不影响主流程）：%s", exc)


def extract_audio(video_path: str, out_path: Path) -> Path:
    """ffmpeg 提取 16kHz 单声道 wav 音频。"""
    cmd = [
        get_ffmpeg(), "-y",
        "-i", video_path,
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-acodec", "pcm_s16le",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"音频提取失败：{proc.stderr[-500:]}")
    return out_path


# ---------- 字幕轨登记 ----------

# LLM/ASR 生成类轨：同 video+kind 唯一（重跑即更新原轨，source 标签更新为新模型）；
# CC/内嵌/OCR 等原始素材轨保持 kind+source 去重（不同来源确实是不同轨）
GENERATED_KINDS = ("en_ai_translate", "zh_ai_translate", "en_asr")


def register_track(
    db: Session,
    video_id: int,
    kind: str,
    language: str,
    source: str,
    file_path: str | None = None,
) -> SubtitleTrack:
    """登记一条字幕轨。

    生成类轨（GENERATED_KINDS）：按 video_id+kind 去重——重跑更新原轨
    （source 标签更新、file_path 覆盖），并清掉该轨旧的 segment_texts
    （重跑后会重新对齐生成，不留孤儿）。
    原始素材轨：同 kind+source 已存在则更新文件路径并复用。

    file_path 统一存相对 data 目录的路径（to_rel 归一，免疫迁移）。
    """
    file_path = to_rel(file_path)
    if kind in GENERATED_KINDS:
        from sqlalchemy import delete as _delete

        from app.models import SegmentText

        existing = db.scalar(
            select(SubtitleTrack).where(
                SubtitleTrack.video_id == video_id,
                SubtitleTrack.kind == kind,
            )
        )
        if existing:
            db.execute(_delete(SegmentText).where(SegmentText.track_id == existing.id))
            existing.source = source
            if file_path:
                existing.file_path = file_path
            db.commit()
            logger.info("更新生成类字幕轨：video=%d kind=%s source=%s（旧对齐文本已清）",
                        video_id, kind, source)
            return existing
    else:
        existing = db.scalar(
            select(SubtitleTrack).where(
                SubtitleTrack.video_id == video_id,
                SubtitleTrack.kind == kind,
                SubtitleTrack.source == source,
            )
        )
        if existing:
            if file_path:
                existing.file_path = file_path
                db.commit()
            return existing
    track = SubtitleTrack(
        video_id=video_id, kind=kind, language=language, source=source, file_path=file_path
    )
    db.add(track)
    db.commit()
    db.refresh(track)
    logger.info("登记字幕轨：video=%d kind=%s lang=%s source=%s", video_id, kind, language, source)
    return track


def register_cc_subtitles(db: Session, video_id: int, subtitle_files: list[str]) -> int:
    """把下载得到的 CC 字幕文件登记为字幕轨（zh_original / en_original，source=cc）。"""
    count = 0
    for f in subtitle_files:
        lines = sub_extract.parse_subtitle_file(f)
        if not lines:
            logger.info("字幕文件无法解析或为空，跳过：%s", f)
            continue
        language = detect_language(" ".join(line["text"] for line in lines[:5]))
        kind = "zh_original" if language == "zh" else "en_original"
        register_track(db, video_id, kind=kind, language=language, source="cc", file_path=f)
        count += 1
    return count


# ---------- 统一后处理流水线 ----------

async def run_postprocess_pipeline(
    video_id: int, task: TaskInfo, run_ocr: bool = False
) -> None:
    """后处理流水线（后台任务）：

    a. 提取 16kHz 单声道 wav（5%→35%）
    b. 探测并提取内嵌字幕轨，登记 SubtitleTrack（35%→60%）
    c. 【可选】OCR 烧录字幕（60%→95%）——下载/导入默认不跑，
       由用户在详情页「字幕摘取」面板手动触发（reocr 传 run_ocr=True）
    d. 收尾自动对齐字幕（有可用轨道时；失败仅记警告不阻塞）

    每一步失败只记录日志并跳过，不影响后续步骤（字幕缺失不阻塞学习流程）。
    """
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None or not video.file_path:
            raise RuntimeError(f"视频不存在或缺少文件：id={video_id}")
        vdir = video_dir(video_id)

        # a. 提取音频
        task_manager.check_cancelled(task)
        await task_manager.update_progress(task, 5.0, "提取音频中")
        try:
            audio_path = vdir / "audio.wav"
            await asyncio.to_thread(extract_audio, to_abs(video.file_path), audio_path)
            video.audio_path = to_rel(audio_path)
            db.commit()
            await task_manager.append_log(task, f"音频已提取：{audio_path.name}（16kHz 单声道 wav）")
        except Exception as exc:
            await task_manager.append_log(task, f"音频提取失败（跳过）：{exc}")
        await task_manager.update_progress(task, 35.0, "音频提取完成")

        # b. 内嵌字幕轨
        task_manager.check_cancelled(task)
        await task_manager.update_progress(task, 40.0, "探测内嵌字幕轨")
        embedded_lines: list[dict[str, Any]] = []
        try:
            streams = await asyncio.to_thread(sub_extract.probe_subtitle_streams, to_abs(video.file_path))
            extractable = [s for s in streams if s["extractable"]]
            if not extractable:
                await task_manager.append_log(task, "未发现可提取的内嵌字幕轨")
            for s in extractable:
                sub_file = await asyncio.to_thread(
                    sub_extract.extract_subtitle_stream,
                    to_abs(video.file_path), s["index"], s["codec"], vdir / "subs",
                )
                lines = sub_extract.parse_subtitle_file(str(sub_file))
                if not lines:
                    continue
                embedded_lines.extend(lines)
                language = normalize_language(s["language"]) or detect_language(
                    " ".join(line["text"] for line in lines[:5])
                )
                kind = "zh_original" if language == "zh" else "en_original"
                register_track(db, video_id, kind=kind, language=language, source="embedded",
                               file_path=str(sub_file))
                await task_manager.append_log(
                    task, f"内嵌字幕轨 stream{s['index']}（{s['codec']}/{language}）已提取，{len(lines)} 行"
                )
        except Exception as exc:
            await task_manager.append_log(task, f"内嵌字幕提取失败（跳过）：{exc}")
        await task_manager.update_progress(task, 60.0, "内嵌字幕处理完成")

        # c. OCR 烧录字幕（子进程执行，心跳超时自动跳帧续跑）
        if run_ocr:
            task_manager.check_cancelled(task)
            await task_manager.update_progress(task, 65.0, "OCR 识别烧录字幕中（CPU，较耗时）")
            try:
                extractor = SubtitleOCRExtractor()
                loop = asyncio.get_running_loop()

                # 任务日志节流：阶段文案变化必记，同阶段每 ~8% 记一条
                log_state = {"last_stage": "", "last_bucket": -1}

                def ocr_progress(percent: float, frame: int, total: int, stage: str) -> None:
                    # OCR 阶段映射到任务进度的 65%~97%
                    pct = 65.0 + percent * 0.32
                    asyncio.run_coroutine_threadsafe(
                        task_manager.update_progress(task, pct, stage), loop
                    )
                    bucket = int(percent // 8)
                    if stage != log_state["last_stage"] or bucket != log_state["last_bucket"]:
                        log_state["last_stage"] = stage
                        log_state["last_bucket"] = bucket
                        asyncio.run_coroutine_threadsafe(
                            task_manager.append_log(task, stage), loop
                        )

                # OCR 断点工作目录（持久化，取消后可从此处续跑）
                ocr_work_dir = vdir / "ocr_work"

                ocr_lines = await asyncio.to_thread(
                    extractor.extract,
                    to_abs(video.file_path),
                    ocr_progress,
                    90,
                    ocr_work_dir,
                    lambda: task.cancel_requested,  # 取消检查（线程内安全读取）
                )
                kept = merge_ocr_with_embedded(embedded_lines, ocr_lines)
                zh_lines, en_lines = split_by_language(kept)

                # LLM 清洗（可选增强）：剔除漏网常驻文字、保守修错别字；失败保留原文
                llm_cleaned_with: str | None = None  # 实际跑了清洗才记录（溯源标签用）
                try:
                    from app.services.subtitle.llm_clean import clean_lines_llm, llm_available

                    if llm_available():
                        from app.services.settings_service import get_setting

                        if get_setting(db, "ocr.llm_clean") != "off":
                            from app.services.llm.factory import create_default_provider

                            provider = create_default_provider()
                            await task_manager.append_log(task, "LLM 清洗 OCR 字幕中（保守模式）…")
                            zh_lines, zh_dropped = await asyncio.to_thread(
                                clean_lines_llm, zh_lines, provider, None
                            )
                            en_lines, en_dropped = await asyncio.to_thread(
                                clean_lines_llm, en_lines, provider, None
                            )
                            llm_cleaned_with = provider.name
                            if zh_dropped or en_dropped:
                                await task_manager.append_log(
                                    task, f"LLM 清洗剔除 {zh_dropped + en_dropped} 行（标题/广告/花字）"
                                )
                except Exception as exc:
                    logger.warning("LLM 清洗失败（保留 OCR 原文）：%s", exc)
                    await task_manager.append_log(task, f"LLM 清洗不可用，保留 OCR 原文：{exc}")
                # OCR 结果保存为 JSON 行文件（供阶段 3 对齐/导出读取）
                subs_dir = vdir / "subs"
                subs_dir.mkdir(parents=True, exist_ok=True)
                # 溯源：实际跑了 LLM 清洗的轨标 "ocr+llm:<provider>"，没跑保持 "ocr"
                ocr_source = f"ocr+llm:{llm_cleaned_with}" if llm_cleaned_with else "ocr"
                if zh_lines:
                    zh_file = subs_dir / "ocr_zh.json"
                    zh_file.write_text(
                        json.dumps(zh_lines, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
                    register_track(db, video_id, kind="zh_ocr", language="zh", source=ocr_source,
                                   file_path=str(zh_file))
                    await task_manager.append_log(task, f"OCR 中文字幕 {len(zh_lines)} 行已登记")
                if en_lines:
                    en_file = subs_dir / "ocr_en.json"
                    en_file.write_text(
                        json.dumps(en_lines, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
                    register_track(db, video_id, kind="en_ocr", language="en", source=ocr_source,
                                   file_path=str(en_file))
                    await task_manager.append_log(task, f"OCR 英文字幕 {len(en_lines)} 行已登记")
                if not kept:
                    await task_manager.append_log(task, "OCR 未发现新字幕（或无烧录字幕）")
            except TaskCancelledError:
                raise  # 取消必须向上传播，不能被当作普通失败跳过
            except Exception as exc:
                await task_manager.append_log(task, f"OCR 字幕提取失败（跳过）：{exc}")
        # d. 收尾自动对齐（任何一步完成后立即可播放；对齐失败不阻塞）；
        #    断句方式保持视频当前 align_mode（llm 不被覆盖回启发式，缓存命中零成本）
        try:
            from app.services.subtitle.align_service import run_align, trailing_sentence_mode

            has_tracks = db.scalar(
                select(SubtitleTrack.id).where(SubtitleTrack.video_id == video_id).limit(1)
            )
            if has_tracks:
                await task_manager.update_progress(task, 97.0, "自动对齐字幕中")
                await run_align(video_id, task, sentence_mode=trailing_sentence_mode(video),
                        correction_mode="none", strict_llm=False)  # 下载/导入收尾自动对齐：best-effort
            else:
                await task_manager.append_log(
                    task, "暂无任何字幕轨，跳过自动对齐（可在详情页选择字幕摘取方式）"
                )
        except Exception as exc:
            logger.warning("自动对齐失败（不阻塞主任务）：%s", exc)
            await task_manager.append_log(task, f"自动对齐失败（可在详情页手动重试）：{exc}")

        task_manager.check_cancelled(task)
        await task_manager.update_progress(task, 100.0, "处理完成")
        if run_ocr:
            await task_manager.append_log(task, "OCR 处理完成")
        else:
            await task_manager.append_log(
                task, "基础处理完成，可在详情页选择字幕摘取方式（OCR / Whisper 听写 / AI 翻译）"
            )
    finally:
        db.close()


# ---------- 本地导入 ----------

def import_local_video(file_path: str, copy: bool) -> Video:
    """本地导入（同步函数，由 API 层用 asyncio.to_thread 调用）：

    创建 Video 记录，复制或引用文件，读取时长，生成封面。
    """
    ensure_data_dirs()
    src = Path(file_path)
    if not src.exists():
        raise RuntimeError(f"文件不存在：{file_path}")
    if src.suffix.lower() not in VIDEO_EXTS:
        raise RuntimeError(f"不支持的视频格式：{src.suffix}（支持 {', '.join(VIDEO_EXTS)}）")

    db = SessionLocal()
    try:
        video = Video(title=src.stem, source_type="local", source_url=None)
        db.add(video)
        db.commit()
        db.refresh(video)

        vdir = video_dir(video.id)
        # 复制或引用
        if copy:
            dst = vdir / f"video{src.suffix.lower()}"
            shutil.copy2(src, dst)
            video.file_path = to_rel(dst)
        else:
            # 引用模式：原文件可能在 data 之外，to_rel 会保留绝对路径
            video.file_path = to_rel(src)

        # 读取时长等信息
        info = probe_video(to_abs(video.file_path))
        video.duration = info["duration"]

        # 生成封面
        try:
            cover_path = vdir / "cover.jpg"
            generate_cover(to_abs(video.file_path), cover_path)
            video.cover = to_rel(cover_path)
        except Exception as exc:
            logger.warning("封面生成失败（不影响导入）：%s", exc)

        db.commit()
        db.refresh(video)
        return video
    finally:
        db.close()


# ---------- 下载后学习链（设置驱动的流水线编排） ----------

def _chain_state_path(video_id: int) -> Path:
    """学习链断点状态文件：data/videos/{id}/chain_state.json。"""
    return VIDEOS_DIR / str(video_id) / "chain_state.json"


def _chain_write_state(video_id: int, next_step: str) -> None:
    """记录下一个待执行环节（done=全部完成）。"""
    try:
        _chain_state_path(video_id).write_text(
            json.dumps({"next_step": next_step}, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        logger.warning("学习链断点写入失败（不影响任务）：%s", exc)


def _chain_read_state(video_id: int) -> str | None:
    try:
        return json.loads(_chain_state_path(video_id).read_text(encoding="utf-8")).get("next_step")
    except (OSError, json.JSONDecodeError):
        return None


async def run_learning_chain(
    video_id: int, task: TaskInfo, asr_override: bool | None = None,
    resume: bool = False,
) -> None:
    """下载基础处理完成后的学习链：按设置串联 Whisper 转写 → AI 语义断句 → AI 翻译。

    设置项（AppSetting）：pipeline.auto_asr / pipeline.auto_resegment / pipeline.auto_translate
    （on/off）。asr_override：批量下载复选框覆盖（False=本批不听写；None=跟设置）。
    每步失败记 warning 不阻塞后续。
    """
    from app.services.settings_service import get_setting

    db = SessionLocal()
    try:
        auto_asr = get_setting(db, "pipeline.auto_asr") != "off"
        auto_reseg = get_setting(db, "pipeline.auto_resegment") != "off"
        auto_trans = get_setting(db, "pipeline.auto_translate") == "on"
    finally:
        db.close()
    if asr_override is not None:
        auto_asr = asr_override

    steps = []
    if auto_asr:
        steps.append("asr")
    if auto_reseg:
        steps.append("resegment")
    if auto_trans:
        steps.append("translate")
    if not steps:
        await task_manager.append_log(task, "学习链：全部关闭，跳过")
        return

    # 断点恢复：resume=True 时从上次暂停的环节继续（已完成的环节跳过）
    if not resume:
        _chain_write_state(video_id, steps[0])
    else:
        next_step = _chain_read_state(video_id)
        if next_step and next_step != "done" and next_step in steps:
            skipped = steps[: steps.index(next_step)]
            if skipped:
                await task_manager.append_log(
                    task, f"学习链断点续跑：跳过已完成环节（{'、'.join(skipped)}）"
                )
            steps = steps[steps.index(next_step) :]
        elif next_step == "done":
            await task_manager.append_log(task, "学习链断点续跑：已全部完成，无需重复")
            return

    await task_manager.append_log(task, f"学习链开始：{' → '.join(steps)}")

    for si, step in enumerate(steps):
        try:
            if step == "asr":
                from app.services.asr.transcribe_service import run_transcribe

                await task_manager.append_log(task, "学习链：Whisper 听写中…")
                await run_transcribe(video_id, task)
            elif step == "resegment":
                from app.services.subtitle.align_service import run_align

                await task_manager.append_log(task, "学习链：AI 语义断句中…")
                await run_align(video_id, task, sentence_mode="llm", strict_llm=True)
            elif step == "translate":
                from app.services.llm.translate_service import run_translate

                await task_manager.append_log(task, "学习链：AI 翻译/校对中…")
                # 续跑进入翻译环节时从其批次 checkpoint 继续
                await run_translate(video_id, task, resume=resume)
        except TaskCancelledError:
            raise
        except Exception as exc:
            logger.warning("学习链步骤 %s 失败（不阻塞后续）：%s", step, exc)
            await task_manager.append_log(task, f"学习链：{step} 失败（不阻塞后续步骤）：{exc}")
        # 每环节完成后记录下一环节（断点）
        nxt = steps[si + 1] if si + 1 < len(steps) else "done"
        _chain_write_state(video_id, nxt)

    await task_manager.append_log(task, "学习链完成")


# ---------- B 站下载 ----------

def _expand_b23(url: str) -> str | None:
    """展开 b23.tv 短链（跟随重定向取最终 URL，拿到含 BV 的真实链接），失败返回 None。"""
    import urllib.request

    try:
        req = urllib.request.Request(url.strip(), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.geturl()
    except Exception as exc:
        logger.warning("b23.tv 短链展开失败（%s）：%s", url, exc)
        return None


def resolve_bvid(url: str) -> str | None:
    """从下载链接解析 BV 号：先直接正则提取；b23.tv 短链先展开再提取（展开失败返回 None）。"""
    from app.services.downloader.bilibili import extract_bvid

    bv = extract_bvid(url)
    if bv:
        return bv
    if "b23.tv" in (url or ""):
        expanded = _expand_b23(url)
        if expanded:
            return extract_bvid(expanded)
    return None


def find_video_by_bvid(db: Session, bvid: str, part_index: int = 1) -> Video | None:
    """按 BV 号 + 分 P 序号在素材库中查已入库的 B 站视频。

    source_url 可能带追踪参数，统一提取 BV 号比对；多 P 视频按 (bvid, part_index)
    区分，避免下载了 P1 后 P2 被误判「已入库」。旧数据 part_index 为 NULL 视为 1。
    """
    from app.services.downloader.bilibili import extract_bvid

    for vid, surl, pidx in db.execute(
        select(Video.id, Video.source_url, Video.part_index).where(Video.source_type == "bilibili")
    ).all():
        if surl and extract_bvid(surl) == bvid and (pidx or 1) == part_index:
            return db.get(Video, vid)
    return None


def delete_video_fully(db: Session, video_id: int) -> bool:
    """删除视频及全部关联数据（字幕轨/片段/文本/听写记录/复习卡）与 data/videos/{id}/ 目录。

    SQLite 未开 FK pragma，ORM cascade 只覆盖 tracks/segments/texts；
    听写记录、复习卡需显式删除，生词出处显式置空。返回 False 表示视频不存在。
    """
    from sqlalchemy import delete as sql_delete
    from sqlalchemy import update as sql_update

    from app.models import DictationAttempt, ReviewCard, Segment, VocabularyWord

    video = db.get(Video, video_id)
    if video is None:
        return False
    seg_ids = list(db.scalars(select(Segment.id).where(Segment.video_id == video_id)).all())
    if seg_ids:
        db.execute(sql_delete(DictationAttempt).where(DictationAttempt.segment_id.in_(seg_ids)))
        db.execute(sql_delete(ReviewCard).where(ReviewCard.segment_id.in_(seg_ids)))
        db.execute(
            sql_update(VocabularyWord)
            .where(VocabularyWord.context_segment_id.in_(seg_ids))
            .values(context_segment_id=None)
        )
    db.delete(video)
    db.commit()
    shutil.rmtree(VIDEOS_DIR / str(video_id), ignore_errors=True)
    logger.info("视频已删除：video_id=%d（清理 %d 个片段的关联数据）", video_id, len(seg_ids))
    return True


async def create_download_task(url: str, part_index: int, quality: str,
                               title: str | None = None,
                               cover_url: str | None = None,
                               album_id: int | None = None) -> tuple[Video, TaskInfo | None]:
    """创建 B 站下载任务：先按 BV 号查库去重（已入库直接返回现有 video 且 task=None，
    不新建记录不下载），否则建 Video 记录，后台下载 + 后处理，返回 (video, task)。

    album_id 给定时：下载前就把视频归入该专辑（用户下载时前置选择专辑），
    下载完成后不再按 UP 主自动归类；为 None 则保持原有「按 UP 主自动归类」。
    """
    downloader = find_downloader(url)
    if downloader is None:
        raise RuntimeError(f"没有能处理该链接的下载器：{url}")

    # 去重/复用：按 BV 号 + 分 P 查库（b23.tv 短链先展开）——有有效文件才跳过；
    # 文件缺失（下载失败）则复用该记录重新下载（续传 .part）
    part = part_index or 1
    bvid = await asyncio.to_thread(resolve_bvid, url)
    video_id: int | None = None
    if bvid:
        db0 = SessionLocal()
        try:
            existing = find_video_by_bvid(db0, bvid, part)
            if existing is not None:
                if existing.file_path and Path(to_abs(existing.file_path)).exists():
                    logger.info("BV %s P%d 已入库且有文件（video_id=%d），不重复下载", bvid, part, existing.id)
                    return existing, None
                logger.info("BV %s P%d 已入库但文件缺失（video_id=%d），复用记录重新下载", bvid, part, existing.id)
                video_id = existing.id
        finally:
            db0.close()

    if video_id is None:
        db = SessionLocal()
        try:
            video = Video(title=title or url, source_type="bilibili", source_url=url,
                          part_index=part, album_id=album_id)
            db.add(video)
            db.commit()
            db.refresh(video)
            video_id = video.id
            # 封面立即入库：前端解析时已拿到 cover_url，直接下载本地，卡片第一时间有封面
            if cover_url:
                cover_path = video_dir(video_id) / "cover.jpg"
                await asyncio.to_thread(download_cover, cover_url, cover_path)
                if cover_path.exists():
                    video.cover = to_rel(cover_path)
                    db.commit()
        finally:
            db.close()
    else:
        # 复用失败记录：补 title/cover，文件后续重新下载（.part 续传）
        db = SessionLocal()
        try:
            v = db.get(Video, video_id)
            if album_id is not None:
                v.album_id = album_id
            if title and (not v.title or v.title == url):
                v.title = title
            if cover_url and not v.cover:
                cover_path = video_dir(video_id) / "cover.jpg"
                await asyncio.to_thread(download_cover, cover_url, cover_path)
                if cover_path.exists():
                    v.cover = to_rel(cover_path)
            db.commit()
        finally:
            db.close()

    async def job(task: TaskInfo) -> None:
        loop = asyncio.get_running_loop()

        # 记录下载前状态（取消时回滚到原状态）
        pre_title, pre_cover, pre_track_ids, pre_seg_ids = _snapshot_video_state(video_id)

        def rollback():
            _rollback_video_state(video_id, pre_title, pre_cover, pre_track_ids, pre_seg_ids)

        # 先快速获取元信息：标题与封面立即入库（下载中的卡片也有封面）
        try:
            info = await asyncio.to_thread(downloader.fetch_info, url, None)
            db0 = SessionLocal()
            try:
                v0 = db0.get(Video, video_id)
                if v0 is not None:
                    if info.title:
                        v0.title = info.title
                    if info.cover:
                        cover_path = video_dir(video_id) / "cover.jpg"
                        await asyncio.to_thread(download_cover, info.cover, cover_path)
                        if cover_path.exists():
                            v0.cover = to_rel(cover_path)
                    db0.commit()
                    await task_manager.append_log(task, f"已获取视频信息：{v0.title}")
            finally:
                db0.close()
        except Exception as exc:
            await task_manager.append_log(task, f"预取视频信息失败（不影响下载）：{exc}")

        def progress_cb(percent: float, stage: str, log: str | None) -> None:
            # yt-dlp 在子线程回调：取消时抛错中断下载（.part 续传文件保留）
            if task.cancel_requested:
                raise TaskCancelledError()
            # yt-dlp 在子线程回调，桥接到事件循环；下载阶段映射到 0~50%
            asyncio.run_coroutine_threadsafe(
                task_manager.update_progress(task, percent * 0.5, stage), loop
            )
            if log:
                asyncio.run_coroutine_threadsafe(task_manager.append_log(task, log), loop)

        options = DownloadOptions(
            part_index=part,
            quality=quality,
            output_dir=str(video_dir(video_id)),
        )
        await task_manager.update_progress(task, 1.0, "开始下载")
        try:
            result = await asyncio.to_thread(downloader.download, url, options, progress_cb)
            task_manager.check_cancelled(task)
        except TaskCancelledError:
            rollback()
            raise
        # 完整性检查：视频文件存在、非空、ffprobe 能读出有效时长（中断/损坏则明确失败）
        file_path = result.get("file_path")
        if not file_path:
            raise RuntimeError("视频下载失败：未找到视频文件")
        p = Path(file_path)
        if not p.exists() or p.stat().st_size == 0:
            raise RuntimeError("视频下载不完整：文件缺失或为空，请重试")
        try:
            probe = await asyncio.to_thread(probe_video, str(p))
            if (probe.get("duration") or 0) <= 0:
                raise RuntimeError("视频文件无法播放（ffprobe 校验失败），请重试")
        except RuntimeError:
            raise
        except Exception as exc:
            logger.warning("视频完整性 ffprobe 校验失败（不阻断）：%s", exc)
        # 更新视频记录
        db2 = SessionLocal()
        try:
            v = db2.get(Video, video_id)
            assert v is not None
            v.title = result["title"] or v.title
            v.file_path = to_rel(result["file_path"])
            v.duration = result["duration"]
            # UP 主信息入库 + 自动归类专辑
            v.uploader_mid = result.get("uploader_mid")
            v.uploader_name = result.get("uploader_name")
            # 封面：下载网络封面到本地；失败/缺失则从视频抽帧生成兜底
            cover_path = video_dir(video_id) / "cover.jpg"
            if result.get("cover_url"):
                await asyncio.to_thread(download_cover, result["cover_url"], cover_path)
            if not cover_path.exists():
                try:
                    generate_cover(to_abs(v.file_path), cover_path)
                except Exception as exc:
                    logger.warning("封面抽帧生成失败：%s", exc)
            if cover_path.exists():
                v.cover = to_rel(cover_path)
            db2.commit()
            if album_id is not None:
                # 用户下载时前置指定了专辑：覆盖自动归类（已在创建/复用时写入，这里兜底确保一致）
                v.album_id = album_id
                db2.commit()
            elif v.uploader_mid:
                from app.services.album_service import assign_uploader_album

                assign_uploader_album(db2, v)

            # 登记 CC 字幕轨
            cc_count = register_cc_subtitles(db2, video_id, result["subtitle_files"])
            await task_manager.append_log(task, f"CC 字幕登记 {cc_count} 条轨道")
        finally:
            db2.close()

        await task_manager.update_progress(task, 50.0, "下载完成，开始后处理")
        try:
            # 串联后处理流水线（进度 50%→100% 由流水线内部继续推进）
            await run_postprocess_pipeline(video_id, task)
            # 学习链（设置驱动）：Whisper 听写 → AI 语义断句 → AI 翻译；每步失败不阻塞
            await run_learning_chain(video_id, task)
        except TaskCancelledError:
            rollback()
            raise

    task = await task_manager.create_task(
        f"下载视频：{url}", job,
        metadata={"video_id": video_id,
                  "resume": {"kind": "download", "video_id": video_id}},
        queue_key="download",
    )
    db3 = SessionLocal()
    try:
        video = db3.get(Video, video_id)
        assert video is not None
        return video, task
    finally:
        db3.close()
