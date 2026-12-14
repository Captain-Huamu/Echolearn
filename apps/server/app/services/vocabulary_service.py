"""生词本业务逻辑：列表/搜索/标签/删除/导出/LLM 释义（缓存）。"""

import csv
import io
import json
import logging
import re
import threading
from typing import Any

# 查词 in-flight 去重（问题 1）：同词已有请求在飞 → 等待并复用，不并发烧钱
_LOOKUP_IN_FLIGHT: dict[str, threading.Event] = {}
_LOOKUP_IN_FLIGHT_LOCK = threading.Lock()

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.paths import DATA_DIR
from app.models import ReviewCard, Segment, SegmentText, SubtitleTrack, Video, VocabularyWord

logger = logging.getLogger(__name__)


def derive_mastery(card: ReviewCard | None) -> str:
    """由 SM-2 状态推导掌握程度。"""
    if card is None:
        return "新词"
    if card.repetitions >= 3 or card.interval >= 21:
        return "熟练"
    if card.repetitions >= 1:
        return "学习中"
    return "新词"


def word_to_dict(
    db: Session, word: VocabularyWord, book_names: list[str] | None = None
) -> dict[str, Any]:
    """序列化生词条目（含掌握程度、多义项、所属本子与出处信息）。"""
    card = db.scalar(select(ReviewCard).where(ReviewCard.word_id == word.id))
    context = ""
    context_video_id = None
    context_video_title = None
    context_segment_index = None
    if word.context_segment_id is not None:
        seg = db.get(Segment, word.context_segment_id)
        if seg is not None:
            context_segment_index = seg.index
            context_video_id = seg.video_id
            video = db.get(Video, seg.video_id)
            context_video_title = video.title if video else None
        row = db.execute(
            select(SubtitleTrack.kind, SegmentText.text)
            .join(SegmentText, SegmentText.track_id == SubtitleTrack.id)
            .where(SegmentText.segment_id == word.context_segment_id)
        ).all()
        # 例句优先英文原字幕，其次任一轨
        priority = ["en_original", "en_asr", "en_ai_translate", "zh_original"]
        text_map = dict(row)
        for kind in priority:
            if kind in text_map:
                context = text_map[kind]
                break
        else:
            context = next(iter(text_map.values()), "")
    meanings: list[dict[str, str]] = []
    if word.meanings_json:
        try:
            meanings = json.loads(word.meanings_json)
        except json.JSONDecodeError:
            meanings = []
    return {
        "id": word.id,
        "word": word.word,
        "phonetic": word.phonetic,
        "meaning": word.meaning,
        "meanings": meanings,
        "tags": [t for t in word.tags.split(",") if t],
        "book_names": book_names or [],
        "context": context,
        "context_segment_id": word.context_segment_id,
        "context_video_id": context_video_id,
        "context_video_title": context_video_title,
        "context_segment_index": context_segment_index,
        "mastery": derive_mastery(card),
        "source": word.source,
        "created_at": word.created_at.isoformat() if word.created_at else None,
    }


def list_words(db: Session, q: str = "", tag: str = "") -> list[dict[str, Any]]:
    """生词列表（搜索词根 + 标签过滤，按创建时间倒序）。"""
    words = db.scalars(select(VocabularyWord).order_by(VocabularyWord.created_at.desc())).all()
    from app.models import VocabularyBook, VocabularyBookWord

    book_map: dict[int, list[str]] = {}
    for word_id, book_name in db.execute(
        select(VocabularyBookWord.word_id, VocabularyBook.name)
        .join(VocabularyBook, VocabularyBook.id == VocabularyBookWord.book_id)
    ):
        book_map.setdefault(word_id, []).append(book_name)
    result = []
    for w in words:
        if q and q.lower() not in w.word.lower():
            continue
        if tag and tag not in [t for t in w.tags.split(",") if t]:
            continue
        result.append(word_to_dict(db, w, book_map.get(w.id, [])))
    return result


# ---------- 导出 ----------

def export_csv(words: list[dict[str, Any]]) -> str:
    """导出 CSV（UTF-8 BOM，Excel 兼容）。"""
    buf = io.StringIO()
    buf.write("﻿")
    writer = csv.writer(buf)
    writer.writerow(["word", "phonetic", "meaning", "tags", "mastery", "context"])
    for w in words:
        writer.writerow([
            w["word"], w["phonetic"] or "", w["meaning"] or "",
            ",".join(w["tags"]), w["mastery"], w["context"],
        ])
    return buf.getvalue()


