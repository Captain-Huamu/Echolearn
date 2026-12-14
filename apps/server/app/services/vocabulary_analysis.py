"""词汇分析 + 单词场景（模块 C）：拼写相近本地算（rapidfuzz），意思/关联与造句走 LLM。

结果存 VocabularyBook.analysis_json / scenes_json + analyzed_at（可重跑覆盖）。
"""

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import VocabularyBook, VocabularyWord
from app.services.llm.base import LLMMessage
from app.services.llm.prompt_loader import render_prompt
from app.services.vocabulary_service import word_ids_in_book

logger = logging.getLogger(__name__)

# 拼写相近阈值（rapidfuzz ratio，0~100）
SPELL_SIMILAR_THRESHOLD = 80


def similar_spelling_groups(words: list[str], threshold: int = SPELL_SIMILAR_THRESHOLD) -> list[list[str]]:
    """拼写相近组（本地 rapidfuzz，零 LLM）：两两相似度 ≥ 阈值则并为一组（并查集）。"""
    from rapidfuzz import fuzz

    parent = {w: w for w in words}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(words):
        for b in words[i + 1:]:
            if find(a) != find(b) and fuzz.ratio(a.lower(), b.lower()) >= threshold:
                parent[find(a)] = find(b)

    groups: dict[str, list[str]] = {}
    for w in words:
        groups.setdefault(find(w), []).append(w)
    return [sorted(g) for g in groups.values() if len(g) >= 2]


def _load_json_array_tolerant(content: str) -> list[Any]:
    """解析 LLM 返回的 JSON 数组；整体解析失败时逐元素打捞完整对象。

    Sider 长输出偶发截断或夹带坏行（Expecting ',' delimiter），整数组 json.loads
    会全灭；打捞模式从 '[' 起逐个 raw_decode 顶层对象，坏段跳过一字节再找下个 '{'，
    保住所有完整元素（下游字段校验会再过滤一遍）。
    """
    text = content.strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0:
        raise ValueError(f"响应中未找到 JSON 数组：{text[:80]}")
    if end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass  # 截断/坏行 → 走逐元素打捞
    decoder = json.JSONDecoder()
    out: list[Any] = []
    pos = start + 1
    while True:
        brace = text.find("{", pos)
        if brace < 0:
            break
        try:
            obj, nxt = decoder.raw_decode(text, brace)
        except json.JSONDecodeError:
            pos = brace + 1
            continue
        if isinstance(obj, dict):
            out.append(obj)
        pos = max(nxt, brace + 1)
    if not out:
        raise ValueError(f"响应 JSON 无法解析：{text[:80]}")
    return out


def _parse_groups_json(content: str, valid_words: set[str], require_note: bool = True) -> list[dict[str, Any]]:
    """解析分析输出；词必须来自输入，type 白名单。

    require_note=False（增量模式）：允许并入已有组的组不带 note（原组说明保留）；
    全新组的 note 要求由 _merge_into_old 把关（空 note 的新组丢弃）。
    """
    out = []
    for g in _load_json_array_tolerant(content):
        gtype = g.get("type")
        gwords = [w for w in g.get("words", []) if w in valid_words]
        if gtype in ("similar_meaning", "related") and len(gwords) >= 2:
            if require_note and not g.get("note"):
                continue
            out.append({"type": gtype, "words": gwords, "note": str(g.get("note") or "")})
    return out


def _casefold_set(words: list[str]) -> set[str]:
    return {w.lower() for w in words}


def _chunk_payloads(payloads: list[dict[str, Any]], limit: int = 60000) -> list[list[dict[str, Any]]]:
    """把词表 payload 按紧凑 JSON 字符数分批（DeepSeek 大上下文，一次多喂些词）。"""
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_len = 2
    for p in payloads:
        plen = len(json.dumps(p, ensure_ascii=False, separators=(",", ":"))) + 1
        if cur and cur_len + plen > limit:
            chunks.append(cur)
            cur, cur_len = [], 2
        cur.append(p)
        cur_len += plen
    if cur:
        chunks.append(cur)
    return chunks


