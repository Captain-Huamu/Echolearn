"""字幕对齐编排：读轨道文件 → 生成 Segment → 对齐各轨 → 写库（后台任务）。"""

import asyncio
import logging

from sqlalchemy import delete, select

from app.models import Segment, SegmentText, SubtitleTrack, Video
from app.core.paths import to_abs
from app.models.database import SessionLocal
from app.services.subtitle.align import build_segments, choose_base_track
from app.services.subtitle.parser import parse_subtitle
from app.tasks.manager import TaskInfo, task_manager

logger = logging.getLogger(__name__)


class AlignDegradedError(RuntimeError):
    """AI 断句未达成（退级启发式 / 视频仍为启发式）。

    run_align 的「退级就是失败」只把传入任务置 failed（不抛异常，单视频路径已够用）；
    批量层用本异常把该结果转成可记账的失败，按视频回执而不是静默记「完成」。
    """


def trailing_sentence_mode(video) -> str:
    """任务完成后尾随自动重对齐的断句方式：保持视频当前 align_mode；
    从未对齐过的视频默认 AI 语义断句（llm——断句有缓存零 LLM 成本；
    LLM 不可用时 align 内部自动降级启发式并记日志/toast）。
    """
    if video.align_mode in ("llm", "heuristic"):
        return video.align_mode
    return "llm"


def trailing_correction_mode(video) -> str:
    """尾随对齐（转写/下载/翻译收尾）的 ASR 校对分支。

    已 AI 语义断句过的视频（align_mode=llm）：基准轨已被校对过，尾随对齐不再重复
    校对（correct_asr 无缓存，重复校对既浪费又因模型非确定性导致基准轨漂移）；
    从未 AI 断句的视频（首次断句）沿用默认微校准（llm）。
    """
    return "none" if video.align_mode == "llm" else "llm"


def align_provider_label(provider) -> str:
    """AI 断句来源标签：取 provider.name（deepseek / openai 等）。
    历史来源标签由前端直接展示。"""
    return getattr(provider, "name", "unknown")

# AI 语义断句的极端保护：句子超过此秒数才警告性拆分（常规句长由 LLM 按学习等级控制）
AI_MAX_SENTENCE_DURATION = 20.0


def warn_long_ai_sentences(lines: list[dict], threshold: float = AI_MAX_SENTENCE_DURATION) -> int:
    """AI 断句结果中的超长句记 warning 日志（这些句子随后会被警告性拆分）。返回超长句数。"""
    count = 0
    for line in lines:
        duration = line["end"] - line["start"]
        if duration > threshold:
            logger.warning(
                "AI 断句超长句（%.1fs > %.0fs），警告性拆分：%s",
                duration, threshold, (line.get("text") or "")[:40],
            )
            count += 1
    return count