def export_anki(words: list[dict[str, Any]]) -> str:
    """导出 Anki 制表符 txt（正面：单词+例句；背面：音标+释义+标签）。"""
    lines = []
    for w in words:
        front = f"{w['word']}<br><i>{w['context']}</i>" if w["context"] else w["word"]
        back = f"{w['phonetic'] or ''} {w['meaning'] or ''}".strip()
        tags = " ".join(w["tags"])
        lines.append(f"{front}\t{back}\t{tags}")
    return "\n".join(lines) + "\n"


def write_export(db: Session, fmt: str) -> tuple[str, str]:
    """生成导出文件到 data/exports/，返回 (文件路径, 文件名)。"""
    words = list_words(db)
    exports_dir = DATA_DIR / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        path = exports_dir / "vocabulary.csv"
        path.write_text(export_csv(words), encoding="utf-8")
    elif fmt == "anki":
        path = exports_dir / "vocabulary_anki.txt"
        path.write_text(export_anki(words), encoding="utf-8")
    else:
        raise RuntimeError(f"不支持的导出格式：{fmt}（支持 csv/anki）")
    logger.info("生词本导出：%s（%d 词）", path, len(words))
    return str(path), path.name


# ---------- LLM 释义（缓存到 word 行） ----------

def _acquire_lookup(word: str) -> tuple[bool, threading.Event]:
    """同词 in-flight 去重：返回 (是否首个发起者, 事件)。非首个等待事件后重读缓存。"""
    with _LOOKUP_IN_FLIGHT_LOCK:
        ev = _LOOKUP_IN_FLIGHT.get(word)
        if ev is None:
            ev = threading.Event()
            _LOOKUP_IN_FLIGHT[word] = ev
            return True, ev
        return False, ev


def _release_lookup(word: str) -> None:
    with _LOOKUP_IN_FLIGHT_LOCK:
        _LOOKUP_IN_FLIGHT.pop(word, None)


def lookup_word(db: Session, word: str, context_segment_id: int | None = None,
                bulk: bool = False) -> dict[str, Any]:
    """查词：先查生词本缓存，未命中则调 LLM 生成音标+释义并缓存。

    LLM 未配置时抛出带提示的异常（不静默失败）。
    同一单词已有请求在飞 → 等待其完成并复用缓存（in-flight 去重，不并发烧钱）。
    """
    word = word.strip().lower()
    if not word:
        raise RuntimeError("单词为空")

    owner, ev = _acquire_lookup(word)
    if not owner:
        ev.wait(timeout=150)
        _release_lookup(word)
        # 首个请求应已写缓存；没等到（失败/超时）则明确报错让前端可重试
        entry = db.scalar(select(VocabularyWord).where(VocabularyWord.word == word))
        if entry and entry.meaning:
            return {
                "word": word, "phonetic": entry.phonetic, "meaning": entry.meaning,
                "meanings": json.loads(entry.meanings_json) if entry.meanings_json else [],
                "cached": True, "in_vocabulary": True, "word_id": entry.id,
            }
        raise RuntimeError("查词请求并发冲突（另一个请求未完成），请重试")

    try:
        return _lookup_word_inner(db, word, context_segment_id, bulk)
    finally:
        _release_lookup(word)
        ev.set()


