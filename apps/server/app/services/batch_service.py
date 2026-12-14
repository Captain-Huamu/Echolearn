"""批量下载与批量操作服务（批次 B）。

合规底线（PROJECT_SPEC）：批量上限 100 个/次、串行下载（不并发薅站）、
界面提示「请仅下载你有权使用的内容，仅限个人学习」。
"""

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import yt_dlp
from sqlalchemy import select

from app.core.paths import DATA_DIR
from app.models import Segment, SubtitleTrack, Video
from app.models.database import SessionLocal
from app.services.library_service import delete_video_fully, run_postprocess_pipeline
from app.services.subtitle.align_service import AlignDegradedError
from app.tasks.manager import STATUS_FAILED, STATUS_RUNNING, task_manager

logger = logging.getLogger(__name__)

# 合规：单次批量上限
BATCH_LIMIT = 100

_SPACE_RE = re.compile(r"space\.bilibili\.com/(\d+)")

# 空间列表缓存（同 uid 30 分钟内直接用缓存；文件存 data/space_cache.json）
SPACE_CACHE_FILE = DATA_DIR / "space_cache.json"
SPACE_CACHE_TTL = 30 * 60

# cookies.txt 默认路径（设置页上传；下载与空间拉取自动使用）
DEFAULT_COOKIES = DATA_DIR / "cookies.txt"


def default_cookies_path() -> str | None:
    """cookies.txt 存在则返回路径（供下载/拉取自动使用）。"""
    return str(DEFAULT_COOKIES) if DEFAULT_COOKIES.exists() else None


def parse_space_uid(url: str) -> str | None:
    """从 UP 主空间链接提取 uid。"""
    m = _SPACE_RE.search(url)
    return m.group(1) if m else None