def _persist_corrected_subtitle(track, lines: list[dict]) -> None:
    """把纠错后的基准轨行写回字幕文件（改词的同时词级时间戳与行文本已同步，直接回写整份）。"""
    import json as _json
    from pathlib import Path

    path = to_abs(track.file_path)
    if not path:
        return
    Path(path).write_text(
        _json.dumps(lines, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    logger.info("已写回纠错后的基准轨字幕：%s", path)


async def run_align(
    video_id: int, task: TaskInfo, sentence_mode: str | bool = True,
    strict_llm: bool = True,
    correction_mode: str = "llm",
    rechain_translate: bool = False,
) -> None:
    """对齐流水线：为视频生成 Segment 基准轴并对齐全部字幕轨。

    Args:
        sentence_mode: "llm"（AI 语义断句，LLM 不可用时自动降级启发式）/
            "heuristic" 或 True（启发式拼句）/ "none" 或 False（不拼句，直接用字幕行）。
        strict_llm: AI 断句降级启发式时是否把任务计为 failed。用户规则「退级就是失败」：
            默认 True——凡发起 AI 断句（含转写/翻译尾随自动对齐）却降级启发式，任务计 failed；
            仅「下载/导入收尾的自动对齐」这类真正 best-effort 场景显式传 False。
        correction_mode: AI 语义断句前的 ASR 校对分支——"llm"（微校准：LLM 带置信度
            自纠错，默认，短语级放宽）/ "ocr"（精校准：Fable 只判对错 + 实时 OCR 以 OCR
            为准）/ "none"（跳过校对）。
        rechain_translate: 「先翻译后断句」强制控制链——断句成功且视频已有 AI 翻译轨时，
            自动重跑翻译让译文跟随新段（免手动点，当前流程内跑完）。仅显式断句入口
            （重新断句/批量断句）置 True；翻译/转写收尾对齐置 False（默认），避免自递归。
        重建会清空旧 Segment，历史 DictationAttempt 保留但其 segment 关联可能悬空
        （见 PROGRESS.md 权衡说明）。
    """
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            raise RuntimeError(f"视频不存在：{video_id}")

        tracks = db.scalars(
            select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)
        ).all()
        usable = [t for t in tracks if t.file_path]
        if not usable:
            raise RuntimeError("没有可用的字幕轨文件（请先下载/导入并完成字幕提取）")

        # 1. 解析全部轨道（10%→40%）
        await task_manager.update_progress(task, 10.0, "解析字幕轨文件")
        track_lines: dict[int, list[dict]] = {}
        for t in usable:
            try:
                lines = parse_subtitle(to_abs(t.file_path) or "")
                track_lines[t.id] = lines
                await task_manager.append_log(
                    task, f"轨道 {t.kind}（{t.source}）解析出 {len(lines)} 行"
                )
            except RuntimeError as exc:
                await task_manager.append_log(task, f"轨道 {t.kind} 解析失败（跳过）：{exc}")
        if not track_lines:
            raise RuntimeError("所有字幕轨解析均失败")
        await task_manager.update_progress(task, 40.0, "字幕轨解析完成")

        # 2. 选择基准轨并生成 Segment（40%→60%）
        base = choose_base_track([t for t in usable if t.id in track_lines])
        assert base is not None
        base_lines = track_lines[base.id]
        mode = "heuristic" if sentence_mode is True else ("none" if sentence_mode is False else str(sentence_mode))
        actual_mode = mode  # 记录实际使用的断句方式（llm 降级时记启发式）
        actual_provider: str | None = None  # AI 断句来源标签（启发式/降级置空）
        fallback_reason: str | None = None  # AI 断句降级启发式的原因（非空=未按指令用 AI 断句）
        if mode == "llm":
            # AI 语义断句（层级化意群分析）：LLM 只做一次完整句+分句边界分析（结果缓存、
            # 与等级无关），本地按学习等级组装最终段——改等级重跑零 LLM 调用。
            # LLM 不可用时自动降级启发式。
            try:
                from app.services.llm.openai_compatible import create_segment_provider
                from app.services.subtitle.llm_segment import (
                    assemble_segments,
                    get_effective_level,
                    llm_analyze_provenance,
                )

                provider = create_segment_provider()
                level = get_effective_level(db)
                await task_manager.append_log(
                    task, f"AI 语义断句中（层级化意群分析，学习等级 {level}）…"
                )
                loop = asyncio.get_running_loop()

                def _prog(pct: float) -> None:
                    asyncio.run_coroutine_threadsafe(
                        task_manager.update_progress(task, 40.0 + pct * 0.15, "AI 语义断句中"), loop
                    )

                # A 模式（校对分支）：基准轨 ASR 校对——先校对再断句。
                # 改词的同时同步改词级时间戳与行文本，断句的词流映射才能逐字一致；
                # 校对失败不拖垮对齐，保留原文继续断句。
                # correction_mode: "llm"=微校准（LLM 带置信度自纠错）/ "ocr"=精校准
                # （Fable 只判对错 + 实时 OCR 以 OCR 为准）/ "none"=跳过。
                if base_lines and base_lines[0].get("words") and correction_mode != "none":
                    try:
                        if correction_mode == "ocr":
                            if not video.file_path:
                                raise RuntimeError("视频无媒体文件路径，无法实时 OCR")
                            from app.services.subtitle.asr_ocr_correct import correct_lines_with_ocr

                            await task_manager.append_log(task, "ASR 精校准中（Fable 检测 + 实时 OCR）…")
                            stats = await asyncio.to_thread(
                                correct_lines_with_ocr, base_lines, to_abs(video.file_path), provider
                            )
                            if stats["applied"]:
                                _persist_corrected_subtitle(base, base_lines)
                            await task_manager.append_log(
                                task,
                                f"ASR 精校准：检测 {stats['detected']} 行，应用 {stats['applied']} 处"
                                f"（未应用 {stats['skipped']} 行）",
                            )
                        else:
                            from app.services.subtitle.asr_correct import correct_lines

                            await task_manager.append_log(task, "ASR 纠错中（带置信度）…")
                            stats = await asyncio.to_thread(correct_lines, base_lines, provider)
                            if stats["applied"]:
                                _persist_corrected_subtitle(base, base_lines)
                            await task_manager.append_log(
                                task,
                                f"ASR 纠错：应用 {stats['applied']} 处"
                                f"（提出但未应用 {stats['skipped']} 处）",
                            )
                    except Exception as exc:
                        logger.warning("ASR 校对不可用，保留原文：%s", exc)
                        await task_manager.append_log(task, f"ASR 校对不可用，保留原文（{exc}）")

                before = len(base_lines)
                current_label = align_provider_label(provider)
                analysis, provenance, cache_hit = await asyncio.to_thread(
                    llm_analyze_provenance, base_lines, provider, _prog, video_id, current_label
                )
                # 标签诚实化：缓存命中读真实生产者；老缓存无生产者信息则保持未标注
                # （不瞎标：老缓存实为 kimi-cli 时代产出，不能标成当前 provider）
                actual_provider = provenance
                if cache_hit and provenance is None:
                    await task_manager.append_log(
                        task, "断句缓存无生产者信息，来源标签保持未标注（改学习等级可触发新分析自然带标签）"
                    )
                n_sent = len(analysis)
                n_fallback = sum(1 for s in analysis if s.get("fallback"))
                # 相信 AI：不再用标点/大小写启发式兜底半截句——AI 已补好标点，启发式反而会
                # 把「以 for/of/to 结尾」的完整句误判成半截句。
                base_lines = assemble_segments(analysis, level)
                if n_fallback:
                    await task_manager.append_log(
                        task,
                        f"AI 语义断句：{before} 行 → {n_sent} 句 → 组装 {len(base_lines)} 段"
                        f"（等级 {level}，{actual_provider or '来源未标注'}）；"
                        f"其中 {n_fallback} 句分句文本与词流不一致，已回归原文（保留原句时间戳）",
                    )
                else:
                    await task_manager.append_log(
                        task,
                        f"AI 语义断句：{before} 行 → {n_sent} 句 → 组装 {len(base_lines)} 段"
                        f"（等级 {level}，{actual_provider or '来源未标注'}）",
                    )
            except Exception as exc:
                logger.warning("AI 语义断句失败，降级启发式：%s", exc)
                await task_manager.append_log(task, f"AI 语义断句不可用，改用启发式（{exc}）")
                # 降级透明化：任务 metadata 携带 fallback 标记与原因，前端据此明确提示
                task.metadata["fallback"] = "heuristic"
                task.metadata["fallback_reason"] = str(exc)
                fallback_reason = str(exc)
                actual_mode = "heuristic"
        if mode == "heuristic" or actual_mode == "heuristic":
            from app.services.subtitle.sentences import merge_into_sentences

            before = len(base_lines)
            base_lines = merge_into_sentences(base_lines)
            await task_manager.append_log(
                task, f"句子完整性拼接（启发式）：{before} 行 → {len(base_lines)} 句"
            )
        # AI 语义断句：段已在组装阶段按等级与分句边界确定（免机械强拆、免过短句合并），
        # 仅保留 >20s 极端保护的 warning；启发式路径规则不变
        if actual_mode == "llm":
            warn_long_ai_sentences(base_lines)
            segments = sorted(
                (
                    {
                        "start": l["start"], "end": l["end"], "text": l["text"],
                        **({"words": l["words"]} if l.get("words") else {}),
                    }
                    for l in base_lines
                ),
                key=lambda s: s["start"],
            )
        else:
            segments = build_segments(base_lines)
        if not segments:
            raise RuntimeError(f"基准轨 {base.kind} 内容为空，无法生成时间轴")
        await task_manager.append_log(
            task, f"基准轨：{base.kind}（{base.source}），生成 {len(segments)} 个句子片段"
        )
        await task_manager.update_progress(task, 60.0, "基准时间轴生成完成")

        # 3. 清库重建：显式删 segment_texts（bulk delete 不触发 ORM 级联，
        #    SQLite 默认也不开外键级联，必须两步删，否则旧文本残留重复）
        db.execute(
            delete(SegmentText).where(
                SegmentText.segment_id.in_(
                    select(Segment.id).where(Segment.video_id == video_id)
                )
            )
        )
        db.execute(delete(Segment).where(Segment.video_id == video_id))
        db.flush()
        segment_rows: list[Segment] = []
        for idx, seg in enumerate(segments):
            row = Segment(video_id=video_id, index=idx, start=seg["start"], end=seg["end"])
            db.add(row)
            segment_rows.append(row)
        db.flush()  # 拿到 segment id

        # 4. 对齐每条轨（含基准轨自身）；带词级时间戳的轨（en_asr）聚合 words 写入 words_json
        import json as _json

        from app.services.subtitle.align import align_track_with_words

        for t in usable:
            lines = track_lines.get(t.id)
            if not lines:
                continue
            if actual_mode == "llm" and t.id == base.id:
                # 基准轨直接用组装好的段（含 AI 补的标点 + 词级时间戳）；从原始词重裁会
                # 丢掉 AI 补的标点。
                aligned = {
                    i: {"text": seg["text"], "words": seg.get("words") or [], "notes": None}
                    for i, seg in enumerate(segments)
                }
            else:
                aligned = align_track_with_words(
                    lines, segments, clip_words=(actual_mode == "llm")
                )
            for seg_idx, payload in aligned.items():
                db.add(
                    SegmentText(
                        segment_id=segment_rows[seg_idx].id,
                        track_id=t.id,
                        text=payload["text"],
                        words_json=_json.dumps(payload["words"], ensure_ascii=False)
                        if payload["words"]
                        else None,
                        notes=payload["notes"] or None,
                    )
                )
            await task_manager.append_log(task, f"轨道 {t.kind} 对齐完成：{len(aligned)} 段有文本")
        # 记录实际使用的断句方式与 AI 来源（溯源：llm 降级则记 heuristic + 置空来源）
        # 校准模式标签：仅 AI 断句成功才记（降级/启发式路径置空，不标「AI 断句的校准」）
        video.align_mode = actual_mode
        video.align_provider = actual_provider
        video.align_correction = correction_mode if actual_mode == "llm" else None
        db.commit()
        if fallback_reason is not None and strict_llm:
            # 显式「AI 断句」指令却降级启发式：不算成功，明确回执为失败
            task.status = "failed"
            task.error = f"AI 语义断句失败，已降级启发式断句：{fallback_reason}"
            await task_manager.append_log(task, f"任务失败：{task.error}")
            await task_manager.append_log(
                task, f"已降级完成：{len(segments)} 个片段（启发式断句，AI 断句未成功）"
            )
        else:
            await task_manager.update_progress(task, 100.0, "对齐完成")
            await task_manager.append_log(task, f"对齐完成：{len(segments)} 个片段（断句方式：{actual_mode}）")
            if rechain_translate:
                # 「先翻译后断句」强制控制链：断句成功且已有 AI 翻译轨 → 自动重跑翻译，
                # 让译文跟随新段（免手动点）。翻译收尾自己的 run_align 不传该标志，故不自递归。
                from app.services.llm.translate_service import run_translate

                track_kinds = {t.kind for t in tracks}
                directions = [
                    d for k, d in (("zh_ai_translate", "en2zh"), ("en_ai_translate", "zh2en"))
                    if k in track_kinds
                ]
                for direction in directions:
                    await task_manager.append_log(
                        task, f"检测到已有 AI 翻译轨，断句后自动重新翻译（{direction}）…"
                    )
                    await run_translate(video_id, task, direction=direction)
    finally:
        db.close()
