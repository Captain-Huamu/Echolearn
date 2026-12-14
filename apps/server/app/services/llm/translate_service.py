"""AI 翻译编排（阶段 5）：分批调用 LLM → 校对翻译轨（en_ai_translate / zh_ai_translate）。

策略：
- 每批 25 句，带前后 3 句上下文；
- 每句提供中文原字幕 + AI 听写英文 +（如有）英文原字幕；
- 强制 JSON 输出 [{index,text,notes}]，格式校验 + 失败重试一次（带纠错提示）；
- 累计 token 用量：写任务日志，并累计到 AppSetting(llm.total_tokens)。
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.paths import VIDEOS_DIR
from app.models import AppSetting, Segment, SegmentText, SubtitleTrack, Video
from app.models.database import SessionLocal
from app.services.library_service import register_track
from app.services.llm.base import LLMMessage
from app.services.llm.openai_compatible import create_segment_provider
from app.services.llm.prompt_loader import render_prompt
from app.services.subtitle.align_service import run_align
from app.tasks.manager import TaskCancelledError, TaskInfo, task_manager  # noqa: F401

logger = logging.getLogger(__name__)

# 每批句数 / 提示词字符预算：DeepSeek 直连大上下文 + deepseek-chat 大输出，
# 一次性录入整段字幕，单次调用完成（超长视频才分多批）。
BATCH_SIZE = 800
MAX_PROMPT_CHARS = 200000
CONTEXT_LINES = 3      # 前后上下文句数
TARGET_KIND = {"zh2en": "en_ai_translate", "en2zh": "zh_ai_translate"}
TARGET_LANG = {"zh2en": "en", "en2zh": "zh"}
# 提示词版本（translate_zh2en.md / translate_en2zh.md 内容变化时 bump；仅日志溯源，无缓存）
PROMPT_VERSION = "v1"


# ---------- 方向判断 ----------

def decide_direction(track_kinds: set[str]) -> str:
    """自动判断翻译方向：有中文轨 → 校对生成英文（zh2en）；否则英译中（en2zh）。"""
    if track_kinds & {"zh_original", "zh_ocr"}:
        return "zh2en"
    return "en2zh"


# ---------- 响应解析与校验 ----------

def _fix_unescaped_quotes(text: str) -> str:
    """修复 JSON 字符串内未转义的 ASCII 双引号（Fable 在中文文本里用 "…" 表引用）。

    启发式扫描：字符串内的 `"`，若其下一个非空白字符是结构符（, } ] :）则视为
    合法的串尾引号，否则视为内容引号转义为 \\"。仅在严格解析失败后的修复路径使用。
    """
    out: list[str] = []
    in_str = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and in_str and i + 1 < n:
            out.append(text[i : i + 2])  # 已转义序列原样带过（不参与引号判定）
            i += 2
            continue
        if ch == '"':
            if not in_str:
                in_str = True
                out.append(ch)
                i += 1
                continue
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            nxt = text[j] if j < n else ""
            if nxt in ",}]:":
                in_str = False
                out.append(ch)
            else:
                out.append('\\"')  # 内容引号 → 转义
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_llm_json(
    content: str, expected_count: int, allow_empty_text: bool = True
) -> list[dict[str, Any]]:
    """解析模型输出为 [{index,text,notes}]，容错 markdown 围栏；校验数量与字段。

    空 text 不再判失败（allow_empty_text=True 默认）：模型对空源句返回空是合理的，
    由调用方用源文本兜底。条数不符/index 错乱/JSON 解析失败仍抛错（供上层重试）。

    JSON 修复容错（Fable 间歇性输出坏 JSON 的实测对策）：尾随逗号剔除 +
    字符串内裸控制字符（json.loads strict=False）。严格校验语义不变。

    Raises:
        ValueError: 解析或结构校验失败（供上层重试）。
    """
    text = content.strip()
    # 去掉 markdown 围栏（```json ... ``` 或 ``` ... ```）
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    # 模型偶尔在 JSON 前后加说明文字：截取第一个 [ 到最后一个 ]
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise ValueError(f"响应中未找到 JSON 数组：{text[:100]}")
    sliced = text[start : end + 1]
    try:
        data = json.loads(sliced)
    except json.JSONDecodeError:
        # 修复尝试 1：尾随逗号（,"...}, 或 ,] 形式）
        repaired = re.sub(r",(\s*[}\]])", r"\1", sliced)
        try:
            # 修复尝试 2：strict=False 容忍字符串内裸换行/制表等控制字符
            data = json.loads(repaired, strict=False)
        except json.JSONDecodeError:
            # 修复尝试 3：字符串内未转义的 ASCII 双引号（Fable 中文引号实测根因）
            try:
                data = json.loads(_fix_unescaped_quotes(repaired), strict=False)
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, list):
        raise ValueError("响应不是 JSON 数组")
    if len(data) != expected_count:
        raise ValueError(f"条目数量不符：期望 {expected_count} 条，实得 {len(data)} 条")
    for i, item in enumerate(data):
        if not isinstance(item, dict) or "text" not in item:
            raise ValueError(f"第 {i} 条缺少 text 字段")
        # index 缺失/错乱时按顺序补齐（容错），但记录
        if item.get("index") != i:
            item["index"] = i
        item["text"] = str(item["text"]).strip()
        item["notes"] = str(item.get("notes", "")).strip()
        if not item["text"] and not allow_empty_text:
            raise ValueError(f"第 {i} 条 text 为空")
    return data


def fallback_text(payload: dict[str, Any]) -> str:
    """空句/批次失败时的兜底文本：源英文优先（en_asr > en_ocr > en_original > en）。"""
    for key in ("en_asr", "en_ocr", "en_original", "en", "zh"):
        text = str(payload.get(key) or "").strip()
        if text:
            return text
    return ""


# ---------- 分批 ----------

def make_batches(
    segments: list[Segment], text_lengths: list[int] | None = None
) -> list[tuple[int, int]]:
    """把片段分批（行数上限；提供 text_lengths 时加字符预算约束，防长句批次超限）。

    Args:
        text_lengths: 每句在提示词中的文本长度（zh+en_asr+en_original 合计），
            None 时退回纯行数分批（向后兼容）。
    """
    if text_lengths is None:
        return [(i, min(i + BATCH_SIZE, len(segments)))
                for i in range(0, len(segments), BATCH_SIZE)]
    batches: list[tuple[int, int]] = []
    lo = 0
    n = len(segments)
    while lo < n:
        hi = lo
        chars = 0
        while hi < n and hi - lo < BATCH_SIZE:
            seg_len = text_lengths[hi] + 64  # + JSON 结构开销
            if chars + seg_len > MAX_PROMPT_CHARS and hi > lo:
                break
            chars += seg_len
            hi += 1
        batches.append((lo, hi))
        lo = hi
    return batches


def _segment_payloads(
    seg_slice: list[Segment], text_map: dict[tuple[int, str], str], direction: str
) -> list[dict[str, Any]]:
    """构造一批句子的输入 JSON（zh2en: zh + 全部英文轨（标注来源）；en2zh: en）。"""
    payloads: list[dict[str, Any]] = []
    for i, seg in enumerate(seg_slice):
        if direction == "zh2en":
            payloads.append(
                {
                    "index": i,
                    "zh": text_map.get((seg.id, "zh_original")) or text_map.get((seg.id, "zh_ocr")) or "",
                    # 全部英文轨都喂给模型（标注来源轨名；可信度见提示词说明）
                    "en_original": text_map.get((seg.id, "en_original")) or "",
                    "en_ocr": text_map.get((seg.id, "en_ocr")) or "",
                    "en_asr": text_map.get((seg.id, "en_asr")) or "",
                }
            )
        else:
            payloads.append(
                {
                    "index": i,
                    "en": text_map.get((seg.id, "en_original")) or text_map.get((seg.id, "en_asr")) or "",
                }
            )
    return payloads


def _context_text(
    segments: list[Segment], center: tuple[int, int], text_map: dict[tuple[int, str], str], side: str
) -> str:
    """取批次前/后 CONTEXT_LINES 句的文本作为上下文。"""
    start_idx, end_idx = center
    if side == "before":
        ctx = segments[max(0, start_idx - CONTEXT_LINES) : start_idx]
    else:
        ctx = segments[end_idx : end_idx + CONTEXT_LINES]
    texts = []
    for seg in ctx:
        t = (
            text_map.get((seg.id, "zh_original"))
            or text_map.get((seg.id, "en_original"))
            or text_map.get((seg.id, "en_asr"))
            or ""
        )
        if t:
            texts.append(t)
    return " / ".join(texts) if texts else "（无）"


# ---------- token 用量累计 ----------

def _accumulate_tokens(db, prompt_tokens: int, completion_tokens: int) -> int:
    """累计 token 用量到 AppSetting(llm.total_tokens)，返回累计值。"""
    row = db.get(AppSetting, "llm.total_tokens")
    total = int(row.value) if row and row.value.isdigit() else 0
    total += prompt_tokens + completion_tokens
    if row is None:
        db.add(AppSetting(key="llm.total_tokens", value=str(total)))
    else:
        row.value = str(total)
    db.commit()
    return total


# ---------- 主流程 ----------

async def run_translate(
    video_id: int,
    task: TaskInfo,
    direction: str = "auto",
    resume: bool = False,
) -> None:
    """翻译流水线（后台任务）。

    已完成批次写入 checkpoint（data/videos/{id}/subs/.translate_checkpoint_{direction}.json），
    resume=True 从断点续跑。
    """
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            raise RuntimeError(f"视频不存在：{video_id}")

        tracks = db.scalars(
            select(SubtitleTrack).where(SubtitleTrack.video_id == video_id)
        ).all()
        kinds = {t.kind for t in tracks}
        if direction == "auto":
            direction = decide_direction(kinds)
        if direction not in TARGET_KIND:
            raise RuntimeError(f"不支持的翻译方向：{direction}")
        await task_manager.append_log(task, f"翻译方向：{direction}（目标轨 {TARGET_KIND[direction]}，提示词版本 {PROMPT_VERSION}）")

        # 查片段与现有文本
        segments = db.scalars(
            select(Segment).where(Segment.video_id == video_id).order_by(Segment.index)
        ).all()
        if not segments:
            raise RuntimeError("尚未生成对齐片段（请先执行字幕对齐）")
        texts = db.scalars(
            select(SegmentText).where(SegmentText.segment_id.in_([s.id for s in segments]))
        ).all()
        track_kind = {t.id: t.kind for t in tracks}
        # (segment_id, kind) → text
        text_map = {(t.segment_id, track_kind[t.track_id]): t.text for t in texts if t.track_id in track_kind}

        # 跳过空段（所有源轨文本均为空的片段不发给 LLM；输出轨里它们保持空）
        payloads_all = [_segment_payloads([seg], text_map, direction)[0] for seg in segments]
        active_idx = [
            i for i, p in enumerate(payloads_all)
            if any(str(v).strip() for v in p.values() if isinstance(v, str) and v)
        ]
        skipped = len(segments) - len(active_idx)
        active_segments = [segments[i] for i in active_idx]
        if skipped:
            await task_manager.append_log(
                task, f"跳过 {skipped} 个空片段（所有轨文本为空，输出保持空）"
            )

        provider = create_segment_provider()
        # 字符预算：按各句实际文本长度切批
        text_lengths = [
            sum(len(t) for t in p.values() if isinstance(t, str))
            for i, p in enumerate(payloads_all) if i in set(active_idx)
        ]
        batches = make_batches(active_segments, text_lengths)
        await task_manager.update_progress(
            task, 5.0, f"共 {len(active_segments)} 句（跳过空段 {skipped}），分 {len(batches)} 批翻译"
        )

        # 结果按原片段序号存放（空段保持空）
        results_by_idx: dict[int, dict[str, Any]] = {
            i: {"text": "", "notes": ""} for i in range(len(segments))
        }
        # 项目 L：断点续跑——resume 时加载 checkpoint 跳过已完成批次
        checkpoint_file = (
            VIDEOS_DIR / str(video_id) / "subs" / f".translate_checkpoint_{direction}.json"
        )
        done_batches = 0
        if resume and checkpoint_file.exists():
            try:
                ck = json.loads(checkpoint_file.read_text(encoding="utf-8"))
                results_by_idx.update({int(k): v for k, v in ck.get("results_by_idx", {}).items()})
                done_batches = int(ck.get("done_batches", 0))
                await task_manager.append_log(
                    task, f"从断点续跑：已完成 {done_batches}/{len(batches)} 批，直接跳过"
                )
            except (json.JSONDecodeError, OSError, ValueError) as exc:
                await task_manager.append_log(task, f"checkpoint 读取失败，从头翻译：{exc}")
                done_batches = 0

        ok_batches = 0
        fallback_batches = 0
        total_prompt = total_completion = 0
        chars_stateless = chars_sent = 0  # 会话模式 payload 对比统计
        for bi, (lo, hi) in enumerate(batches):
            if bi < done_batches:
                continue
            # 批次边界取消检查
            task_manager.check_cancelled(task)
            seg_slice = active_segments[lo:hi]
            count = hi - lo
            payloads = _segment_payloads(seg_slice, text_map, direction)
            prompt = render_prompt(
                f"translate_{direction}",
                segments_json=json.dumps(payloads, ensure_ascii=False, indent=1),
                context_before=_context_text(active_segments, (lo, hi), text_map, "before"),
                context_after=_context_text(active_segments, (lo, hi), text_map, "after"),
                count=count,
            )

            # 调用 + 校验 + 失败重试一次（带纠错提示）；两次不合格则整批兜底，不终止任务
            messages = [LLMMessage(role="user", content=prompt)]
            resp = None
            batch_results: list[dict[str, Any]] | None = None
            for attempt in range(2):
                resp = await asyncio.to_thread(
                    provider.chat, messages, 0.3, True
                )
                sent_chars = len("\n\n".join(m.content for m in messages))
                total_prompt += resp.prompt_tokens
                total_completion += resp.completion_tokens
                chars_stateless += len(prompt)
                chars_sent += sent_chars
                try:
                    batch_results = parse_llm_json(resp.content, count)
                    break
                except ValueError as exc:
                    # 诊断证据：失败时把原始输出片段（故障点附近）写任务日志，
                    # 便于事后定位真实坏法（Fable 间歇性坏 JSON 的复现素材）
                    import re as _re

                    pos_m = _re.search(r"char (\d+)", str(exc))
                    pos = int(pos_m.group(1)) if pos_m else 0
                    snippet = resp.content[max(0, pos - 80): pos + 80]
                    await task_manager.append_log(
                        task, f"批次 {bi + 1} 原始输出片段（故障点附近）：…{snippet}…"
                    )
                    if attempt == 0:
                        await task_manager.append_log(
                            task, f"批次 {bi + 1} 输出校验失败（{exc}），带纠错提示重试一次"
                        )
                        messages.append(LLMMessage(role="assistant", content=resp.content))
                        messages.append(
                            LLMMessage(
                                role="user",
                                content=f"输出格式错误：{exc}。请严格输出 {count} 条 JSON 数组，不要任何其他内容。",
                            )
                        )
            if batch_results is None:
                # 批次容错：两次都不合格 → 整批兜底，继续后续批次。
                # en2zh 方向不再把英文写进中文轨（信息诚实）：text 留空 + notes 标注，
                # 任务总结提示重跑；zh2en 方向兜底英文本就是目标语言，保持原行为。
                fallback_batches += 1
                if direction == "en2zh":
                    batch_results = [
                        {"index": i, "text": "", "notes": "（本句翻译失败，需重跑）"}
                        for i, p in enumerate(payloads)
                    ]
                    await task_manager.append_log(
                        task, f"批次 {bi + 1} 两次输出均不合格，整批 {count} 句标记翻译失败（不留英文冒充中文；继续后续批次）"
                    )
                else:
                    batch_results = [
                        {"index": i, "text": fallback_text(p), "notes": "（批次失败，原文兜底）"}
                        for i, p in enumerate(payloads)
                    ]
                    await task_manager.append_log(
                        task, f"批次 {bi + 1} 两次输出均不合格，整批 {count} 句用源英文兜底（继续后续批次）"
                    )
            else:
                ok_batches += 1
                # 空 text 兜底：模型对空源句/难句返回空；en2zh 方向留空+标注（不写英文冒充中文）
                for i, item in enumerate(batch_results):
                    if not item["text"]:
                        if direction == "en2zh":
                            item["notes"] = (item["notes"] + "；本句翻译失败，需重跑").strip("；")
                            await task_manager.append_log(
                                task, f"批次 {bi + 1} 第 {i} 条模型返回空，已标记翻译失败（en2zh 不留英文）"
                            )
                        else:
                            src = fallback_text(payloads[i])
                            item["text"] = src
                            item["notes"] = (item["notes"] + "；模型返回空，已用 ASR 原文兜底").strip("；")
                            await task_manager.append_log(
                                task, f"批次 {bi + 1} 第 {i} 条模型返回空，已用源文本兜底"
                            )

            for i, item in enumerate(batch_results):
                results_by_idx[active_idx[lo + i]] = item
            # 项目 L：批次落盘（暂停后断点续跑）
            try:
                checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
                checkpoint_file.write_text(
                    json.dumps({"results_by_idx": results_by_idx, "done_batches": bi + 1},
                               ensure_ascii=False),
                    encoding="utf-8",
                )
            except OSError as exc:
                logger.warning("checkpoint 写入失败（不影响任务）：%s", exc)
            percent = 5.0 + (bi + 1) / len(batches) * 85.0
            await task_manager.update_progress(
                task, percent, f"批次 {bi + 1}/{len(batches)} 完成"
            )
            await task_manager.append_log(
                task, f"批次 {bi + 1}/{len(batches)}：{count} 句，token +{resp.prompt_tokens}+{resp.completion_tokens}"
            )

        # 保存为行 JSON + 登记字幕轨
        lines = [
            {
                "start": seg.start,
                "end": seg.end,
                "text": results_by_idx[i]["text"],
                "notes": results_by_idx[i]["notes"],
            }
            for i, seg in enumerate(segments)
        ]
        subs_dir = VIDEOS_DIR / str(video_id) / "subs"
        subs_dir.mkdir(parents=True, exist_ok=True)
        out_file = subs_dir / f"ai_translate_{TARGET_LANG[direction]}.json"
        out_file.write_text(json.dumps(lines, ensure_ascii=False, indent=1), encoding="utf-8")
        register_track(
            db, video_id, kind=TARGET_KIND[direction], language=TARGET_LANG[direction],
            source=f"llm:{provider.model}", file_path=str(out_file),
        )

        # token 用量：任务日志 + 数据库累计；批次汇总
        total = _accumulate_tokens(db, total_prompt, total_completion)
        failed_sentences = sum(
            1 for item in results_by_idx.values() if "翻译失败" in (item.get("notes") or "")
        )
        summary = (
            f"翻译完成：{len(lines)} 句（跳过空段 {skipped}）；{ok_batches} 批成功，{fallback_batches} 批兜底；"
            f"本任务 token {total_prompt}+{total_completion}，累计 {total}；提示词版本 {PROMPT_VERSION}"
        )
        if failed_sentences:
            summary += f"；⚠️ {failed_sentences} 句翻译失败（已留空标注），需重跑"
        await task_manager.append_log(task, summary)
        # 全部完成：清掉 checkpoint
        checkpoint_file.unlink(missing_ok=True)

        # 重新对齐，把新轨写入 SegmentText（notes 一并聚合）；
        # 断句方式保持视频当前 align_mode（llm 不被覆盖回启发式，缓存命中零成本）
        await task_manager.update_progress(task, 95.0, "对齐翻译轨到片段")
        from app.services.subtitle.align_service import trailing_sentence_mode

        # 翻译收尾只重新对齐轨道 + 走缓存的断句，不重复校对 ASR（校对是「重新断句」里的
        # 显式步骤；此处重跑 correct_asr 无缓存，既浪费又可能非确定性漂移基准轨）
        await run_align(
            video_id, task, sentence_mode=trailing_sentence_mode(video),
            correction_mode="none",
        )
        await task_manager.update_progress(task, 100.0, "翻译完成")
    finally:
        db.close()