def _load_space_cache() -> dict[str, Any]:
    if not SPACE_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(SPACE_CACHE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def clear_space_cache() -> None:
    """清空空间列表缓存（设置页可调用）。"""
    if SPACE_CACHE_FILE.exists():
        SPACE_CACHE_FILE.unlink()


def fetch_space_videos(uid: str, limit: int = 50, cookies_path: str | None = None) -> list[dict[str, Any]]:
    """用 yt-dlp extract_flat 拉取 UP 主投稿列表（只拉元数据不下载）。

    同 uid 30 分钟内走文件缓存（风控缓解）；请求间 sleep_requests 1.5s。
    extract_flat 拿不到标题时用 B 站 view API 逐个补（0.6s 间隔防风控，结果一并缓存）。
    """
    # 缓存命中直接返回
    cache = _load_space_cache()
    entry = cache.get(uid)
    if entry and time.time() - entry.get("ts", 0) < SPACE_CACHE_TTL:
        logger.info("空间列表命中缓存（uid=%s，%d 条）", uid, len(entry["videos"]))
        return entry["videos"]

    url = f"https://space.bilibili.com/{uid}/video"
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "playlistend": min(limit, BATCH_LIMIT),
        "sleep_requests": 1.5,  # 风控缓解：请求间隔
    }
    cookie = cookies_path or default_cookies_path()
    if cookie:
        opts["cookiefile"] = cookie
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    out: list[dict[str, Any]] = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        vid = entry.get("id") or ""
        full_url = entry.get("url") or f"https://www.bilibili.com/video/{vid}/"
        out.append({
            "id": vid,
            "title": entry.get("title") or vid,
            "duration": entry.get("duration"),
            "url": full_url,
        })

    # 标题补全：extract_flat 只有 BV 号时，用 view API 逐个补（0.6s 间隔防风控）
    need_title = [v for v in out if v["title"] == v["id"]]
    if need_title:
        import urllib.request

        for i, v in enumerate(need_title):
            if i > 0:
                time.sleep(0.6)
            try:
                req = urllib.request.Request(
                    f"https://api.bilibili.com/x/web-interface/view?bvid={v['id']}",
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("code") == 0 and data.get("data"):
                    v["title"] = data["data"].get("title") or v["title"]
                    v["duration"] = data["data"].get("duration") or v["duration"]
            except Exception as exc:
                logger.warning("标题补全失败（%s）：%s", v["id"], exc)

    # 写缓存
    cache[uid] = {"ts": time.time(), "videos": out}
    SPACE_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    SPACE_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return out


def annotate_library_status(videos: list[dict[str, Any]], uploader_mid: str) -> None:
    """给空间列表每项标注：已入库（按 BV 号比对 videos.source_url）+ 该 UP 主的已有专辑名。

    source_url 可能带追踪参数（?spm_id_from=...），统一提取 BV 号比对。
    """
    from app.services.downloader.bilibili import extract_bvid

    db = SessionLocal()
    try:
        existing: set[str] = set()
        for (url,) in db.execute(
            select(Video.source_url).where(Video.source_type == "bilibili")
        ).all():
            bv = extract_bvid(url)
            if bv:
                existing.add(bv)
        from app.models import Album

        album = db.scalar(
            select(Album).where(Album.uploader_mid == uploader_mid, Album.kind == "uploader")
        )
        for v in videos:
            v["in_library"] = v["id"] in existing
            v["album_name"] = album.name if album else None
    finally:
        db.close()


# ---------- 批量下载 ----------

async def run_batch_download(
    urls: list[str],
    task,
    quality: str = "",
    auto_asr: bool | None = None,
    cookies_path: str | None = None,
    resume_from: int = 0,
) -> None:
    """批量下载父任务：串行逐个下载（合规），单个失败不中断，可在视频边界停止。

    resume_from：断点续跑——跳过前 resume_from 个已完成视频（父任务暂停时记
    metadata.done_count）。
    """
    from app.services.library_service import create_download_task

    if resume_from:
        await task_manager.append_log(task, f"断点续跑：跳过前 {resume_from} 个已完成视频")
        urls = urls[resume_from:]

    total = len(urls)
    ok = fail = skipped = 0
    for i, url in enumerate(urls):
        task_manager.check_cancelled(task)  # 视频边界停止
        await task_manager.update_progress(
            task, i / total * 100, f"第 {i + 1}/{total} 个下载中"
        )
        try:
            # 复用单视频下载（建子任务跑完整流程；这里直接用其逻辑但不创建独立任务，
            # 进度统一由父任务汇报）；sub_task=None 表示 BV 已入库，跳过
            video, sub_task = await create_download_task(url, 1, quality)
            if sub_task is None:
                skipped += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个：已入库，跳过（《{video.title}》video_id={video.id}）"
                )
                continue
            await task_manager.append_log(task, f"第 {i + 1}/{total} 个：{video.title}（任务 {sub_task.id}）")
            # 等子任务完成
            while True:
                sub = task_manager.get_task(sub_task.id)
                if sub is None or sub.status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(1)
                if task.cancel_requested:
                    task_manager.request_cancel(sub_task.id)
            sub = task_manager.get_task(sub_task.id)
            if sub and sub.status == "succeeded":
                ok += 1
                await task_manager.append_log(task, f"第 {i + 1}/{total} 个完成：{video.title}")
            else:
                fail += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个失败：{video.title}（{sub.error if sub else '未知'}）"
                )
            # 断点记账：父任务暂停后可从第 N 个视频继续（含已入库跳过的）
            task.metadata["done_count"] = resume_from + i + 1
            # 学习链（设置驱动；批量对话框「自动 Whisper」复选框可覆盖本批：
            # 取消勾选=本批不听写，勾选/缺省=跟设置页「下载后自动执行」）
            if sub and sub.status == "succeeded":
                from app.services.library_service import run_learning_chain

                try:
                    await task_manager.update_progress(
                        task, (i + 0.5) / total * 100, f"第 {i + 1}/{total} 个学习链中"
                    )
                    await run_learning_chain(
                        video.id, task,
                        asr_override=(auto_asr if auto_asr is not None else None),
                    )
                except Exception as exc:
                    await task_manager.append_log(
                        task, f"第 {i + 1}/{total} 个学习链失败（不中断）：{exc}"
                    )
        except Exception as exc:
            fail += 1
            await task_manager.append_log(task, f"第 {i + 1}/{total} 个失败：{url}（{exc}）")

    await task_manager.update_progress(task, 100.0, "批量下载完成")
    await task_manager.append_log(
        task, f"批量下载完成：成功 {ok} 个，跳过 {skipped} 个，失败 {fail} 个"
    )


