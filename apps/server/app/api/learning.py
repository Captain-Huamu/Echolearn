"""生词本与复习 API（阶段 7 完整版）。"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pathlib import Path
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ReviewCard, Segment, VocabularyWord
from app.models.database import get_db
from app.services import vocabulary_service
from app.services.srs import service as srs_service

router = APIRouter(tags=["learning"])


# ---------- 生词本 ----------

class AddWordRequest(BaseModel):
    word: str = Field(min_length=1, max_length=128)
    context_segment_id: int | None = None  # 出处句子（跳转回原句用）
    # 听写界面加入：自动归入系统本「听写生词本」（首次自动创建）
    from_dictation: bool = False


@router.post("/vocabulary")
async def add_word(req: AddWordRequest, db: Session = Depends(get_db)) -> dict:
    """错词加入生词本（同时创建单词复习卡）；from_dictation 时归入系统本。"""
    word = req.word.strip().lower()
    if req.context_segment_id is not None and db.get(Segment, req.context_segment_id) is None:
        raise HTTPException(status_code=400, detail=f"出处片段不存在：{req.context_segment_id}")
    # 同词已存在则复用（更新出处）
    entry = db.scalar(
        select(VocabularyWord).where(VocabularyWord.word == word)
    )
    if entry is None:
        entry = VocabularyWord(word=word, context_segment_id=req.context_segment_id)
        db.add(entry)
        db.commit()
        db.refresh(entry)
    card = srs_service.create_word_card(db, entry.id)
    if req.from_dictation:
        book = vocabulary_service.get_or_create_system_book(db)
        vocabulary_service.add_word_to_book(db, book.id, entry.id)
    return {"id": entry.id, "word": entry.word, "card_id": card.id}


@router.get("/vocabulary")
async def list_words(q: str = "", tag: str = "", book_id: int | None = None,
                     db: Session = Depends(get_db)) -> list[dict]:
    """生词列表：搜索 + 标签过滤 + 可选本子过滤（book_id），含音标/释义/出处/掌握程度。"""
    words = vocabulary_service.list_words(db, q=q, tag=tag)
    if book_id is not None:
        ids = vocabulary_service.word_ids_in_book(db, book_id)
        words = [w for w in words if w["id"] in ids]
    return words


class UpdateWordRequest(BaseModel):
    tags: list[str] = []


@router.put("/vocabulary/{word_id}")
async def update_word(word_id: int, req: UpdateWordRequest, db: Session = Depends(get_db)) -> dict:
    """更新生词标签。"""
    entry = db.get(VocabularyWord, word_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"生词不存在：{word_id}")
    entry.tags = ",".join(t.strip() for t in req.tags if t.strip())
    db.commit()
    return vocabulary_service.word_to_dict(db, entry)


@router.delete("/vocabulary/{word_id}")
async def delete_word(word_id: int, db: Session = Depends(get_db)) -> dict:
    """删除生词（关联复习卡一并删除）。"""
    entry = db.get(VocabularyWord, word_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"生词不存在：{word_id}")
    card = db.scalar(select(ReviewCard).where(ReviewCard.word_id == word_id))
    if card:
        db.delete(card)
    db.delete(entry)
    db.commit()
    return {"deleted": word_id}


class LookupRequest(BaseModel):
    word: str = Field(min_length=1, max_length=128)
    context_segment_id: int | None = None
    # 批量补齐场景（生词本自动补齐）：项目 L 标 non-essential，储备区即停
    bulk: bool = False


@router.post("/vocabulary/lookup")
async def lookup_word(req: LookupRequest, db: Session = Depends(get_db)) -> dict:
    """双击查词：缓存优先，未命中调 LLM 生成音标+释义并缓存。

    只要查过就留痕：每次查词（bulk 批量补齐除外）都记入系统本「查词历史」。
    是否加入「听写生词本」由前端单独走 /vocabulary 的「加入生词本」动作决定
    （听写环境下默认自动加入）。
    """
    try:
        result = vocabulary_service.lookup_word(db, req.word, req.context_segment_id, bulk=req.bulk)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not req.bulk and result.get("word_id"):
        book = vocabulary_service.get_or_create_system_book(db, name=vocabulary_service.SYSTEM_BOOK_LOOKUP)
        vocabulary_service.add_word_to_book(db, book.id, result["word_id"])
    return result


@router.get("/vocabulary/export")
async def export_words(format: str = "csv", db: Session = Depends(get_db)) -> FileResponse:
    """导出生词本：format=csv / anki（制表符 txt）。"""
    try:
        path, name = vocabulary_service.write_export(db, format)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(path, filename=name)


# ---------- 复习 ----------

@router.get("/review/due")
async def review_due(
    type: str | None = None,
    error_type: str | None = None,
    db: Session = Depends(get_db),
) -> dict:
    """今日待复习卡片；type=segment/word，word 可再按 error_type 过滤。"""
    cards = srs_service.get_due_cards(db, card_type=type, error_type=error_type)
    return {"total": len(cards), "cards": cards}


@router.post("/review/segments/{segment_id}/translate")
async def translate_review_segment(segment_id: int, db: Session = Depends(get_db)) -> dict:
    """复习流程内即时翻译当前句（统一 LLM provider，就地显示结果）。"""
    import asyncio

    from app.services.sentence_analysis import translate_review_sentence

    try:
        translated = await asyncio.to_thread(translate_review_sentence, db, segment_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"segment_id": segment_id, "translation": translated}


class AnalyzeSelectionRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    context: str = Field(default="", max_length=4000)


@router.post("/analyze-selection")
async def analyze_selection(req: AnalyzeSelectionRequest) -> dict:
    """划句翻译：翻译选中英文片段并解析句型/结构/难点/亮点，投喂上下文求准确。"""
    import asyncio

    from app.services.sentence_analysis import analyze_selection as _analyze_selection

    try:
        return await asyncio.to_thread(_analyze_selection, req.text, req.context)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class AnswerRequest(BaseModel):
    quality: int | None = Field(default=None, ge=0, le=5)
    score: float | None = Field(default=None, ge=0, le=100)


@router.post("/review/{card_id}/answer")
async def answer_review(card_id: int, req: AnswerRequest, db: Session = Depends(get_db)) -> dict:
    """复习答题：score 优先映射为 quality，按 SM-2 更新卡片。"""
    try:
        card = srs_service.answer_card(db, card_id, quality=req.quality, score=req.score)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "id": card.id,
        "ease_factor": card.ease_factor,
        "interval": card.interval,
        "repetitions": card.repetitions,
        "due_at": card.due_at.isoformat() if card.due_at else None,
    }


class AddReviewCardRequest(BaseModel):
    segment_id: int


@router.post("/review/cards")
async def add_review_card(req: AddReviewCardRequest, db: Session = Depends(get_db)) -> dict:
    """手动把句子加入复习（立即到期）。"""
    if db.get(Segment, req.segment_id) is None:
        raise HTTPException(status_code=400, detail=f"片段不存在：{req.segment_id}")
    card = ReviewCard(segment_id=req.segment_id, due_at=datetime.now())
    db.add(card)
    db.commit()
    db.refresh(card)
    return {"id": card.id, "segment_id": card.segment_id, "due_at": card.due_at.isoformat()}


@router.delete("/review/cards/{card_id}")
async def delete_review_card(card_id: int, db: Session = Depends(get_db)) -> dict:
    """删除复习卡（只删复习计划，不删句子或生词）。"""
    try:
        srs_service.delete_card(db, card_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": card_id}


@router.post("/review/cards/backfill-error-types")
async def backfill_review_error_types(db: Session = Depends(get_db)) -> dict:
    """按历史听写 diff 回填错词卡类型（幂等）。"""
    return srs_service.backfill_error_types(db)


# ---------- 子生词本（模块 A） ----------

class BookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


@router.get("/vocabulary/books")
async def list_books(db: Session = Depends(get_db)) -> list[dict]:
    """本子列表（全部生词由前端用 book_id=0 表示）+ 各本词条数。"""
    return vocabulary_service.list_books(db)


@router.post("/vocabulary/books/backfill-dictation")
async def backfill_dictation(db: Session = Depends(get_db)) -> dict:
    """带听写出处的存量生词全部补入「听写生词本」（幂等）。"""
    return vocabulary_service.backfill_dictation_book(db)


@router.post("/vocabulary/books")
async def create_book(req: BookRequest, db: Session = Depends(get_db)) -> dict:
    try:
        book = vocabulary_service.create_book(db, req.name)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": book.id, "name": book.name, "is_system": bool(book.is_system)}


@router.put("/vocabulary/books/{book_id}")
async def rename_book(book_id: int, req: BookRequest, db: Session = Depends(get_db)) -> dict:
    try:
        vocabulary_service.rename_book(db, book_id, req.name)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": book_id, "name": req.name.strip()}


@router.delete("/vocabulary/books/{book_id}")
async def delete_book(book_id: int, db: Session = Depends(get_db)) -> dict:
    """删本不删词；系统本 400。"""
    try:
        vocabulary_service.delete_book(db, book_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"deleted": book_id}


class BookWordRequest(BaseModel):
    word_id: int


@router.post("/vocabulary/books/{book_id}/words")
async def add_to_book(book_id: int, req: BookWordRequest, db: Session = Depends(get_db)) -> dict:
    """词入本（本内去重）。"""
    if db.get(VocabularyWord, req.word_id) is None:
        raise HTTPException(status_code=404, detail=f"词条不存在：{req.word_id}")
    added = vocabulary_service.add_word_to_book(db, book_id, req.word_id)
    return {"added": added}


@router.delete("/vocabulary/books/{book_id}/words/{word_id}")
async def remove_from_book(book_id: int, word_id: int, db: Session = Depends(get_db)) -> dict:
    return {"removed": vocabulary_service.remove_word_from_book(db, book_id, word_id)}


class WhichBooksRequest(BaseModel):
    words: list[str] = Field(max_length=500)


@router.post("/vocabulary/which-books")
async def which_books(req: WhichBooksRequest, db: Session = Depends(get_db)) -> dict:
    """批量查词归本：{word: [本名...]}（一次查询，听写页徽章用）。"""
    return vocabulary_service.which_books(db, req.words)


# ---------- 图片导入单词（模块 B，本地 PaddleOCR 零 LLM） ----------

@router.post("/vocabulary/books/{book_id}/import-image")
async def import_image_preview(
    book_id: int,
    file: UploadFile,
    ai_review: bool = True,
    mode: str = "local",
    db: Session = Depends(get_db),
) -> dict:
    """上传长图 → OCR 识别预览。mode=local 两列解析（免费）/ mode=llm 走 LLM 抽取（任意布局）。"""
    import asyncio
    import tempfile

    from app.models import VocabularyBook
    from app.services.vocabulary_ocr_import import recognize_long_image

    if db.get(VocabularyBook, book_id) is None:
        raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    if not file.filename or not file.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
        raise HTTPException(status_code=400, detail="请上传图片文件（png/jpg/webp/bmp）")
    suffix = Path(file.filename).suffix
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        items = await asyncio.to_thread(recognize_long_image, tmp_path, mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    review_error = ""
    if ai_review and items:
        try:
            from app.services.llm.factory import create_default_provider
            from app.services.vocabulary_ocr_review import review_ocr_words

            provider = create_default_provider()
            items = await asyncio.to_thread(review_ocr_words, items, provider)
        except Exception as exc:
            review_error = f"AI 校验失败，已保留原始识别结果：{exc}"
    return {"count": len(items), "items": items, "ai_review_error": review_error}


class ImportConfirmItem(BaseModel):
    word: str
    meaning: str = ""


class ImportConfirmRequest(BaseModel):
    items: list[ImportConfirmItem] = Field(max_length=500)


@router.post("/vocabulary/books/{book_id}/import-confirm")
async def import_image_confirm(book_id: int, req: ImportConfirmRequest, db: Session = Depends(get_db)) -> dict:
    """确认导入预览结果：本内去重，返回新增/重复计数。"""
    from app.models import VocabularyBook

    if db.get(VocabularyBook, book_id) is None:
        raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    added = duplicates = 0
    for item in req.items:
        word = item.word.strip().lower()
        if not word:
            continue
        meaning = item.meaning.strip()
        if len(meaning) <= 1 and not meaning.isalpha():
            meaning = ""  # OCR 垃圾释义（如「/」）视为无释义，防覆盖真实释义
        entry = db.scalar(select(VocabularyWord).where(VocabularyWord.word == word))
        if entry is None:
            entry = VocabularyWord(word=word, meaning=meaning or None,
                                   source="ocr_import")
            db.add(entry)
            db.commit()
            db.refresh(entry)
        elif meaning and (
            not entry.meaning or entry.meaning.startswith("下次复习")
        ):
            # 补释义；顺手修复历史垃圾释义（下次复习 被误当释义导入过）
            entry.meaning = meaning
            db.commit()
        if vocabulary_service.add_word_to_book(db, book_id, entry.id):
            added += 1
        else:
            duplicates += 1
    return {"added": added, "duplicates": duplicates}


# ---------- 词汇分析 + 单词场景（模块 C，后台任务） ----------

@router.post("/vocabulary/books/{book_id}/analyze")
async def analyze_book(book_id: int, threshold: int = 80, incremental: bool = False) -> dict:
    """词汇分析（拼写相近本地 + LLM 意思/关联），结果存本子 analysis_json。

    incremental=True（导入新词后）：老组原样保留，只增量并入新词；无新词零 LLM。
    """
    from app.models import VocabularyBook
    from app.services.vocabulary_analysis import run_book_analysis
    from app.tasks.manager import task_manager

    from app.models.database import SessionLocal

    db = SessionLocal()
    try:
        if db.get(VocabularyBook, book_id) is None:
            raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    finally:
        db.close()

    async def job(task):
        await run_book_analysis(book_id, task, threshold, incremental=incremental)

    task = await task_manager.create_task(f"词汇分析：book_id={book_id}", job,
                                          metadata={"book_id": book_id})
    return {"task_id": task.id}


@router.post("/vocabulary/books/{book_id}/scenes")
async def generate_scenes(book_id: int, incremental: bool = False) -> dict:
    """单词场景生成（基于分析结果造句），结果存本子 scenes_json。

    incremental=True：只为含新词的组生成并追加（不打乱既有场景）。
    """
    from app.models import VocabularyBook
    from app.services.vocabulary_analysis import run_book_scenes
    from app.tasks.manager import task_manager

    from app.models.database import SessionLocal

    db = SessionLocal()
    try:
        if db.get(VocabularyBook, book_id) is None:
            raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    finally:
        db.close()

    async def job(task):
        await run_book_scenes(book_id, task, incremental=incremental)

    task = await task_manager.create_task(f"单词场景：book_id={book_id}", job,
                                          metadata={"book_id": book_id})
    return {"task_id": task.id}


class GroupScenesRequest(BaseModel):
    group_ids: list[str] = Field(min_length=1, max_length=60)


@router.post("/vocabulary/books/{book_id}/group-scenes")
async def generate_group_scenes(book_id: int, req: GroupScenesRequest) -> dict:
    """单组/多组场景造句（分析页组卡片按钮）：只为指定组 id 生成，追加到已有场景。"""
    from app.models import VocabularyBook
    from app.services.vocabulary_analysis import run_book_scenes
    from app.tasks.manager import task_manager

    from app.models.database import SessionLocal

    db = SessionLocal()
    try:
        if db.get(VocabularyBook, book_id) is None:
            raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    finally:
        db.close()

    async def job(task):
        await run_book_scenes(book_id, task, only_groups=req.group_ids)

    task = await task_manager.create_task(
        f"场景造句：book_id={book_id} 组={','.join(req.group_ids)}", job,
        metadata={"book_id": book_id},
    )
    return {"task_id": task.id}


class AssocSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=64)
    book_id: int | None = None  # None = 全部生词


ASSOC_RELATIONS = ("synonym", "antonym", "similar_form", "related", "root")
# 候选词分批：历史 Sider 603 约 2 万字符上限设 250 词；DeepSeek 大上下文提到 1000 词/批
ASSOC_BATCH_WORDS = 1000


@router.post("/vocabulary/assoc-search")
async def assoc_search(req: AssocSearchRequest, db: Session = Depends(get_db)) -> dict:
    """Fable 联想搜索：从候选词表（本子或全部生词）挑出与 query 关联的词。

    只返回词表内真实存在的词（同义/反义/形近/主题/词根），reason 一句中文。
    """
    import asyncio
    import json

    from app.models import VocabularyBook
    from app.services.llm.base import LLMMessage
    from app.services.llm.factory import create_default_provider
    from app.services.llm.prompt_loader import render_prompt
    from app.services.vocabulary_analysis import _load_json_array_tolerant

    query = req.query.strip().lower()
    if req.book_id is not None:
        if db.get(VocabularyBook, req.book_id) is None:
            raise HTTPException(status_code=404, detail=f"本子不存在：{req.book_id}")
        ids = vocabulary_service.word_ids_in_book(db, req.book_id)
        words = [w for w in db.scalars(select(VocabularyWord)).all() if w.id in ids]
    else:
        words = list(db.scalars(select(VocabularyWord)).all())
    payload = [{"word": w.word, "meaning": (w.meaning or "")[:80]} for w in words]
    # 优先带释义的词（联想质量更高），再按 word 序补足
    payload.sort(key=lambda p: (not p["meaning"], p["word"]))
    if not payload:
        return {"query": query, "suggestions": []}

    provider = create_default_provider()
    seen: set[str] = set()
    suggestions: list[dict] = []
    for i in range(0, len(payload), ASSOC_BATCH_WORDS):
        batch = payload[i : i + ASSOC_BATCH_WORDS]
        prompt = render_prompt(
            "search_assoc",
            query=query,
            words_json=json.dumps(batch, ensure_ascii=False, separators=(",", ":")),
        )
        resp = await asyncio.to_thread(
            provider.chat, [LLMMessage(role="user", content=prompt)], 0.3, True
        )
        valid = {p["word"].lower() for p in batch}
        for item in _load_json_array_tolerant(resp.content):
            word = str(item.get("word") or "").strip().lower()
            relation = item.get("relation")
            reason = str(item.get("reason") or "").strip()
            if (
                word in valid
                and word != query
                and relation in ASSOC_RELATIONS
                and reason
                and word not in seen
            ):
                seen.add(word)
                suggestions.append(
                    {"word": word, "relation": relation, "reason": reason}
                )
            if len(suggestions) >= 10:
                break
        if len(suggestions) >= 10:
            break
    return {"query": query, "suggestions": suggestions}


class CustomScenesRequest(BaseModel):
    group_count: int = Field(default=6, ge=1, le=60)
    ratios: dict[str, int] = {}
    required_group_ids: list[str] = Field(default_factory=list, max_length=60)
    # 期望引入的词组/固定搭配数量（0=不引入；模块 3c 词组含量）
    phrase_count: int = Field(default=0, ge=0, le=20)


@router.post("/vocabulary/books/{book_id}/custom-scenes")
async def generate_custom_scenes(book_id: int, req: CustomScenesRequest) -> dict:
    """自定义场景：选组（必含+配比贪心）→ 一个聚合场景容纳全部选中组 → 存 custom_scenes_json（与全量场景分存）。"""
    from app.models import VocabularyBook
    from app.services.vocabulary_analysis import (
        _validate_custom_ratios,
        run_book_custom_scenes,
    )
    from app.tasks.manager import task_manager

    from app.models.database import SessionLocal

    try:
        _validate_custom_ratios(req.ratios)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db = SessionLocal()
    try:
        if db.get(VocabularyBook, book_id) is None:
            raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    finally:
        db.close()

    async def job(task):
        await run_book_custom_scenes(
            book_id, task, req.group_count, req.ratios, req.required_group_ids,
            phrase_count=req.phrase_count,
        )

    task = await task_manager.create_task(
        f"自定义场景：book_id={book_id}（{req.group_count} 组）", job,
        metadata={"book_id": book_id},
    )
    return {"task_id": task.id}


@router.get("/vocabulary/books/{book_id}/analysis")
async def get_book_analysis(book_id: int, db: Session = Depends(get_db)) -> dict:
    """读本子的分析+场景结果（无则空）。"""
    import json as _json

    from app.models import VocabularyBook

    book = db.get(VocabularyBook, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail=f"本子不存在：{book_id}")
    return {
        "analysis": _json.loads(book.analysis_json) if book.analysis_json else None,
        "analyzed_at": book.analyzed_at.isoformat() if book.analyzed_at else None,
        "scenes": _json.loads(book.scenes_json) if book.scenes_json else None,
        "custom_scenes": _json.loads(book.custom_scenes_json)
        if book.custom_scenes_json else None,
        "favorites": _json.loads(book.favorite_scenes_json)
        if book.favorite_scenes_json else [],
    }


@router.post("/vocabulary/books/{book_id}/custom-scenes/favorite")
async def favorite_custom_scene(book_id: int, db: Session = Depends(get_db)) -> dict:
    """收藏当前自定义场景：追加到 favorite_scenes_json（幂等去重）。"""
    import json as _json
    from datetime import datetime

    from app.models import VocabularyBook

    book = db.get(VocabularyBook, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="本子不存在")
    if not book.custom_scenes_json:
        raise HTTPException(status_code=400, detail="还没有生成自定义场景")
    custom = _json.loads(book.custom_scenes_json)
    scene = custom.get("scene") if isinstance(custom, dict) else None
    if not scene:
        raise HTTPException(status_code=400, detail="当前自定义场景不合格，无法收藏")

    favorites = _json.loads(book.favorite_scenes_json) if book.favorite_scenes_json else []
    key = (frozenset(w.lower() for w in scene.get("words") or []), scene.get("sentence_en") or "")
    if any(
        (frozenset(w.lower() for w in f.get("words") or []), f.get("sentence_en") or "") == key
        for f in favorites
    ):
        return {"favorited": False, "count": len(favorites), "favorites": favorites}
    favorites.append({**scene, "favorited_at": datetime.now().isoformat(timespec="seconds")})
    book.favorite_scenes_json = _json.dumps(favorites, ensure_ascii=False)
    db.commit()
    return {"favorited": True, "count": len(favorites), "favorites": favorites}


@router.delete("/vocabulary/books/{book_id}/favorite-scenes/{index}")
async def unfavorite_scene(book_id: int, index: int, db: Session = Depends(get_db)) -> dict:
    """取消收藏：按索引删除一条收藏的自定义场景。"""
    import json as _json

    from app.models import VocabularyBook

    book = db.get(VocabularyBook, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="本子不存在")
    favorites = _json.loads(book.favorite_scenes_json) if book.favorite_scenes_json else []
    if not (0 <= index < len(favorites)):
        raise HTTPException(status_code=404, detail="收藏项不存在")
    favorites.pop(index)
    book.favorite_scenes_json = _json.dumps(favorites, ensure_ascii=False) if favorites else None
    db.commit()
    return {"count": len(favorites), "favorites": favorites}


# ---------- 背景播放浸泡记录（B 项目） ----------

class ImmersionLogRequest(BaseModel):
    video_id: int | None = None
    seconds: int = Field(default=0, ge=0, le=86400)


@router.post("/immersion/log")
async def log_immersion(req: ImmersionLogRequest, db: Session = Depends(get_db)) -> dict:
    """记录一段背景播放浸泡时长。"""
    from app.models import ImmersionLog

    if req.seconds <= 0:
        return {"logged": False}
    db.add(ImmersionLog(video_id=req.video_id, seconds=req.seconds))
    db.commit()
    return {"logged": True}


@router.get("/immersion/summary")
async def immersion_summary(db: Session = Depends(get_db)) -> dict:
    """浸泡统计：今日秒数、连续天数、累计秒数。"""
    from datetime import date, timedelta

    from sqlalchemy import func

    from app.models import ImmersionLog

    today = date.today()
    today_seconds = (
        db.scalar(
            select(func.coalesce(func.sum(ImmersionLog.seconds), 0)).where(
                func.date(ImmersionLog.started_at) == today.isoformat()
            )
        )
        or 0
    )
    total_seconds = db.scalar(select(func.coalesce(func.sum(ImmersionLog.seconds), 0))) or 0
    streak = 0
    d = today
    while True:
        has = db.scalar(
            select(func.count(ImmersionLog.id)).where(
                func.date(ImmersionLog.started_at) == d.isoformat()
            )
        )
        if has:
            streak += 1
            d -= timedelta(days=1)
        else:
            break
    return {
        "today_seconds": int(today_seconds),
        "today_minutes": round(int(today_seconds) / 60, 1),
        "streak_days": streak,
        "total_seconds": int(total_seconds),
    }
