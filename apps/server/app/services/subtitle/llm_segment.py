"""AI 语义断句：层级化意群分析 + 本地按等级组装。

设计（断句深度改造）：
- LLM 一次调用完成层级分析：完整句边界 + 句内分句边界（每个分句标注
  can_split_before=此处断开语法/关联上是否可接受 + 理由）；
- 缓存的是层级分析结果（与等级无关）——设置页改学习等级后重新断句零 LLM 调用，
  本地按等级目标时长重新组装即可；
- 组装规则：绝不把多个独立完整句合并成一段（除非都很短）；长难句只在
  can_split_before=true 的分句边界拆；词级时间戳精确落点。

教学目的（写进提示词）：练听力、培养语感，每段是一个完整意思单元或合法分句。
"""

import difflib
import hashlib
import json
import logging
import re
from typing import Any

from app.core.paths import DATA_DIR
from app.services.llm.base import BaseLLMProvider, LLMMessage
from app.services.llm.prompt_loader import render_prompt

logger = logging.getLogger(__name__)

# 每批行数 / 提示词字符预算：DeepSeek 直连大上下文 + deepseek-chat 大输出
# （max_tokens=32768），一次性录入整段字幕（≈800 行输入 12 万字符、输出 2.5 万 token）
# 都在安全区，绝大多数视频单次调用完成。
BATCH_SIZE = 800
MAX_PROMPT_CHARS = 200000

# 断句缓存目录
RESEGMENT_CACHE_DIR = DATA_DIR / "cache" / "resegment"

# 提示词/分析结构版本：resegment.md 或分析结构变化时 bump，旧缓存自动失效
PROMPT_VERSION = "v8"

# 等级 → 目标段时长区间（秒）：(下限, 上限)。等级只影响本地组装，不进提示词
LEVEL_TARGETS = {1: (5.0, 8.0), 2: (8.0, 12.0), 3: (12.0, 15.0)}


class LLMResegmentError(RuntimeError):
    """AI 断句失败（解析/校验不过），调用方应降级启发式。"""


# ---------- 用户等级（从听写历史计算） ----------

def compute_user_level(db) -> int:
    """从 DictationAttempt 统计用户等级：
    - 近 20 次平均分 >= 85 且总句数 >= 50 → 3（熟练）
    - 总句数 >= 20 且近 20 均分 >= 70 → 2（进阶）
    - 否则 1（新手）
    """
    from sqlalchemy import select

    from app.models import DictationAttempt

    attempts = db.scalars(
        select(DictationAttempt)
        .order_by(DictationAttempt.created_at.desc(), DictationAttempt.id.desc())
        .limit(20)
    ).all()
    total = db.query(DictationAttempt).count()
    if not attempts:
        return 1
    recent_avg = sum(a.score for a in attempts) / len(attempts)
    if total >= 50 and recent_avg >= 85:
        return 3
    if total >= 20 and recent_avg >= 70:
        return 2
    return 1


def get_effective_level(db) -> int:
    """有效等级：设置页手动覆盖（llm.segment_level=1/2/3）优先，否则自动计算。"""
    from app.services.settings_service import get_setting

    manual = get_setting(db, "llm.segment_level")
    if manual in ("1", "2", "3"):
        return int(manual)
    return compute_user_level(db)


# ---------- 层级分析结果缓存（与等级无关） ----------

def _cache_key(video_id: int, lines: list[dict[str, Any]]) -> str:
    """缓存键：video_id + 基准轨内容 hash + 提示词版本（不含等级——等级只影响本地组装）。"""
    content = json.dumps(
        [(round(l["start"], 2), round(l["end"], 2), l["text"]) for l in lines],
        ensure_ascii=False,
    )
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    return f"v{video_id}_{digest}_{PROMPT_VERSION}"