async def run_download_parts(
    url: str,
    part_indexes: list[int],
    task,
    quality: str = "",
    title: str | None = None,
    cover_url: str | None = None,
    album_id: int | None = None,
) -> None:
    """串行下载同一视频的多个分 P（一个父任务，逐个建子任务并等待完成）。

    单视频「一键下载全部分 P」用：**串行**逐个下，复用 create_download_task
    （其子任务已含下载 + 后处理 + 学习链），等每个子任务跑完再下下一个——避免前端
    循环创建几十个并发任务、每个都起 Whisper 听写把 CPU/内存打爆。
    """
    from app.services.library_service import create_download_task

    total = len(part_indexes)
    ok = fail = skipped = 0
    for i, part_index in enumerate(part_indexes):
        task_manager.check_cancelled(task)
        await task_manager.update_progress(
            task, i / total * 100, f"第 {i + 1}/{total} 个分 P（P{part_index}）下载中"
        )
        try:
            video, sub_task = await create_download_task(
                url, part_index, quality, title=title, cover_url=cover_url,
                album_id=album_id,
            )
            if sub_task is None:
                skipped += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{part_index}）：已入库，跳过"
                )
                continue
            await task_manager.append_log(
                task, f"第 {i + 1}/{total} 个（P{part_index}）：开始（《{video.title}》）"
            )
            # 等子任务结束（下载 + 后处理 + 学习链都跑完再下下一个）
            while True:
                sub = task_manager.get_task(sub_task.id)
                if sub is None or sub.status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(1)
                if task.cancel_requested:
                    task_manager.request_cancel(sub_task.id)
            sub = task_manager.get_task(sub_task.id)
            if sub and sub.status == "succeeded":
                ok += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{part_index}）完成"
                )
            else:
                fail += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{part_index}）失败：{sub.error if sub else '未知'}"
                )
        except Exception as exc:
            fail += 1
            await task_manager.append_log(
                task, f"第 {i + 1}/{total} 个（P{part_index}）异常：{exc}"
            )

    await task_manager.update_progress(task, 100.0, "分 P 下载完成")
    summary = f"分 P 下载完成：成功 {ok} 个，失败 {fail} 个，跳过 {skipped} 个"
    await task_manager.append_log(task, summary)
    if fail:
        task.status = STATUS_FAILED
        task.error = summary


async def run_redownload_failed(task) -> None:
    """串行重新下载所有「下载失败」（file_path 为空）的 B 站视频。

    素材库「重新下载失败项」用：把库里所有没有视频文件的 B 站记录逐个串行重下，
    复用 create_download_task 的去重（文件缺失→复用记录重下）与续传，等每个子任务
    跑完再下下一个——避免用户逐张点「重新下载」造成并发把资源打爆。
    """
    from app.services.library_service import create_download_task

    db = SessionLocal()
    try:
        failed = db.scalars(
            select(Video).where(
                Video.source_type == "bilibili",
                (Video.file_path.is_(None)) | (Video.file_path == ""),
            )
        ).all()
        items = [
            {"id": v.id, "url": v.source_url, "part": v.part_index or 1, "title": v.title}
            for v in failed
        ]
    finally:
        db.close()

    total = len(items)
    if total == 0:
        await task_manager.update_progress(task, 100.0, "没有下载失败的视频")
        await task_manager.append_log(task, "没有下载失败的视频")
        return

    ok = fail = 0
    for i, item in enumerate(items):
        task_manager.check_cancelled(task)
        await task_manager.update_progress(
            task, i / total * 100, f"第 {i + 1}/{total} 个重新下载（P{item['part']}）"
        )
        try:
            video, sub_task = await create_download_task(item["url"], item["part"], "")
            if sub_task is None:
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{item['part']}）：已有文件，跳过"
                )
                continue
            await task_manager.append_log(
                task, f"第 {i + 1}/{total} 个（P{item['part']}）：开始（《{item['title']}》）"
            )
            while True:
                sub = task_manager.get_task(sub_task.id)
                if sub is None or sub.status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(1)
                if task.cancel_requested:
                    task_manager.request_cancel(sub_task.id)
            sub = task_manager.get_task(sub_task.id)
            if sub and sub.status == "succeeded":
                ok += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{item['part']}）完成"
                )
            else:
                fail += 1
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个（P{item['part']}）失败：{sub.error if sub else '未知'}"
                )
        except Exception as exc:
            fail += 1
            await task_manager.append_log(
                task, f"第 {i + 1}/{total} 个（P{item['part']}）异常：{exc}"
            )

    await task_manager.update_progress(task, 100.0, "重新下载完成")
    summary = f"重新下载完成：成功 {ok} 个，失败 {fail} 个"
    await task_manager.append_log(task, summary)
    if fail:
        task.status = STATUS_FAILED
        task.error = summary