def _lookup_word_inner(db: Session, word: str, context_segment_id: int | None = None,
                       bulk: bool = False) -> dict[str, Any]:

    # 缓存命中（生词本中已有该词且有释义；多义项一并返回）
    entry = db.scalar(select(VocabularyWord).where(VocabularyWord.word == word))
    if entry and entry.meaning:
        cached_meanings: list[dict[str, str]] = []
        if entry.meanings_json:
            try:
                cached_meanings = json.loads(entry.meanings_json)
            except json.JSONDecodeError:
                cached_meanings = []
        return {
            "word": word, "phonetic": entry.phonetic, "meaning": entry.meaning,
            "meanings": cached_meanings,
            "cached": True, "in_vocabulary": True, "word_id": entry.id,
        }

    # 出处例句
    context = ""
    if context_segment_id is not None:
        seg = db.get(Segment, context_segment_id)
        if seg is not None:
            rows = db.scalars(
                select(SegmentText.text)
                .join(SubtitleTrack, SegmentText.track_id == SubtitleTrack.id)
                .where(SegmentText.segment_id == seg.id, SubtitleTrack.kind == "en_original")
            ).all()
            context = rows[0] if rows else ""

    from app.services.llm.factory import create_default_provider
    from app.services.llm.openai_compatible import OpenAICompatibleProvider
    from app.services.llm.prompt_loader import render_prompt

    provider = create_default_provider()
    # 仅 OpenAI 兼容需要 api_key
    if isinstance(provider, OpenAICompatibleProvider) and not provider.api_key:
        raise RuntimeError("未配置大模型 api_key：请在设置页填写后再使用查词/释义功能")

    from app.services.llm.base import LLMMessage

    prompt = render_prompt("define_word", word=word, context=context or "（无）")
    resp = provider.chat([LLMMessage(role="user", content=prompt)], temperature=0.2, json_mode=True)
    data = _parse_define_json(resp.content)

    # 缓存到生词本行（已存在则更新，不存在则新建）；记录释义来源（溯源标签用）
    if entry is None:
        entry = VocabularyWord(word=word, context_segment_id=context_segment_id)
        db.add(entry)
    entry.phonetic = data.get("phonetic", "")
    entry.meaning = data.get("meaning", "")
    entry.meanings_json = json.dumps(data.get("meanings", []), ensure_ascii=False) if data.get("meanings") else None
    entry.source = f"llm:{provider.name}"
    db.commit()
    db.refresh(entry)
    return {
        "word": word, "phonetic": entry.phonetic, "meaning": entry.meaning,
        "meanings": data.get("meanings", []),
        "cached": False, "in_vocabulary": True, "word_id": entry.id,
    }


def _parse_define_json(content: str) -> dict[str, Any]:
    """解析 LLM 释义响应（容错 markdown 围栏）。兼容多义项（meanings）与旧单义项格式。"""
    text = content.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"LLM 释义响应不是 JSON：{text[:100]}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"LLM 释义 JSON 解析失败：{exc}") from exc
    meanings: list[dict[str, str]] = []
    for item in data.get("meanings") or []:
        if isinstance(item, dict) and item.get("meaning"):
            meanings.append({
                "pos": str(item.get("pos", "")),
                "meaning": str(item.get("meaning", "")),
                "example": str(item.get("example", "")),
                "example_zh": str(item.get("example_zh", "")),
            })
    # 旧格式（单 meaning 字段）兼容：包成单义项
    if not meanings and data.get("meaning"):
        meanings.append({
            "pos": "", "meaning": str(data["meaning"]),
            "example": "", "example_zh": "",
        })
    return {
        "phonetic": str(data.get("phonetic", "")),
        "meanings": meanings,
        # meaning 字段保留首义项文本（向后兼容旧前端/导出）
        "meaning": meanings[0]["meaning"] if meanings else "",
    }


# ---------- 子生词本（模块 A） ----------

SYSTEM_BOOK_DICTATION = "听写生词本"
SYSTEM_BOOK_LOOKUP = "查词历史"


def list_books(db: Session) -> list[dict[str, Any]]:
    """全部本子 + 词条数（累计）；系统本排最前。"""
    from sqlalchemy import func

    from app.models import VocabularyBook, VocabularyBookWord

    counts = dict(
        db.execute(
            select(VocabularyBookWord.book_id, func.count())
            .group_by(VocabularyBookWord.book_id)
        ).all()
    )
    books = db.scalars(
        select(VocabularyBook).order_by(VocabularyBook.is_system.desc(), VocabularyBook.id)
    ).all()
    return [
        {"id": b.id, "name": b.name, "is_system": bool(b.is_system),
         "word_count": counts.get(b.id, 0)}
        for b in books
    ]


def get_or_create_system_book(db: Session, name: str = SYSTEM_BOOK_DICTATION) -> "Any":
    """系统本（听写生词本 / 查词历史等）：不存在则自动创建。"""
    from app.models import VocabularyBook

    book = db.scalar(select(VocabularyBook).where(VocabularyBook.name == name))
    if book is None:
        book = VocabularyBook(name=name, is_system=1)
        db.add(book)
        db.commit()
        db.refresh(book)
    return book