def _cache_get(key: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """读缓存。返回 (analysis, produced_by)。

    新格式：{"produced_by": "sider:claude-fable-5.1", "sentences": [...]}；
    老格式（裸数组，无生产者信息）→ produced_by=None（诚实：不瞎标）。
    """
    path = RESEGMENT_CACHE_DIR / f"{key}.json"
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None, None
    if isinstance(data, list):
        return data, None  # 老缓存：无生产者信息
    if isinstance(data, dict) and isinstance(data.get("sentences"), list):
        return data["sentences"], data.get("produced_by") or None
    return None, None


def _cache_set(key: str, analysis: list[dict[str, Any]], produced_by: str | None = None) -> None:
    RESEGMENT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = RESEGMENT_CACHE_DIR / f"{key}.json"
    # 新格式带生产者标签（断句来源诚实化：缓存命中时标签读真实生产者）
    payload = {"produced_by": produced_by, "sentences": analysis}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


# ---------- 校验 ----------

def validate_groups(groups: list[list[int]], n_lines: int) -> list[list[int]]:
    """校验 LLM 分组：行号连续覆盖 0..n_lines-1、无重叠、无越界、组内连续有序。

    Returns:
        规范化后的分组（组内排序、组间排序）。

    Raises:
        LLMResegmentError: 校验失败（调用方降级启发式）。
    """
    if n_lines <= 0:
        raise LLMResegmentError("字幕行为空")
    if not groups:
        raise LLMResegmentError("LLM 返回空分组")

    covered: list[int] = []
    for g in groups:
        if not g or not all(isinstance(i, int) for i in g):
            raise LLMResegmentError(f"分组含非法行号：{g}")
        if g != sorted(g):
            raise LLMResegmentError(f"组内行号不连续有序：{g}")
        covered.extend(g)

    expected = list(range(n_lines))
    if sorted(covered) != expected:
        missing = set(expected) - set(covered)
        dup = len(covered) - len(set(covered))
        raise LLMResegmentError(
            f"分组覆盖不完整：缺 {sorted(missing)[:5]}，重复 {dup} 个"
        )
    # 组间连续（前一组最大行号 + 1 == 后一组最小行号）
    sorted_groups = sorted(groups, key=lambda g: g[0])
    for prev, nxt in zip(sorted_groups, sorted_groups[1:]):
        if prev[-1] + 1 != nxt[0]:
            raise LLMResegmentError(f"组间不连续：{prev} 与 {nxt}")
    return sorted_groups


def validate_sentence_groups(groups: list[list[int]], n_lines: int) -> list[list[int]]:
    """校验层级分析的句子分组（宽松版）：允许相邻句子共享边界行——whisper 一行常含
    多个句子的片段，句边界落在行内时该行同属于涉及的所有相邻句（词流映射会精确切开）。

    只做硬性结构校验（空/非法行号/组内不连续重复/组序回退）。**覆盖缺口与组间不连续
    不再判失败**：词流映射按 clause 文本逐词匹配，缺口处自动回归原文兜底（无数据丢失、
    只是更粗粒度），比「整批/整视频退化启发式」代价小得多。
    """
    if n_lines <= 0:
        raise LLMResegmentError("字幕行为空")
    if not groups:
        raise LLMResegmentError("LLM 返回空分组")

    for g in groups:
        if not g or not all(isinstance(i, int) for i in g):
            raise LLMResegmentError(f"分组含非法行号：{g}")
        if g != sorted(g) or len(set(g)) != len(g):
            raise LLMResegmentError(f"组内行号不连续有序：{g}")
    for prev, nxt in zip(groups, groups[1:]):
        # 单调推进：起点/终点不回退（组间顺序回退仍判失败——原始问题）；缺行/组间空隙
        # 交给词流映射兜底，不在此判失败
        if nxt[0] < prev[0] or nxt[-1] < prev[-1]:
            raise LLMResegmentError(f"组间顺序回退：{prev} 与 {nxt}")
    return groups


# ---------- 响应解析 ----------

def _extract_json(content: str) -> Any:
    """从 LLM 响应提取第一个完整 JSON 值（对象或数组），容错 markdown 围栏与前后文字。

    用 raw_decode 只取首个 JSON 值，忽略其后可能多出的重复对象/说明文字——模型偶发在
    JSON 后多输出一份或尾注，`json.loads` 会因「Extra data」失败（ASR 校对已实测踩坑）。
    """
    text = content.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    arr = text.find("[")
    if start < 0 or (0 <= arr < start):
        start = arr
    if start < 0:
        raise LLMResegmentError(f"响应中未找到 JSON：{text[:100]}")
    try:
        value, _end = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise LLMResegmentError(f"JSON 解析失败：{exc}") from exc
    return value


def parse_analysis_response(content: str) -> list[dict[str, Any]]:
    """解析层级分析 JSON：{"sentences": [{"lines": [...], "clauses": [...]}]}。"""
    data = _extract_json(content)
    sentences = data.get("sentences") if isinstance(data, dict) else None
    if not isinstance(sentences, list) or not sentences:
        raise LLMResegmentError("响应缺少 sentences 数组")
    for s in sentences:
        if not isinstance(s.get("lines"), list) or not isinstance(s.get("clauses"), list):
            raise LLMResegmentError(f"sentence 结构非法：{str(s)[:80]}")
        if not s["clauses"]:
            raise LLMResegmentError("sentence 的 clauses 为空")
        for c in s["clauses"]:
            if not isinstance(c.get("text"), str) or not c["text"].strip():
                raise LLMResegmentError("clause 缺少 text")
    return sentences


# ---------- 分句映射（LLM 文本片段 → 词级时间戳） ----------

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _norm_alnum(text: str) -> str:
    return re.sub(r"[^0-9a-z一-鿿]+", "", text.lower())


def _map_clauses(sent_lines: list[dict[str, Any]], clauses_raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """无词级时间戳时的分句映射：校验分句拼接与原文一致，边界按字符比例插值。

    （有词级时间戳的批次走 _map_sentences_word_stream，支持相邻句共享边界行。）

    Raises:
        LLMResegmentError: 分句拼接与原文不一致。
    """
    text_all = " ".join(l["text"].strip() for l in sent_lines if l["text"].strip())
    joined_raw = " ".join(c["text"].strip() for c in clauses_raw)
    if (
        _norm(joined_raw) != _norm(text_all)
        and _norm_alnum(joined_raw) != _norm_alnum(text_all)
        and not _fuzzy_close(_norm_alnum(joined_raw), _norm_alnum(text_all))
    ):
        raise LLMResegmentError("分句拼接与原文不一致")

    total = max(1, len(_norm_alnum(text_all)))
    span_start = sent_lines[0]["start"]
    span_end = max(l["end"] for l in sent_lines)
    consumed = 0
    out: list[dict[str, Any]] = []
    for c in clauses_raw:
        clen = len(_norm_alnum(c["text"]))
        c_start = span_start + (span_end - span_start) * consumed / total
        consumed += clen
        c_end = span_start + (span_end - span_start) * consumed / total
        out.append({
            "start": round(c_start, 3),
            "end": round(c_end, 3),
            "text": c["text"].strip(),
            "can_split_before": bool(c.get("can_split_before")),
            "reason": str(c.get("reason") or ""),
        })
    return out


FUZZY_RATIO = 0.85  # 词流映射兜底：模型轻微改词（如 honorated→honored）仍接受


def _fuzzy_close(a_alnum: str, b_alnum: str) -> bool:
    """alnum 文本是否「几乎一致」（模型偶发轻微改词，不因此整体降级）。"""
    return difflib.SequenceMatcher(None, a_alnum, b_alnum, autojunk=False).ratio() >= FUZZY_RATIO


def _consume_clause(words: list[dict[str, Any]], wi: int, target: str) -> int | None:
    """从 wi 起按顺序消耗词，覆盖目标分句文本。返回消耗后的词尾索引（不含），无法匹配返回 None。

    精确优先：alnum/规范化文本与目标一致即命中（模型遵守「不改词」时的常态）。
    模糊兜底：模型偶发改词时，取 difflib 局部最优（ratio >= FUZZY_RATIO）作分句边界，
    避免单个词差异导致整批断句降级启发式。
    """
    target_alnum = _norm_alnum(target)
    target_norm = _norm(target)
    acc_alnum = ""
    acc_norm = ""
    best_end: int | None = None
    best_ratio = -1.0
    for j in range(wi, len(words)):
        acc_alnum += _norm_alnum(words[j]["word"])
        acc_norm += _norm(words[j]["word"])
        if acc_alnum == target_alnum or acc_norm == target_norm:
            return j + 1
        ratio = difflib.SequenceMatcher(None, acc_alnum, target_alnum, autojunk=False).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_end = j + 1
        # 已明显越过目标（未精确命中），停止，防止吞掉下一分句
        if len(acc_alnum) >= len(target_alnum) + 6:
            break
    if best_end is not None and best_ratio >= FUZZY_RATIO:
        return best_end
    return None


def _fallback_text(words: list[dict[str, Any]]) -> str:
    """回归原句：用 Whisper 原词重建文本（保留原词自带的标点，不套 AI 标点）。"""
    return " ".join(w["word"].strip() for w in words)


def _map_sentences_word_stream(
    batch: list[dict[str, Any]], sentences_raw: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """词流映射（批内全部行有词级时间戳时）：把 LLM 分句片段按词依次匹配回原文，
    相邻句子共享的边界行在词级精确切开（句边界落词尾）。

    容错（2026-11-14，用户「不应该是回归原句么」）：单个分句映射失败不再整批降级
    启发式，而是就地退回原文——该句用 Whisper 原词重建为整句（带 fallback 标记，
    由调用方如实回执）；尾部未被覆盖的词同样退回原文兜底。只有 LLM 整体不可用 /
    结构非法才抛 LLMResegmentError。
    """
    words: list[dict[str, Any]] = []
    line_ranges: list[tuple[int, int]] = []  # 每行在 words 里的 [起,止)
    for l in batch:
        lw = l.get("words") or []
        line_ranges.append((len(words), len(words) + len(lw)))
        words.extend(lw)

    wi = 0
    out: list[dict[str, Any]] = []
    for s in sentences_raw:
        lines = s.get("lines") or []
        last_line = lines[-1] if lines else (len(line_ranges) - 1)
        if last_line >= len(line_ranges):
            last_line = len(line_ranges) - 1
        # 该句词区间的上界 = 最后一个 line 的末词（共享边界行时可能含邻句词，
        # 但邻句会从 wi 继续，至多损失细拆分句，不影响文本/时间戳正确性）
        fallback_end = line_ranges[last_line][1] if line_ranges else len(words)

        sent_start = wi  # 该句词区间的起点（前一句的终点）
        clauses: list[dict[str, Any]] = []
        degraded = False
        for c in s["clauses"]:
            end = _consume_clause(words, wi, c["text"])
            if end is None:
                degraded = True
                break
            acc = words[wi:end]
            wi = end
            clauses.append({
                "start": acc[0]["start"],
                "end": acc[-1]["end"],
                # 文本用 AI 补好标点/大小写的分句原文（词守恒由上方 alnum 匹配兜底），
                # 不再从 Whisper 原词重建——重建会丢掉 AI 补的标点。
                "text": c["text"].strip(),
                "words": acc,
                "can_split_before": bool(c.get("can_split_before")),
                "reason": str(c.get("reason") or ""),
            })
        if degraded:
            # 回归原句：整句退回原文词（从 sent_start 到句末词），不再细拆分句。
            # 前半段已成功匹配的词也一并退回，避免「已消耗却未输出」的词丢失。
            if fallback_end > sent_start:
                acc = words[sent_start:fallback_end]
                wi = fallback_end
                out.append({
                    "start": acc[0]["start"],
                    "end": acc[-1]["end"],
                    "text": _fallback_text(acc),
                    "words": acc,
                    "fallback": True,
                })
            # fallback_end <= sent_start：该句词已被前句消费（共享边界），跳过
            continue
        out.append({
            "start": clauses[0]["start"],
            "end": clauses[-1]["end"],
            "text": " ".join(c["text"] for c in clauses),
            "words": [w for c in clauses for w in c["words"]],
            "clauses": clauses,
        })

    # 尾部未被任何分句覆盖的词（LLM 漏词）：回归原句兜底，而非整批降级
    if wi < len(words):
        acc = words[wi:]
        wi = len(words)
        out.append({
            "start": acc[0]["start"],
            "end": acc[-1]["end"],
            "text": _fallback_text(acc),
            "words": acc,
            "fallback": True,
        })
    return out


# ---------- 层级分析主流程（LLM 调用，结果缓存） ----------

def llm_analyze(
    lines: list[dict[str, Any]],
    provider: BaseLLMProvider,
    progress_cb: Any | None = None,
    video_id: int = 0,
    produced_by: str | None = None,
) -> list[dict[str, Any]]:
    """层级化意群分析：LLM 输出完整句列表，每句内部标注分句边界与可拆性。

    缓存：按（video_id + 基准轨内容 hash + PROMPT_VERSION）缓存层级分析结果——
    不含等级，改学习等级后重新断句命中缓存零 LLM 调用，本地重新组装即可。
    produced_by：新写缓存时记录生产者标签（如 sider:claude-fable-5.1 / kimi-cli）。

    Returns:
        句子列表：[{"start","end","text","words"?,"clauses":[{...can_split_before...}]}]

    Raises:
        LLMResegmentError: 任何一步失败（调用方降级启发式）。
    """
    if not lines:
        return []
    ordered = sorted(lines, key=lambda x: x["start"])
    n = len(ordered)

    key = _cache_key(video_id, ordered)
    cached, _produced_by = _cache_get(key)
    if cached is not None:
        logger.info("命中断句缓存（%s），跳过 LLM 调用", key)
        return cached

    # 按行数上限 + 提示词字符预算双重切批
    batches: list[tuple[int, int]] = []
    lo = 0
    while lo < n:
        hi = lo
        chars = 0
        while hi < n and hi - lo < BATCH_SIZE:
            line_len = len(ordered[hi]["text"]) + 32
            if chars + line_len > MAX_PROMPT_CHARS and hi > lo:
                break
            chars += line_len
            hi += 1
        batches.append((lo, hi))
        lo = hi

    all_sentences: list[dict[str, Any]] = []
    for lo, hi in batches:
        batch = ordered[lo:hi]
        payload = [
            {"index": i - lo, "start": round(l["start"], 2), "end": round(l["end"], 2),
             "text": l["text"]}
            for i, l in enumerate(batch, start=lo)
        ]
        prompt = render_prompt(
            "resegment",
            lines_json=json.dumps(payload, ensure_ascii=False, indent=1),
            count=len(batch),
            count_minus_one=len(batch) - 1,
        )
        # 单批重试：模型偶发输出嵌套/回退的 lines 区间（组间顺序回退）或非法 JSON，
        # 校验不过则重生成该批（最多 3 次），避免整视频因一批退化启发式。
        for attempt in range(3):
            try:
                resp = provider.chat([LLMMessage(role="user", content=prompt)], json_mode=True)
            except Exception as exc:
                raise LLMResegmentError(f"LLM 调用失败（批次 {lo}~{hi}）：{exc}") from exc
            try:
                sentences = parse_analysis_response(resp.content)
                if all(l.get("words") for l in batch):
                    validate_sentence_groups([s["lines"] for s in sentences], len(batch))
                else:
                    validate_groups([s["lines"] for s in sentences], len(batch))
                break
            except LLMResegmentError as exc:
                if attempt == 2:
                    raise LLMResegmentError(f"断句批次 {lo}~{hi} 校验失败：{exc}") from exc
                logger.warning("断句批次 %d~%d 校验失败（%s），第 %d 次重试", lo, hi, exc, attempt + 1)

        if all(l.get("words") for l in batch):
            # 全部行有词级时间戳：允许相邻句共享边界行，词流映射精确切开
            all_sentences.extend(_map_sentences_word_stream(batch, sentences))
        else:
            # 无词级时间戳：严格分组（不允许共享行），分句边界按字符比例插值
            groups = validate_groups([s["lines"] for s in sentences], len(batch))
            # validate 返回排序后的分组；需保持 sentence↔group 对应，按首行号匹配
            by_first = {g[0]: g for g in groups}
            for s in sentences:
                g_global = [i + lo for i in by_first[s["lines"][0]]]
                sent_lines = [ordered[i] for i in g_global]
                clauses = _map_clauses(sent_lines, s["clauses"])
                sent = {
                    "start": sent_lines[0]["start"],
                    "end": max(p["end"] for p in sent_lines),
                    # 文本用 AI 补好标点的分句拼接（_map_clauses 已校验词守恒），
                    # 不再用原始行文本——原始行文本标点不可靠。
                    "text": " ".join(cl["text"] for cl in clauses if cl["text"]).strip(),
                    "clauses": clauses,
                }
                all_sentences.append(sent)
        if progress_cb:
            progress_cb(hi / n * 100)

    _cache_set(key, all_sentences, produced_by=produced_by)
    logger.info("AI 层级化断句：%d 行 → %d 句（%d 批）", n, len(all_sentences), len(batches))
    return all_sentences


# ---------- 本地组装（按等级，零 LLM 调用） ----------

def _pack_clauses(clauses: list[dict[str, Any]], whole: bool) -> dict[str, Any]:
    """把一组 clause 打包成一个段草稿。"""
    words: list[dict[str, Any]] = []
    for c in clauses:
        words.extend(c.get("words") or [])
    draft: dict[str, Any] = {
        "start": clauses[0]["start"],
        "end": clauses[-1]["end"],
        "text": " ".join(c["text"] for c in clauses if c["text"]).strip(),
        "_whole": whole,
    }
    if words:
        draft["words"] = words
    return draft


def assemble_segments(sentences: list[dict[str, Any]], level: int) -> list[dict[str, Any]]:
    """把层级分析结果按学习等级组装成最终段（纯本地，不调 LLM）。

    规则：
    - 句子时长 ≤ 上限 → 整句一段；
    - 超长句只在 can_split_before=true 的分句边界拆（贪心：积累到下限后
      在允许的边界断；无允许边界则整句保留，调用方记 warning）；
    - 合并/拆分只信 AI 的边界：本地不做任何跨句合并（短句合并交给 AI 在提示词里判断）。
    """
    tmin, tmax = LEVEL_TARGETS.get(level, LEVEL_TARGETS[2])

    drafts: list[dict[str, Any]] = []
    for s in sentences:
        dur = s["end"] - s["start"]
        clauses = s.get("clauses") or []
        if dur <= tmax or len(clauses) <= 1:
            drafts.append({
                "start": s["start"], "end": s["end"], "text": s["text"],
                "_whole": True,
                **({"words": s["words"]} if s.get("words") else {}),
            })
            continue
        cur = [clauses[0]]
        for c in clauses[1:]:
            cur_dur = cur[-1]["end"] - cur[0]["start"]
            new_dur = c["end"] - cur[0]["start"]
            if c.get("can_split_before") and (cur_dur >= tmin or new_dur > tmax):
                drafts.append(_pack_clauses(cur, whole=False))
                cur = [c]
            else:
                cur.append(c)
        drafts.append(_pack_clauses(cur, whole=False))

    # 合并/拆分只留 AI 一个权威：不再做「相邻短完整句」的机械合并——它会把跨段落/跨话题的
    # 两个短句并成一段（AI 已在提示词里负责语义合并，本地只需按等级拆长句）。
    result = []
    for d in sorted(drafts, key=lambda x: x["start"]):
        d = {k: v for k, v in d.items() if k != "_whole"}
        result.append(d)
    return result


def llm_analyze_provenance(
    lines: list[dict[str, Any]],
    provider: BaseLLMProvider,
    progress_cb: Any | None = None,
    video_id: int = 0,
    produced_by: str | None = None,
) -> tuple[list[dict[str, Any]], str | None, bool]:
    """llm_analyze 的溯源版：返回 (analysis, produced_by|None, cache_hit)。

    断句来源诚实化：
    - 缓存未命中：LLM 实际分析，缓存写入 produced_by，标签=当前 provider；
    - 命中新格式缓存：标签=缓存里的真实生产者；
    - 命中老格式缓存（无生产者信息）：标签=None（诚实，不瞎标），调用方记日志提示。
    """
    if not lines:
        return [], produced_by, False
    ordered = sorted(lines, key=lambda x: x["start"])
    key = _cache_key(video_id, ordered)
    cached, cached_by = _cache_get(key)
    if cached is not None:
        logger.info("命中断句缓存（%s），跳过 LLM 调用", key)
        if cached_by is None:
            logger.info("断句缓存（%s）无生产者信息，align_provider 标签保持未标注", key)
        return cached, cached_by, True
    analysis = llm_analyze(lines, provider, progress_cb, video_id, produced_by=produced_by)
    return analysis, produced_by, False