async def run_resegment_degraded(task) -> None:
    """串行重跑所有「AI 断句失败/未对齐」的视频（有文件但 align_mode != llm）。

    断点继续（LLM 欠费恢复后）用：把此前因 LLM 失败降级成启发式、或尚未对齐的视频
    逐个重新 AI 语义断句（复用 resegment 批量动作的串行 + 退级回执逻辑）。
    """
    db = SessionLocal()
    try:
        degraded = db.scalars(
            select(Video.id).where(
                Video.source_type == "bilibili",
                Video.file_path.isnot(None),
                Video.file_path != "",
                (Video.align_mode.is_(None)) | (Video.align_mode != "llm"),
            )
        ).all()
    finally:
        db.close()

    total = len(degraded)
    if total == 0:
        await task_manager.update_progress(task, 100.0, "没有需要重新断句的视频")
        await task_manager.append_log(task, "没有需要重新断句的视频")
        return

    await task_manager.append_log(task, f"发现 {total} 个视频需要重新 AI 断句")
    await run_batch_action(list(degraded), "resegment", task)


# ---------- 批量操作 ----------

_BATCH_ACTIONS = ("ocr", "transcribe", "translate", "delete", "album", "resegment")


async def run_batch_action(
    video_ids: list[int], action: str, task, album_id: int | None = None
) -> None:
    """批量操作父任务：串行队列执行，单个失败不中断，边界可停止。

    action="album" 时 album_id 为目标专辑（None=未归类）。
    action="resegment" 时对每个视频跑 AI 语义断句（llm；断句缓存命中零 LLM 调用）。
    """
    if action not in _BATCH_ACTIONS:
        raise RuntimeError(f"不支持的批量操作：{action}（支持 {'/'.join(_BATCH_ACTIONS)}）")

    total = len(video_ids)
    ok = fail = degraded = 0
    degraded_titles: list[str] = []
    for i, vid in enumerate(video_ids):
        task_manager.check_cancelled(task)  # 视频边界停止
        await task_manager.update_progress(task, i / total * 100, f"第 {i + 1}/{total} 个（{action}）")
        try:
            await _run_one_action(vid, action, task, album_id)
            ok += 1
            await task_manager.append_log(task, f"第 {i + 1}/{total} 个完成（video_id={vid}）")
        except Exception as exc:
            fail += 1
            if isinstance(exc, AlignDegradedError):
                # 回执诚实（用户规则「退级就是失败」）：AI 断句退级单独记账并在末尾点名
                degraded += 1
                degraded_titles.append(_video_title(vid))
                await task_manager.append_log(
                    task, f"第 {i + 1}/{total} 个退级（video_id={vid}）：{exc}"
                )
            else:
                await task_manager.append_log(task, f"第 {i + 1}/{total} 个失败（video_id={vid}）：{exc}")
            # 退级已按视频记账：复位父任务状态，批内后续视频继续（末尾汇总统一判失败）
            task.status = STATUS_RUNNING
            task.error = None

    summary = f"批量操作完成：成功 {ok} 个，失败 {fail} 个"
    if degraded:
        summary += f"；其中 {degraded} 个 AI 断句退级/未达成：{'、'.join(degraded_titles)}"
        task.status = STATUS_FAILED
        task.error = summary
        await task_manager.append_log(task, f"任务失败：{summary}")
    await task_manager.update_progress(task, 100.0, f"批量操作完成（{action}）")
    await task_manager.append_log(task, summary)