def _ensure_group_ids(groups: list[dict[str, Any]], start: int = 1,
                      taken: set[str] | None = None) -> int:
    """补全词组 id（g1、g2…，拼写/LLM 两组数组共享序号空间）；返回下一个可用序号。

    组 id 是「场景造句」「自定义场景指定组」「增量合并定位」的稳定锚点：
    老组 id 永不变化，新增组取下一个**空闲**序号。合并后老组 id 与数组位置不再
    连续，新增组必须跳过其他数组已占用的 id——taken 跨两次调用共享
    （拼写组先取号，LLM 组接续时能看见拼写组占用的号）。
    """
    taken = taken if taken is not None else set()
    n = start
    for g in groups:
        if not g.get("id"):
            while f"g{n}" in taken:
                n += 1
            g["id"] = f"g{n}"
        taken.add(g["id"])
        n += 1
    return n


def _find_group(groups: list[dict[str, Any]], gid: str) -> dict[str, Any] | None:
    return next((g for g in groups if g.get("id") == gid), None)


def _merge_group(old: dict[str, Any], incoming: dict[str, Any]) -> None:
    """把 incoming 的新词并入 old（保序、大小写不敏感去重；note 保留原组说明）。"""
    have = _casefold_set(old["words"])
    for w in incoming["words"]:
        if w.lower() not in have:
            old["words"].append(w)
            have.add(w.lower())