def create_book(db: Session, name: str) -> "Any":
    """新建本子（名字唯一）。"""
    from app.models import VocabularyBook

    name = name.strip()
    if not name:
        raise RuntimeError("本名为空")
    if db.scalar(select(VocabularyBook).where(VocabularyBook.name == name)):
        raise RuntimeError(f"本名已存在：{name}")
    book = VocabularyBook(name=name)
    db.add(book)
    db.commit()
    db.refresh(book)
    return book


def rename_book(db: Session, book_id: int, name: str) -> None:
    from app.models import VocabularyBook

    book = db.get(VocabularyBook, book_id)
    if book is None:
        raise RuntimeError(f"本子不存在：{book_id}")
    name = name.strip()
    if not name:
        raise RuntimeError("本名为空")
    dup = db.scalar(select(VocabularyBook).where(VocabularyBook.name == name, VocabularyBook.id != book_id))
    if dup:
        raise RuntimeError(f"本名已存在：{name}")
    book.name = name
    db.commit()


def delete_book(db: Session, book_id: int) -> None:
    """删本不删词（只清关联）；系统本不可删。"""
    from app.models import VocabularyBook, VocabularyBookWord

    book = db.get(VocabularyBook, book_id)
    if book is None:
        raise RuntimeError(f"本子不存在：{book_id}")
    if book.is_system:
        raise RuntimeError("系统本不可删除")
    db.execute(delete(VocabularyBookWord).where(VocabularyBookWord.book_id == book_id))
    db.delete(book)
    db.commit()


def add_word_to_book(db: Session, book_id: int, word_id: int) -> bool:
    """词入本（本内去重）。返回是否真正新增。"""
    from app.models import VocabularyBookWord

    exists = db.scalar(
        select(VocabularyBookWord).where(
            VocabularyBookWord.book_id == book_id, VocabularyBookWord.word_id == word_id
        )
    )
    if exists:
        return False
    db.add(VocabularyBookWord(book_id=book_id, word_id=word_id))
    db.commit()
    return True


def remove_word_from_book(db: Session, book_id: int, word_id: int) -> bool:
    from app.models import VocabularyBookWord

    n = db.execute(
        delete(VocabularyBookWord).where(
            VocabularyBookWord.book_id == book_id, VocabularyBookWord.word_id == word_id
        )
    ).rowcount
    db.commit()
    return bool(n)


def word_ids_in_book(db: Session, book_id: int) -> set[int]:
    from app.models import VocabularyBookWord

    return set(db.scalars(
        select(VocabularyBookWord.word_id).where(VocabularyBookWord.book_id == book_id)
    ).all())


def backfill_dictation_book(db: Session) -> dict[str, int]:
    """把全部带听写出处的存量生词补挂进系统本；重复执行不新增关联。"""
    word_ids = set(db.scalars(
        select(VocabularyWord.id).where(VocabularyWord.context_segment_id.isnot(None))
    ).all())
    book = get_or_create_system_book(db)
    existing = word_ids_in_book(db, book.id)
    added = 0
    for word_id in sorted(word_ids - existing):
        if add_word_to_book(db, book.id, word_id):
            added += 1
    return {
        "book_id": book.id,
        "added": added,
        "candidates": len(word_ids),
        "word_count": len(existing) + added,
    }


def which_books(db: Session, words: list[str]) -> dict[str, list[str]]:
    """批量查词归本：{word: [本名...]}（一次查询，不逐词；大小写不敏感）。"""
    from sqlalchemy import func

    from app.models import VocabularyBook, VocabularyBookWord

    normalized = [w.strip().lower() for w in words if w.strip()]
    out: dict[str, list[str]] = {w: [] for w in normalized}
    if not normalized:
        return out
    rows = db.execute(
        select(VocabularyWord.word, VocabularyBook.name)
        .join(VocabularyBookWord, VocabularyBookWord.word_id == VocabularyWord.id)
        .join(VocabularyBook, VocabularyBook.id == VocabularyBookWord.book_id)
        .where(func.lower(VocabularyWord.word).in_(normalized))
    ).all()
    for w, book_name in rows:
        out.setdefault(w.lower(), []).append(book_name)
    return out