def _video_title(video_id: int) -> str:
    """批量回执用的视频标题（数据库不存在时退回 id）。"""
    db = SessionLocal()
    try:
        v = db.get(Video, video_id)
        return f"《{v.title}》" if v else f"video_id={video_id}"
    finally:
        db.close()


async def _run_one_action(video_id: int, action: str, task, album_id: int | None = None) -> None:
    """单个视频的批量操作分发（复用现有单视频逻辑）。"""
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            raise RuntimeError(f"视频不存在：{video_id}")
        title = video.title
    finally:
        db.close()

    if action == "ocr":
        await run_postprocess_pipeline(video_id, task, run_ocr=True)
    elif action == "transcribe":
        from app.services.asr.transcribe_service import run_transcribe

        await run_transcribe(video_id, task)
        # 回执诚实：转写完成但视频仍非 AI 语义断句 → 与翻译同口径，转为可记账的失败回执
        db = SessionLocal()
        try:
            v = db.get(Video, video_id)
            not_ai = v is not None and v.align_mode != "llm"
        finally:
            db.close()
        if not_ai:
            raise AlignDegradedError(
                f"《{title}》转写完成，但断句为启发式（AI 语义断句未成功）"
            )
    elif action == "translate":
        from app.services.llm.translate_service import run_translate

        await run_translate(video_id, task)
        # 回执诚实：翻译完成但视频仍非 AI 语义断句（此前退级后尾随对齐沿用启发式、
        # 本次未重试）——不许静默记「完成」，转为可记账的失败回执
        db = SessionLocal()
        try:
            v = db.get(Video, video_id)
            not_ai = v is not None and v.align_mode != "llm"
        finally:
            db.close()
        if not_ai:
            raise AlignDegradedError(
                f"《{title}》翻译完成，但断句为启发式（AI 语义断句此前未成功，本次未重试）"
            )
    elif action == "delete":
        db = SessionLocal()
        try:
            if delete_video_fully(db, video_id):
                await task_manager.append_log(task, f"已删除：{title}")
        finally:
            db.close()
    elif action == "album":
        from app.services.album_service import assign_videos_to_album

        db = SessionLocal()
        try:
            assign_videos_to_album(db, [video_id], album_id)
            await task_manager.append_log(task, f"已移入专辑：{title}")
        finally:
            db.close()
    elif action == "resegment":
        # AI 语义断句（批量）：无可用字幕轨/基准轨的视频跳过并记日志
        from sqlalchemy import func as _func

        from app.services.subtitle.align_service import run_align

        db = SessionLocal()
        try:
            usable = db.scalar(
                select(_func.count(SubtitleTrack.id)).where(
                    SubtitleTrack.video_id == video_id, SubtitleTrack.file_path.isnot(None)
                )
            )
        finally:
            db.close()
        if not usable:
            await task_manager.append_log(task, f"《{title}》无可用字幕轨，跳过 AI 断句")
            return
        await run_align(video_id, task, sentence_mode="llm", strict_llm=True,
                        rechain_translate=True)
        db = SessionLocal()
        try:
            v = db.get(Video, video_id)
            provider = v.align_provider if v else None
            n = db.scalar(
                select(_func.count(Segment.id)).where(Segment.video_id == video_id)
            ) or 0
        finally:
            db.close()
        await task_manager.append_log(
            task, f"《{title}》→ {n} 段（AI 语义断句，来源 {provider or '未标注'}）"
        )

    # 「退级就是失败」批量记账：run_align/run_translate 降级时只把父任务置 failed
    # （不抛异常），必须显式转成异常，批量层才能按视频记「退级」而不是静默「完成」。
    if task.status == STATUS_FAILED:
        raise AlignDegradedError(task.error or "AI 语义断句失败")