def _merge_into_old(old_groups: list[dict[str, Any]],
                    fresh_groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """增量合并：fresh 组与 old 组（同 type）词集有交集 → 并入；否则作为新组追加。

    并入已有组的 fresh 组 note 丢弃（保留原组说明）；全新组必须带 note，否则丢弃。
    """
    out: list[dict[str, Any]] = [dict(g) for g in old_groups]
    for fg in fresh_groups:
        fset = _casefold_set(fg["words"])
        target = next(
            (og for og in out
             if og.get("type") == fg.get("type") and _casefold_set(og["words"]) & fset),
            None,
        )
        if target is not None:
            _merge_group(target, fg)
        elif fg.get("note"):
            out.append(dict(fg))
    return out


def _parse_scenes_json(content: str, valid_words: set[str],
                       chunk_groups: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """解析场景输出；目标词必须来自输入；kind ∈ sentence/passage（缺省按 sentence）。

    chunk_groups 给定时为每条场景附 group_id（来源组锚点）：取与场景词集交集最大的
    输入组；无交集（跨块合并段落）不标。前端按 group_id 显示来源标签。
    """
    out = []
    for s in _load_json_array_tolerant(content):
        swords = [w for w in s.get("words", []) if w in valid_words]
        if swords and s.get("sentence_en") and s.get("sentence_zh") and s.get("tip"):
            item: dict[str, Any] = {
                "kind": s.get("kind") if s.get("kind") in ("sentence", "passage") else "sentence",
                "words": swords,
                "sentence_en": str(s["sentence_en"]),
                "sentence_zh": str(s["sentence_zh"]),
                "tip": str(s["tip"]),
            }
            _word_analysis = _extract_word_analysis(s.get("word_analysis"), swords)
            if _word_analysis:
                item["word_analysis"] = _word_analysis
            if chunk_groups:
                sset = _casefold_set(swords)
                best, best_n = None, 0
                for g in chunk_groups:
                    n = len(sset & _casefold_set(g["words"]))
                    if n > best_n:
                        best, best_n = g.get("id"), n
                if best:
                    item["group_id"] = best
            out.append(item)
    return out


def _favorited_group_ids(book) -> set[str]:
    """收藏的自定义场景涉及的组 id 集合（未来生成新场景时避开）。"""
    if not getattr(book, "favorite_scenes_json", None):
        return set()
    try:
        favorites = json.loads(book.favorite_scenes_json)
    except (json.JSONDecodeError, TypeError):
        return set()
    gids: set[str] = set()
    for f in favorites:
        if not isinstance(f, dict):
            continue
        gids.update(f.get("group_ids") or [])
        if f.get("group_id"):
            gids.add(f["group_id"])
    return gids


def _extract_word_analysis(raw: Any, swords: list[str]) -> dict[str, str]:
    """提取逐词场景解析（word_analysis）：键对齐 words 里的目标词，只保留非空字符串值。"""
    if not isinstance(raw, dict):
        return {}
    by_lower = {w.lower(): w for w in swords}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if isinstance(v, str) and v.strip():
            match = by_lower.get(str(k).lower())
            if match:
                out[match] = v.strip()
    return out


def _parse_phrases(raw: Any) -> list[dict[str, str]]:
    """提取场景里引入的词组/固定搭配（phrases）：[{"phrase","meaning","related"}]。"""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for p in raw:
        if not isinstance(p, dict):
            continue
        phrase = str(p.get("phrase") or "").strip()
        if not phrase:
            continue
        out.append({
            "phrase": phrase,
            "meaning": str(p.get("meaning") or "").strip(),
            "related": str(p.get("related") or "").strip(),
        })
    return out


def _fill_word_analysis(scene: dict[str, Any], provider: Any) -> dict[str, str]:
    """给缺 word_analysis 的场景做一次聚焦补问（LLM 偶发漏输出该字段）。"""
    from app.services.llm.base import LLMMessage
    from app.services.llm.prompt_loader import render_prompt

    words = scene.get("words") or []
    if not words:
        return {}
    prompt = render_prompt(
        "word_scene_analysis",
        words_json=json.dumps(words, ensure_ascii=False),
        sentence_en=scene.get("sentence_en") or "",
        sentence_zh=scene.get("sentence_zh") or "",
    )
    resp = provider.chat([LLMMessage(role="user", content=prompt)], 0.3, True)
    text = (resp.content or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0:
        return {}
    data: Any = None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        pos = start + 1
        while pos <= end:
            try:
                obj, _pos = decoder.raw_decode(text, pos)
            except json.JSONDecodeError:
                pos += 1
                continue
            if isinstance(obj, dict):
                data = obj
                break
    if not isinstance(data, dict):
        return {}
    return _extract_word_analysis(data.get("word_analysis"), words)


async def run_book_analysis(book_id: int, task, threshold: int = SPELL_SIMILAR_THRESHOLD,
                             incremental: bool = False) -> None:
    """词汇分析（后台任务）：拼写相近本地算 + LLM 意思/关联组，写回本子。

    incremental=True（增量，导入新词后）：老组原样保留（id 稳定、不重排不打乱），
    只把新词并入已有组或追加新组；无新词时零 LLM 调用直接完成。
    """
    import asyncio

    from app.models.database import SessionLocal
    from app.tasks.manager import task_manager

    db = SessionLocal()
    try:
        book = db.get(VocabularyBook, book_id)
        if book is None:
            raise RuntimeError(f"本子不存在：{book_id}")
        ids = word_ids_in_book(db, book_id)
        words = db.scalars(select(VocabularyWord).where(VocabularyWord.id.in_(ids))).all() if ids else []
        if len(words) < 2:
            raise RuntimeError("本子词条少于 2 个，无法分析")

        await task_manager.append_log(task, f"本子《{book.name}》共 {len(words)} 词")

        # 存量分析（增量合并基座；顺带补全组 id 以便稳定锚点）
        old_spelling: list[dict[str, Any]] = []
        old_llm: list[dict[str, Any]] = []
        if book.analysis_json:
            try:
                old = json.loads(book.analysis_json)
                old_spelling = [dict(g) for g in (old.get("spelling") or [])]
                old_llm = [dict(g) for g in (old.get("llm") or [])]
            except json.JSONDecodeError:
                old = None
        taken = {g["id"] for arr in (old_spelling, old_llm) for g in arr if g.get("id")}
        _ensure_group_ids(old_spelling, 1, taken)
        _ensure_group_ids(old_llm, len(old_spelling) + 1, taken)
        old_all = old_spelling + old_llm
        old_words: set[str] = set()
        for g in old_all:
            old_words |= _casefold_set(g["words"])

        word_list = [w.word for w in words]
        new_words = [w for w in word_list if w.lower() not in old_words]

        if incremental and not new_words:
            # 无新词：保持现状（id 补全后写回一次），不重算不调 LLM
            book.analysis_json = json.dumps(
                {"spelling": old_spelling, "llm": old_llm}, ensure_ascii=False
            )
            db.commit()
            await task_manager.update_progress(task, 100.0, "无新词，分析保持（增量模式）")
            await task_manager.append_log(task, "无新词，分析保持不变（增量模式）")
            return

        # 1. 拼写相近（本地 rapidfuzz，零 LLM）
        if incremental:
            # 全量重算分组，只保留含新词的组；老组原样保留（避免并查集阈值效应重组打乱）
            fresh_spelling = [
                g for g in similar_spelling_groups(word_list, threshold)
                if any(w.lower() not in old_words for w in g)
            ]
            spelling_groups = _merge_into_old(
                old_spelling,
                [{"type": "similar_spelling", "words": g, "note": "拼写相近（本地算法）"}
                 for g in fresh_spelling],
            )
        else:
            spelling_groups = [
                {"type": "similar_spelling", "words": g, "note": "拼写相近（本地算法）"}
                for g in similar_spelling_groups(word_list, threshold)
            ]
        await task_manager.append_log(task, f"拼写相近组（本地）：{len(spelling_groups)} 组")

        # 2. 意思相近 + 关联（LLM）
        from app.services.llm.factory import create_default_provider

        provider = create_default_provider()
        # 紧凑 JSON（无缩进 + 空释义省略字段）：indent=1 全量释义时 556 词 prompt
        # 约 50KB，超 Sider 5 万字符上限；省略空释义后约 14KB，kimi-cli 命令行也装得下
        payload = [
            {"word": w.word, **({"meaning": w.meaning} if w.meaning else {})}
            for w in words
        ]
        if incremental:
            new_payload = [
                {"word": w.word, **({"meaning": w.meaning} if w.meaning else {})}
                for w in words if w.word.lower() not in old_words
            ]
            # 增量提示词 = 已有组 + 新词：历史 Sider 603 约 2 万字符上限，组数一多
            # 就装不下新词；现 DeepSeek 大上下文，总预算提到 ~59K。组去 note
            # （note 只作归组背景，合并定位靠词集+id，老组 note 本地原样保留）。
            old_compact = [
                {k: v for k, v in g.items() if k != "note"} for g in old_all
            ]
            groups_json = json.dumps(old_compact, ensure_ascii=False,
                                     separators=(",", ":"))
            chunk_limit = max(600, 58000 - len(groups_json))
            new_chunks = _chunk_payloads(new_payload, chunk_limit)
            if len(new_chunks) > 1:
                await task_manager.append_log(
                    task, f"新词分 {len(new_chunks)} 批做增量分析"
                )
            parsed_llm: list[dict[str, Any]] = []
            for chunk in new_chunks:
                prompt = render_prompt(
                    "word_analysis_incremental",
                    groups_json=groups_json,
                    new_words_json=json.dumps(chunk, ensure_ascii=False,
                                              separators=(",", ":")),
                )
                await task_manager.append_log(
                    task, f"增量分析提示词 {len(prompt)} 字符"
                )
                resp = await asyncio.to_thread(
                    provider.chat, [LLMMessage(role="user", content=prompt)], 0.3, True
                )
                parsed_llm.extend(
                    _parse_groups_json(resp.content, {w.word for w in words},
                                       require_note=False)
                )
            llm_groups = _merge_into_old(old_llm, parsed_llm)
        else:
            # 全量分析同样受 Sider code=603（~2.5 万字符）约束：payload 超限分批
            payload_chunks = _chunk_payloads(payload, 60000)
            if len(payload_chunks) > 1:
                await task_manager.append_log(
                    task, f"词表分 {len(payload_chunks)} 批做分析"
                )
            parsed_llm = []
            for pchunk in payload_chunks:
                prompt = render_prompt("word_analysis",
                                       words_json=json.dumps(pchunk, ensure_ascii=False,
                                                             separators=(",", ":")),
                                       count=len(pchunk))
                resp = await asyncio.to_thread(
                    provider.chat, [LLMMessage(role="user", content=prompt)], 0.3, True
                )
                parsed_llm.extend(
                    _parse_groups_json(resp.content, {w.word for w in words})
                )
            llm_groups = parsed_llm
        await task_manager.append_log(task, f"LLM 意思/关联组：{len(llm_groups)} 组")

        # 组 id 稳定：拼写组先编号，LLM 组接续；taken 预登记两数组已有 id 防重复
        # （合并后老组 id 与位置不连续，新组必须跳过已占用的号）
        taken = {g["id"] for arr in (spelling_groups, llm_groups) for g in arr
                 if g.get("id")}
        _ensure_group_ids(spelling_groups, 1, taken)
        _ensure_group_ids(llm_groups, len(spelling_groups) + 1, taken)

        result = {
            "spelling": spelling_groups,
            "llm": llm_groups,
        }
        book.analysis_json = json.dumps(result, ensure_ascii=False)
        book.analyzed_at = datetime.now()
        db.commit()
        await task_manager.update_progress(task, 100.0, "分析完成")
        await task_manager.append_log(
            task, f"分析完成：拼写相近 {len(spelling_groups)} 组 + 意思/关联 {len(llm_groups)} 组"
        )
    finally:
        db.close()


async def run_book_scenes(book_id: int, task, only_groups: list[str] | None = None,
                           incremental: bool = False) -> None:
    """单词场景（后台任务）：基于分析结果造句，写回 scenes_json。

    only_groups：只为指定组 id 生成（分析页单组「场景造句」），追加到已有场景。
    incremental：只为含新词（未出现在已有场景中）的组生成，追加到已有场景
    （新词导入后的增量更新，不打乱既有场景）；两者都是追加，整本重生成才是覆盖。
    """
    import asyncio

    from app.models.database import SessionLocal
    from app.tasks.manager import task_manager

    db = SessionLocal()
    try:
        book = db.get(VocabularyBook, book_id)
        if book is None:
            raise RuntimeError(f"本子不存在：{book_id}")
        if not book.analysis_json:
            raise RuntimeError("请先执行「词汇分析」再生成场景")
        analysis = json.loads(book.analysis_json)
        groups = (analysis.get("spelling") or []) + (analysis.get("llm") or [])
        _ensure_group_ids(groups, 1)
        if not groups:
            raise RuntimeError("分析结果没有可用词组（先重跑词汇分析）")

        # 已有场景（追加模式的基底）
        existing: list[dict[str, Any]] = []
        if book.scenes_json:
            try:
                existing = json.loads(book.scenes_json)
            except json.JSONDecodeError:
                existing = []

        # 目标组筛选
        if only_groups:
            target = [g for g in groups if g.get("id") in only_groups]
            if not target:
                raise RuntimeError(f"未找到指定词组：{only_groups}（组 id 已随分析结果变化？）")
        elif incremental:
            covered: set[str] = set()
            for s in existing:
                covered |= _casefold_set(s.get("words") or [])
            target = [g for g in groups
                      if any(w.lower() not in covered for w in g.get("words") or [])]
        else:
            target = groups
        # 收藏组锁定：收藏的自定义场景涉及的组不再生成新的单词场景
        favorited_gids = _favorited_group_ids(book)
        if favorited_gids:
            locked = [g for g in target if g.get("id") in favorited_gids]
            if locked:
                target = [g for g in target if g.get("id") not in favorited_gids]
                await task_manager.append_log(
                    task, f"收藏组已锁定，跳过 {len(locked)} 组：{', '.join(g.get('id') for g in locked)}"
                )
        if not target:
            await task_manager.update_progress(task, 100.0, "没有需要生成场景的组")
            await task_manager.append_log(task, "没有需要生成场景的组（场景已是最新）")
            return

        valid_words = set()
        ids = word_ids_in_book(db, book_id)
        if ids:
            valid_words = set(db.scalars(
                select(VocabularyWord.word).where(VocabularyWord.id.in_(ids))
            ).all())

        from app.services.llm.factory import create_default_provider

        provider = create_default_provider()
        await task_manager.update_progress(task, 5.0, f"准备生成 {len(target)} 组词的场景")
        # 分块：词组多时整包 prompt 会超 Sider 5 万字符 / kimi-cli 3 万字符命令行上限，
        # 且单块输出过长会被截断 → 每块紧凑 JSON ≤ 1.2 万字符（输入输出都留足余量）。
        chunks: list[list[dict[str, Any]]] = []
        cur: list[dict[str, Any]] = []
        cur_len = 2
        for g in target:
            glen = len(json.dumps(g, ensure_ascii=False, separators=(",", ":"))) + 1
            if cur and cur_len + glen > 60000:
                chunks.append(cur)
                cur, cur_len = [], 2
            cur.append(g)
            cur_len += glen
        if cur:
            chunks.append(cur)
        if len(chunks) > 1:
            await task_manager.append_log(task, f"词组分 {len(chunks)} 块生成场景")

        new_scenes: list[dict[str, Any]] = []
        for idx, chunk in enumerate(chunks, 1):
            await task_manager.update_progress(
                task,
                10.0 + (idx - 1) / len(chunks) * 70.0,
                f"生成场景块 {idx}/{len(chunks)}",
            )
            prompt = render_prompt("word_scenes",
                                   groups_json=json.dumps(chunk, ensure_ascii=False,
                                                          separators=(",", ":")))
            resp = await asyncio.to_thread(
                provider.chat, [LLMMessage(role="user", content=prompt)], 0.3, True
            )
            new_scenes.extend(_parse_scenes_json(resp.content, valid_words, chunk))
            await task_manager.update_progress(
                task, 10.0 + idx / len(chunks) * 70.0, f"完成场景块 {idx}/{len(chunks)}"
            )

        # 补齐 word_analysis：LLM 偶发漏输出该字段，对缺失的做一次聚焦补问
        for s in new_scenes:
            if not s.get("word_analysis"):
                try:
                    s["word_analysis"] = await asyncio.to_thread(_fill_word_analysis, s, provider)
                except Exception as exc:
                    logger.warning("word_analysis 补齐失败（%s）：%s", s.get("words"), exc)

        # 追加模式幂等：与已有场景词集相同的跳过（同组词重复造句不堆积）。
        # 只按词集（大小写不敏感）去重——同一组词出现在「拼写组」和「意思组」两个组
        # 里时，两句不同英文会各生成一条近乎重复的场景，必须并成一条。
        seen = {
            frozenset(_casefold_set(s.get("words") or []))
            for s in existing
        }
        appended = []
        for s in new_scenes:
            key = frozenset(_casefold_set(s["words"]))
            if key in seen:
                continue
            seen.add(key)
            appended.append(s)

        await task_manager.update_progress(task, 90.0, "写回场景结果")
        if only_groups or incremental:
            scenes = existing + appended
        else:
            # 全量重生成：保留收藏组的既有单词场景（收藏组不再生成新的）
            preserved = [s for s in existing if favorited_gids and s.get("group_id") in favorited_gids]
            scenes = appended + preserved
        book.scenes_json = json.dumps(scenes, ensure_ascii=False)
        db.commit()
        await task_manager.update_progress(task, 100.0, "场景生成完成")
        await task_manager.append_log(
            task, f"场景生成完成：新增 {len(appended)} 条（累计 {len(scenes)} 条）"
        )
    finally:
        db.close()


# ---------- 自定义场景（模块 3c） ----------

# 组数上限：DeepSeek v4-pro 上下文充足，聚合场景可容纳更多组（组多时提示词会要求
# 写成更长/多段短文）；仍保留上限避免单场景篇幅彻底失控
CUSTOM_MAX_GROUPS = 60
CUSTOM_MIN_GROUPS = 1
CUSTOM_GROUP_TYPES = ("similar_spelling", "similar_meaning", "related")


def _validate_custom_ratios(ratios: dict[str, int]) -> dict[str, int]:
    """校验期望组类型配比：键白名单、0~100 整数、合计 100。返回规整后的 ratios。"""
    if not ratios:
        raise ValueError("必须提供组类型配比（ratios）")
    for key, value in ratios.items():
        if key not in CUSTOM_GROUP_TYPES:
            raise ValueError(f"未知组类型：{key}（可选 {CUSTOM_GROUP_TYPES}）")
        if not isinstance(value, int) or not 0 <= value <= 100:
            raise ValueError(f"配比必须是 0~100 的整数：{key}={value}")
    if sum(ratios.values()) != 100:
        raise ValueError(f"组类型配比合计必须等于 100：当前 {sum(ratios.values())}")
    return {k: ratios.get(k, 0) for k in CUSTOM_GROUP_TYPES}


def _select_custom_groups(
    groups: list[dict[str, Any]],
    group_count: int,
    ratios: dict[str, int],
    required_group_ids: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按 必含组 + 配比贪心 从分析组里选出 group_count 个组。

    必含组优先占槽（不存在则报错）；剩余槽位逐槽选「距配比差距最大」的类型，
    该类型下按组序取第一个未选组；类型无余组时取任意未选组。返回（选中组, 选择说明）。
    """
    ratios = _validate_custom_ratios(ratios)
    if not CUSTOM_MIN_GROUPS <= group_count <= CUSTOM_MAX_GROUPS:
        raise ValueError(
            f"组数必须在 {CUSTOM_MIN_GROUPS}~{CUSTOM_MAX_GROUPS} 之间：{group_count}"
        )
    by_id = {g.get("id"): g for g in groups if g.get("id")}
    missing = [i for i in required_group_ids if i not in by_id]
    if missing:
        raise ValueError(f"必含组不存在：{missing}（组 id 已随分析结果变化？）")

    selected: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    def take(g: dict[str, Any]) -> None:
        selected.append(g)
        used_ids.add(g["id"])

    for rid in required_group_ids:
        if rid not in used_ids:
            take(by_id[rid])
    if len(selected) > group_count:
        raise ValueError(
            f"必含组（{len(required_group_ids)} 个）超过组数上限 {group_count}"
        )

    type_of = {t: [g for g in groups if g.get("id") and g["id"] not in used_ids
                   and g.get("type") == t] for t in CUSTOM_GROUP_TYPES}
    leftovers = [g for g in groups if g.get("id") and g["id"] not in used_ids]

    while len(selected) < group_count and leftovers:
        # 各类型当前占比 vs 目标占比：选欠账最多的类型
        def deficit(t: str) -> float:
            have = sum(1 for g in selected if g.get("type") == t)
            return ratios[t] / 100.0 * group_count - have

        order = sorted(CUSTOM_GROUP_TYPES, key=deficit, reverse=True)
        picked = next((type_of[t][0] for t in order if type_of[t]), None)
        if picked is None:
            picked = leftovers[0]
        take(picked)
        type_of = {t: [g for g in type_of[t] if g["id"] != picked["id"]]
                   for t in CUSTOM_GROUP_TYPES}
        leftovers = [g for g in leftovers if g["id"] != picked["id"]]

    picked_counts = {t: sum(1 for g in selected if g.get("type") == t)
                     for t in CUSTOM_GROUP_TYPES}
    return selected, {
        "group_count": group_count,
        "ratios": ratios,
        "required_group_ids": [i for i in required_group_ids if i in used_ids],
        "group_ids": [g["id"] for g in selected],
        "picked_counts": picked_counts,
    }


def _parse_custom_scene(content: str, valid_words: set[str],
                        selected_groups: list[dict[str, Any]]) -> dict[str, Any] | None:
    """解析聚合场景（一个场景容纳多个选中组）。质量把关：

    目标词必须在本子词表且属于选中组词集（组外词/幻觉词剔除）；
    group_ids 由本地按词集交集计算，不采信 LLM 声明。不合格返回 None。
    """
    pool: dict[str, str] = {}  # word(lower) → group id（一词多组取先见）
    for g in selected_groups:
        for w in g["words"]:
            pool.setdefault(w.lower(), g.get("id", ""))
    text = content.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0:
        return None
    raw: Any = None
    try:
        raw = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        pass  # 截断/坏段 → 逐字符打捞首个完整对象
    if not isinstance(raw, dict):
        decoder = json.JSONDecoder()
        pos = start + 1
        while pos <= end:
            try:
                obj, pos = decoder.raw_decode(text, pos)
            except json.JSONDecodeError:
                pos += 1
                continue
            if isinstance(obj, dict):
                raw = obj
                break
            if isinstance(obj, list) and obj:
                raw = obj[0]
                break
    if not isinstance(raw, dict):
        return None
    swords = [w for w in raw.get("words", [])
              if w in valid_words and w.lower() in pool]
    if not (swords and raw.get("sentence_en")
            and raw.get("sentence_zh") and raw.get("tip")):
        return None
    covered = sorted({pool[w.lower()] for w in swords if pool.get(w.lower())})
    result: dict[str, Any] = {
        "kind": raw.get("kind") if raw.get("kind") in ("sentence", "passage")
                else "passage",
        "words": swords,
        "sentence_en": str(raw["sentence_en"]),
        "sentence_zh": str(raw["sentence_zh"]),
        "tip": str(raw["tip"]),
        "group_ids": covered,
    }
    _word_analysis = _extract_word_analysis(raw.get("word_analysis"), swords)
    if _word_analysis:
        result["word_analysis"] = _word_analysis
    phrases = _parse_phrases(raw.get("phrases"))
    if phrases:
        result["phrases"] = phrases
    return result


async def run_book_custom_scenes(
    book_id: int,
    task,
    group_count: int,
    ratios: dict[str, int],
    required_group_ids: list[str] | None = None,
    phrase_count: int = 0,
) -> None:
    """自定义场景（后台任务）：选组（必含+配比贪心）→ 一个聚合场景容纳全部选中组
    → 写回 custom_scenes_json。

    与全量 scenes_json 分存，互不覆盖；重跑覆盖上次自定义结果。
    输出质量把关：词必须在本子词表且属于选中组、覆盖组由词集交集本地计算（不采信
    LLM）、未覆盖组与必含组缺口如实记日志并写进 coverage。
    """
    import asyncio

    from app.models.database import SessionLocal
    from app.tasks.manager import task_manager

    required_group_ids = list(required_group_ids or [])
    db = SessionLocal()
    try:
        book = db.get(VocabularyBook, book_id)
        if book is None:
            raise RuntimeError(f"本子不存在：{book_id}")
        if not book.analysis_json:
            raise RuntimeError("请先执行「词汇分析」再生成自定义场景")
        analysis = json.loads(book.analysis_json)
        groups = (analysis.get("spelling") or []) + (analysis.get("llm") or [])
        _ensure_group_ids(groups, 1)
        if not groups:
            raise RuntimeError("分析结果没有可用词组（先重跑词汇分析）")

        # 收藏组锁定：收藏的自定义场景涉及的组不再进入新的自定义场景
        favorited_gids = _favorited_group_ids(book)
        if favorited_gids:
            locked = [g for g in groups if g.get("id") in favorited_gids]
            groups = [g for g in groups if g.get("id") not in favorited_gids]
            required_group_ids = [i for i in required_group_ids if i not in favorited_gids]
            if locked:
                await task_manager.append_log(
                    task, f"收藏组已锁定，从剩余 {len(groups)} 组选组（跳过 {', '.join(g.get('id') for g in locked)}）"
                )
            if not groups:
                raise RuntimeError("所有组都已被收藏，无法生成新的自定义场景")

        selected, config = _select_custom_groups(
            groups, group_count, ratios, required_group_ids
        )
        if len(selected) < CUSTOM_MIN_GROUPS:
            raise RuntimeError("没有可用的组")

        valid_words = set()
        ids = word_ids_in_book(db, book_id)
        if ids:
            valid_words = set(db.scalars(
                select(VocabularyWord.word).where(VocabularyWord.id.in_(ids))
            ).all())

        from app.services.llm.factory import create_default_provider

        provider = create_default_provider()
        await task_manager.append_log(
            task,
            "自定义场景选组："
            + "、".join(
                f"{t} {config['picked_counts'][t]}/{config['ratios'][t]}%"
                for t in CUSTOM_GROUP_TYPES
                if config["picked_counts"][t]
            ),
        )
        # 聚合成景：一次调用、一个场景容纳全部选中组（比「每组一景」少得多，
        # 这是自定义场景的设计初衷）。20 组紧凑 JSON ≈ 2.2K，远低于 Sider 603 上限。
        await task_manager.update_progress(task, 10.0, "生成聚合场景")
        prompt = render_prompt(
            "custom_scenes",
            groups_json=json.dumps(selected, ensure_ascii=False,
                                    separators=(",", ":")),
            required_ids_json=json.dumps(config["required_group_ids"],
                                         ensure_ascii=False),
            phrase_count=phrase_count,
        )
        resp = await asyncio.to_thread(
            provider.chat, [LLMMessage(role="user", content=prompt)], 0.3, True
        )
        scene = _parse_custom_scene(resp.content, valid_words, selected)
        if scene is not None and not scene.get("word_analysis"):
            try:
                scene["word_analysis"] = await asyncio.to_thread(_fill_word_analysis, scene, provider)
            except Exception as exc:
                logger.warning("自定义场景 word_analysis 补齐失败：%s", exc)

        covered_ids = set(scene.get("group_ids", [])) if scene else set()
        uncovered_all = [g["id"] for g in selected if g["id"] not in covered_ids]
        uncovered_required = [i for i in config["required_group_ids"]
                              if i not in covered_ids]
        if scene is None:
            await task_manager.append_log(
                task, "LLM 输出未通过校验（无合格聚合场景）"
            )
        if uncovered_all:
            await task_manager.append_log(
                task, f"未覆盖组（LLM 未用其词，如实记录）：{uncovered_all}"
            )
        if uncovered_required:
            await task_manager.append_log(
                task, f"警告：必含组未覆盖：{uncovered_required}（LLM 输出不合格）"
            )

        payload = {
            "config": config,
            "scene": scene,
            "coverage": {
                "covered_group_ids": sorted(covered_ids),
                "uncovered_group_ids": uncovered_all,
                "required_uncovered": uncovered_required,
            },
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
        book.custom_scenes_json = json.dumps(payload, ensure_ascii=False)
        db.commit()
        await task_manager.update_progress(task, 100.0, "自定义场景生成完成")
        await task_manager.append_log(
            task, f"自定义场景完成：聚合场景 1 条，覆盖 "
                  f"{len(covered_ids)}/{len(selected)} 组，必含组覆盖 "
                  f"{len(config['required_group_ids']) - len(uncovered_required)}"
                  f"/{len(config['required_group_ids'])}"
        )
    finally:
        db.close()
