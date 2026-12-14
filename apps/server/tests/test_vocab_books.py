"""生词本扩展单测：子生词本 CRUD/去重/跨本共存、听写自动归本、which-books 批量、
合成图 OCR 导入链路、分析/场景 JSON 解析（mock LLM）。"""

import asyncio
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, VocabularyBook, VocabularyBookWord, VocabularyWord
from app.services import vocabulary_service
from app.services.vocabulary_analysis import (
    _merge_into_old,
    _parse_groups_json,
    _parse_scenes_json,
    run_book_analysis,
    run_book_scenes,
    similar_spelling_groups,
)
from app.tasks.manager import TaskInfo


@pytest.fixture()
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/v.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    # 分析/场景函数内部从 app.models.database 取 SessionLocal（调用时绑定）→ 指向临时库
    import app.models.database as dbmod

    monkeypatch.setattr(dbmod, "SessionLocal", Session)
    db = Session()
    yield db
    db.close()


def _word(db, w, meaning="释义"):
    entry = VocabularyWord(word=w, meaning=meaning)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


class TestBooks:
    def test_crud_and_dedup(self, db):
        b = vocabulary_service.create_book(db, "雅思核心")
        w1 = _word(db, "apple")
        w2 = _word(db, "run")
        assert vocabulary_service.add_word_to_book(db, b.id, w1.id) is True
        assert vocabulary_service.add_word_to_book(db, b.id, w1.id) is False  # 本内去重
        vocabulary_service.add_word_to_book(db, b.id, w2.id)
        books = vocabulary_service.list_books(db)
        assert books[0]["word_count"] == 2

        # 重命名 + 唯一性
        vocabulary_service.rename_book(db, b.id, "雅思高频")
        with pytest.raises(RuntimeError, match="已存在"):
            vocabulary_service.create_book(db, "雅思高频")

        # 删本不删词
        vocabulary_service.delete_book(db, b.id)
        assert db.get(VocabularyWord, w1.id) is not None
        assert db.scalar(select(VocabularyBookWord)) is None

    def test_same_word_across_books(self, db):
        """同词可跨本共存。"""
        b1 = vocabulary_service.create_book(db, "本A")
        b2 = vocabulary_service.create_book(db, "本B")
        w = _word(db, "apple")
        assert vocabulary_service.add_word_to_book(db, b1.id, w.id)
        assert vocabulary_service.add_word_to_book(db, b2.id, w.id)
        assert vocabulary_service.word_ids_in_book(db, b1.id) == {w.id}
        assert vocabulary_service.word_ids_in_book(db, b2.id) == {w.id}

    def test_system_book(self, db):
        """系统本：首次自动创建 + 幂等 + 不可删。"""
        b1 = vocabulary_service.get_or_create_system_book(db)
        assert b1.is_system == 1 and b1.name == "听写生词本"
        b2 = vocabulary_service.get_or_create_system_book(db)
        assert b1.id == b2.id  # 幂等
        with pytest.raises(RuntimeError, match="不可删除"):
            vocabulary_service.delete_book(db, b1.id)

    def test_which_books_batch(self, db):
        b1 = vocabulary_service.create_book(db, "本A")
        b2 = vocabulary_service.create_book(db, "本B")
        w = _word(db, "Apple")  # 大写入库→查时小写匹配
        _word(db, "orphan")
        vocabulary_service.add_word_to_book(db, b1.id, w.id)
        vocabulary_service.add_word_to_book(db, b2.id, w.id)
        out = vocabulary_service.which_books(db, ["apple", "orphan", "ghost"])
        assert sorted(out["apple"]) == ["本A", "本B"]  # 多本多标
        assert out["orphan"] == []
        assert out["ghost"] == []


class TestDictationAutoBook:
    def test_from_dictation_assigns_system_book(self, db, monkeypatch):
        """from_dictation=True 的 add_word 自动归入「听写生词本」。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        app.dependency_overrides[get_db] = lambda: db
        try:
            client = TestClient(app)
            r = client.post("/vocabulary", json={"word": "serendipity", "from_dictation": True})
            assert r.status_code == 200
            book = db.scalar(select(VocabularyBook).where(VocabularyBook.name == "听写生词本"))
            assert book is not None
            word = db.scalar(select(VocabularyWord).where(VocabularyWord.word == "serendipity"))
            assert vocabulary_service.word_ids_in_book(db, book.id) == {word.id}
            # 非听写来源不入本
            client.post("/vocabulary", json={"word": "manual-word"})
            assert len(vocabulary_service.word_ids_in_book(db, book.id)) == 1
        finally:
            app.dependency_overrides.pop(get_db, None)

    def test_lookup_records_history_book(self, db):
        """双击查词（缓存命中）记入系统本「查词历史」；bulk 补齐不记；幂等。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        app.dependency_overrides[get_db] = lambda: db
        try:
            client = TestClient(app)
            # 缓存命中：已有释义的单词不调 LLM
            _word(db, "lookupword", meaning="释义")
            r = client.post("/vocabulary/lookup", json={"word": "lookupword"})
            assert r.status_code == 200
            assert r.json()["word_id"]
            book = db.scalar(select(VocabularyBook).where(VocabularyBook.name == "查词历史"))
            assert book is not None and book.is_system == 1
            assert vocabulary_service.word_ids_in_book(db, book.id) == {r.json()["word_id"]}
            # 幂等：再查一次不重复入本
            client.post("/vocabulary/lookup", json={"word": "lookupword"})
            assert len(vocabulary_service.word_ids_in_book(db, book.id)) == 1
            # bulk 补齐不记入查词历史
            _word(db, "bulkword", meaning="释义")
            client.post("/vocabulary/lookup", json={"word": "bulkword", "bulk": True})
            assert len(vocabulary_service.word_ids_in_book(db, book.id)) == 1
        finally:
            app.dependency_overrides.pop(get_db, None)

    def test_popup_dictation_context_wiring(self):
        """双击弹窗把 from_dictation 从听写 ClickableText 一路传到 POST /vocabulary。"""
        from pathlib import Path

        desktop = Path(__file__).resolve().parents[2] / "desktop" / "src"
        lookup = (desktop / "components" / "WordLookup.tsx").read_text(encoding="utf-8")
        page = (desktop / "features" / "dictation" / "DictationPage.tsx").read_text(encoding="utf-8")
        assert "open(clean, contextSegmentId, fromDictation)" in lookup
        assert "addVocabularyWord(result.word, contextSegmentId, fromDictation)" in lookup
        assert "contextSegmentId={current.id} fromDictation" in page

    def test_book_sections_and_race_guards(self):
        """本子页三个子视图切换 + 快速切本只接受最后响应，防止渲染不稳定。"""
        from pathlib import Path

        page = Path(__file__).resolve().parents[2] / "desktop" / "src" / "features" / "vocabulary" / "VocabularyPage.tsx"
        source = page.read_text(encoding="utf-8")
        for section in ("生词列表", "词汇分析", "单词场景"):
            assert section in source
        assert "const loadSeq = useRef(0)" in source
        assert "seq !== loadSeq.current" in source
        assert "const analysisSeq = useRef(0)" in source
        assert "key={bookId}" in source

    def test_backfill_dictation_book_idempotent(self, db):
        db.add_all([
            VocabularyWord(word="with-context", context_segment_id=1),
            VocabularyWord(word="already-linked", context_segment_id=2),
            VocabularyWord(word="manual-only"),
        ])
        db.commit()
        first = vocabulary_service.backfill_dictation_book(db)
        assert first["added"] == 2 and first["candidates"] == 2
        assert first["word_count"] == 2
        second = vocabulary_service.backfill_dictation_book(db)
        assert second["added"] == 0 and second["word_count"] == 2
        assert vocabulary_service.word_ids_in_book(db, first["book_id"]) == {
            db.scalar(select(VocabularyWord.id).where(VocabularyWord.word == "with-context")),
            db.scalar(select(VocabularyWord.id).where(VocabularyWord.word == "already-linked")),
        }


class TestWordAnalysis:
    def test_spelling_groups_local(self):
        groups = similar_spelling_groups(["affect", "effect", "apple", "apply", "run"])
        flat = sorted([tuple(sorted(g)) for g in groups])
        assert ("affect", "effect") in flat
        assert ("apple", "apply") in flat
        assert all("run" not in g for g in flat)

    def test_parse_groups_json(self):
        content = json.dumps([
            {"type": "similar_meaning", "words": ["affect", "effect"], "note": "影响"},
            {"type": "related", "words": ["hatch", "ghost"], "note": "ghost 不在本子→过滤"},
            {"type": "bogus", "words": ["affect", "effect"], "note": "非法类型丢弃"},
        ])
        out = _parse_groups_json(content, {"affect", "effect", "hatch"})
        assert len(out) == 1
        assert out[0]["type"] == "similar_meaning"
        assert out[0]["words"] == ["affect", "effect"]

    def test_parse_scenes_json(self):
        content = json.dumps([{
            "words": ["affect", "effect"],
            "sentence_en": "Lack of sleep can **affect** mood; the **effect** is real.",
            "sentence_zh": "缺觉影响情绪，影响真实可见。",
            "tip": "affect 动词，effect 名词。",
        }])
        out = _parse_scenes_json(content, {"affect", "effect"})
        assert len(out) == 1 and "**affect**" in out[0]["sentence_en"]

    def test_analysis_pipeline_mock_llm(self, db, monkeypatch):
        """全链：本地拼写组 + mock LLM 意思组 → 写回本子 analysis_json。"""
        from app.services.llm.base import LLMResponse

        b = vocabulary_service.create_book(db, "测试本")
        for w in ("affect", "effect", "hatch"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([
                    {"type": "similar_meaning", "words": ["affect", "effect"],
                     "note": "affect 动词 effect 名词"}
                ]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-ana", title="分析")
        asyncio.run(run_book_analysis(b.id, task))
        db.expire_all()
        book = db.get(VocabularyBook, b.id)
        result = json.loads(book.analysis_json)
        assert result["llm"][0]["words"] == ["affect", "effect"]
        assert result["spelling"] and result["spelling"][0]["words"] == ["affect", "effect"]
        assert book.analyzed_at is not None

    def test_scenes_pipeline_mock_llm(self, db, monkeypatch):
        from app.services.llm.base import LLMResponse

        b = vocabulary_service.create_book(db, "场景本")
        for w in ("affect", "effect"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"], "note": "拼写相近"}],
            "llm": [],
        })
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([{
                    "words": ["affect", "effect"],
                    "sentence_en": "The news can **affect** her; the **effect** lasts.",
                    "sentence_zh": "消息会影响她，影响持续。",
                    "tip": "affect 动 effect 名。",
                }]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-sc", title="场景")
        progress: list[tuple[float, str]] = []

        async def record_progress(_task, percent, stage):
            progress.append((percent, stage))

        monkeypatch.setattr(
            "app.tasks.manager.task_manager.update_progress", record_progress
        )
        asyncio.run(run_book_scenes(b.id, task))
        db.expire_all()
        scenes = json.loads(db.get(VocabularyBook, b.id).scenes_json)
        assert len(scenes) == 1 and "**affect**" in scenes[0]["sentence_en"]
        assert progress[0][0] == 5.0
        assert [round(p) for p, _ in progress] == [5, 10, 80, 90, 100]
        assert "生成场景块 1/1" in progress[1][1]


class TestIncrementalAnalysis:
    """增量分析/场景（导入新词后）：老组 id 稳定不打乱、新词并入、零新词零 LLM。"""

    def _seed(self, db, name="增量本", words=("affect", "effect")):
        from app.services.vocabulary_service import create_book

        b = create_book(db, name)
        for w in words:
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        return b

    def test_merge_into_old_keeps_ids_and_drops_noteless_new(self):
        old = [
            {"id": "g1", "type": "similar_spelling", "words": ["affect", "effect"],
             "note": "拼写相近（本地算法）"},
        ]
        fresh = [
            {"type": "similar_spelling", "words": ["effect", "infect"], "note": "x"},
            {"type": "similar_spelling", "words": ["brandnew"], "note": ""},  # 无 note 新组丢弃
        ]
        out = _merge_into_old(old, fresh)
        assert len(out) == 1
        assert out[0]["id"] == "g1"  # 老组 id 不动
        assert out[0]["words"] == ["affect", "effect", "infect"]  # 新词并入
        assert out[0]["note"] == "拼写相近（本地算法）"  # 老组 note 保留

    def test_incremental_no_new_words_zero_llm(self, db, monkeypatch):
        """增量模式且无新词：不调 LLM，分析保持原样。"""
        b = self._seed(db)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近（本地算法）"}],
            "llm": [],
        })
        db.commit()
        calls = []

        def fake_provider():
            calls.append(1)
            raise AssertionError("无新词时不应调 LLM")

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", fake_provider
        )
        task = TaskInfo(id="t-inc-noop", title="增量分析")
        asyncio.run(run_book_analysis(b.id, task, incremental=True))
        assert calls == []
        db.expire_all()
        result = json.loads(db.get(VocabularyBook, b.id).analysis_json)
        assert result["spelling"][0]["words"] == ["affect", "effect"]
        assert result["spelling"][0]["id"] == "g1"  # 无新词也补全稳定 id

    def test_incremental_merges_new_word_via_llm(self, db, monkeypatch):
        """增量：老组原样保留，LLM 把新词并入已有组（按词集交集定位）。"""
        from app.services.llm.base import LLMResponse

        b = self._seed(db)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近（本地算法）"}],
            "llm": [{"type": "similar_meaning", "words": ["affect", "effect"],
                     "note": "affect 动 effect 名"}],
        })
        db.commit()
        entry = _word(db, "influence")
        vocabulary_service.add_word_to_book(db, b.id, entry.id)

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                # 新词 influence 并入已有同义组（words 含老词 affect 作定位）
                return LLMResponse(content=json.dumps([
                    {"type": "similar_meaning", "words": ["influence", "affect"], "note": ""}
                ]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-inc", title="增量分析")
        asyncio.run(run_book_analysis(b.id, task, incremental=True))
        db.expire_all()
        result = json.loads(db.get(VocabularyBook, b.id).analysis_json)
        llm = result["llm"]
        assert len(llm) == 1  # 没有凭空多组
        assert set(llm[0]["words"]) == {"affect", "effect", "influence"}
        assert llm[0]["note"] == "affect 动 effect 名"  # 老组说明保留
        # 组 id 全局唯一（老组保留 + 新组跳过占用号）
        all_ids = [g["id"] for g in result["spelling"] + llm]
        assert len(all_ids) == len(set(all_ids)) == 2

    def test_ensure_group_ids_skips_occupied_cross_array(self):
        """合并后新组取号必须跳过另一数组已占用的 id（真实事故：拼写新组抢 llm 的号）。"""
        from app.services.vocabulary_analysis import _ensure_group_ids

        sp = [{"id": "g1", "words": ["a", "b"]}, {"words": ["b", "c"]}]  # 缺 id 的新组
        llm = [{"id": "g2", "words": ["x", "y"]}]
        taken = {g["id"] for arr in (sp, llm) for g in arr if g.get("id")}
        _ensure_group_ids(sp, 1, taken)
        _ensure_group_ids(llm, len(sp) + 1, taken)
        assert [g["id"] for g in sp] == ["g1", "g3"]  # g2 已被 llm 占用 → 跳过
        assert llm[0]["id"] == "g2"

    def test_group_scenes_append_with_group_id(self, db, monkeypatch):
        """单组「场景造句」：只为指定组生成、追加到已有场景、场景带 group_id。"""
        from app.services.llm.base import LLMResponse

        b = self._seed(db, words=("affect", "effect", "hatch", "brood"))
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近（本地算法）"}],
            "llm": [{"type": "similar_meaning", "words": ["hatch", "brood"],
                     "note": "孵化主题"}],
        })
        b.scenes_json = json.dumps([{
            "words": ["affect", "effect"], "sentence_en": "Old scene **affect**.",
            "sentence_zh": "旧场景。", "tip": "旧",
        }])
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([{
                    "words": ["hatch", "brood"],
                    "sentence_en": "New scene **hatch** **brood**.",
                    "sentence_zh": "新场景。", "tip": "新",
                }]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-gs", title="场景造句")
        asyncio.run(run_book_scenes(b.id, task, only_groups=["g2"]))
        db.expire_all()
        scenes = json.loads(db.get(VocabularyBook, b.id).scenes_json)
        assert len(scenes) == 2  # 追加，不覆盖旧场景
        assert scenes[1]["sentence_en"].startswith("New scene")
        assert scenes[1]["group_id"] == "g2"  # 来源组锚点（词集交集最大组）

    def test_scenes_dedup_same_wordset(self, db, monkeypatch):
        """同一词集只保留一条场景：拼写组与意思组都用 {affect,effect} 时，第二次造句
        不应再堆积一条近乎重复的场景（回归：第二个和第一个重复）。"""
        from app.services.llm.base import LLMResponse

        b = self._seed(db)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近（本地算法）"}],
            "llm": [{"type": "similar_meaning", "words": ["affect", "effect"],
                     "note": "affect 动 effect 名"}],
        })
        b.scenes_json = json.dumps([{
            "words": ["affect", "effect"], "sentence_en": "Old scene **affect**.",
            "sentence_zh": "旧场景。", "tip": "旧",
        }])
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([{
                    "words": ["affect", "effect"],
                    "sentence_en": "Different wording **effect** **affect**.",
                    "sentence_zh": "换个说法。", "tip": "新",
                }]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-dedup", title="场景造句")
        asyncio.run(run_book_scenes(b.id, task, only_groups=["g2"]))
        db.expire_all()
        scenes = json.loads(db.get(VocabularyBook, b.id).scenes_json)
        assert len(scenes) == 1  # 同词集 → 去重，不追加近乎重复的场景
        assert scenes[0]["sentence_en"].startswith("Old scene")

    def test_incremental_scenes_only_for_uncovered_groups(self, db, monkeypatch):
        """增量场景：场景已覆盖的组不再生成（零 LLM）。"""
        b = self._seed(db)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近（本地算法）"}],
            "llm": [],
        })
        b.scenes_json = json.dumps([{
            "words": ["affect", "effect"], "sentence_en": "Covered **affect**.",
            "sentence_zh": "已覆盖。", "tip": "旧",
        }])
        db.commit()
        calls = []

        def fake_provider():
            calls.append(1)
            raise AssertionError("已覆盖的组不应再生成")

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", fake_provider
        )
        task = TaskInfo(id="t-inc-sc", title="增量场景")
        asyncio.run(run_book_scenes(b.id, task, incremental=True))
        assert calls == []
        db.expire_all()
        assert len(json.loads(db.get(VocabularyBook, b.id).scenes_json)) == 1


class TestOcrImport:
    def test_parse_two_columns_logic(self):
        """两列解析纯逻辑（不用真 OCR）：左英文右中文成行，单列行/非英文行跳过。"""
        from app.services.vocabulary_ocr_import import parse_two_columns

        items = [
            (10.0, 100.0, "apple", 0.95), (10.0, 500.0, "苹果", 0.9),
            (60.0, 100.0, "run", 0.92), (60.0, 500.0, "跑；运行", 0.88),
            (110.0, 300.0, "页眉标题", 0.9),          # 无英文左列 → 跳过
            (160.0, 100.0, "effect", 0.7),            # 缺释义 → 保留（meaning 空）
            (160.0, 500.0, "下次复习：17天后>", 0.95), # 复习信息不是释义 → 置空
            (210.0, 100.0, "affect", 0.93), (210.0, 500.0, "影响", 0.91),
        ]
        out = parse_two_columns(items)
        words = [r["word"] for r in out]
        assert words == ["apple", "run", "effect", "affect"]
        assert out[0]["meaning"] == "苹果"
        assert out[1]["low_confidence"] is False  # run 行 min(0.92, 0.88)=0.88 ≥ 阈值 0.85
        assert out[2]["word"] == "effect" and out[2]["meaning"] == ""  # 复习信息置空释义
        assert out[2]["low_confidence"] is True   # effect 行 min(0.7, 0.95)=0.7 < 0.85
        assert out[3]["low_confidence"] is False  # affect 行 min=0.91

    def test_ai_review_marks_suspicious_ocr_word(self):
        """批量 AI 校验标出 OCR 碎片，其余词条不受影响。"""
        from app.services.llm.base import LLMResponse
        from app.services.vocabulary_ocr_review import review_ocr_words

        class FakeProvider:
            name = "mock"

            def chat(self, *args, **kwargs):
                return LLMResponse(content=json.dumps([
                    {"word": "su bstitute", "suggestion": "substitute", "reason": "误插空格"}
                ]))

        items = [
            {"word": "su bstitute", "meaning": "", "confidence": 0.9},
            {"word": "apple", "meaning": "苹果", "confidence": 0.99},
        ]
        out = review_ocr_words(items, FakeProvider())
        assert out[0]["ai_suspicious"] is True
        assert out[0]["ai_suggestion"] == "substitute"
        assert "ai_suspicious" not in out[1]

    @pytest.mark.slow
    def test_synthetic_image_full_chain(self, tmp_path):
        """合成仿百词斩长图 → 真实 PaddleOCR → 解析准确率 ≥ 90%（首次跑需下载模型，较慢）。"""
        import os

        # paddle 环境变量必须在 paddle 首次 import 前设置（oneDNN bug 规避，同 ocr.py）
        os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")
        pytest.importorskip("paddleocr")
        from PIL import Image, ImageDraw, ImageFont

        from app.services.vocabulary_ocr_import import recognize_long_image

        font_en = "C:/Windows/Fonts/arial.ttf"
        font_zh = "C:/Windows/Fonts/msyh.ttc"  # 中文必须 CJK 字体（arial 无汉字字形→画成豆腐块）
        try:
            font = ImageFont.truetype(font_en, 28)
            font_cjk = ImageFont.truetype(font_zh, 28)
        except OSError:
            pytest.skip("无 arial.ttf/msyh.ttc 字体")

        pairs = [
            ("apple", "苹果"), ("run", "跑；运行"), ("affect", "影响"), ("effect", "效果；影响"),
            ("hatch", "孵化"), ("determination", "决心"), ("journey", "旅程"), ("courage", "勇气"),
            ("brave", "勇敢的"), ("seldom", "很少"), ("novel", "小说；新颖的"), ("adapt", "适应"),
            ("brief", "简短的"), ("clarify", "澄清"), ("deliver", "交付"), ("effort", "努力"),
        ]
        row_h = 64
        img = Image.new("RGB", (900, row_h * len(pairs) + 40), "white")
        draw = ImageDraw.Draw(img)
        for i, (w, m) in enumerate(pairs):
            y = 20 + i * row_h
            draw.text((60, y), w, fill="black", font=font)
            draw.text((450, y), m, fill="black", font=font_cjk)
        img_path = tmp_path / "baicizhan.png"
        img.save(img_path)

        out = recognize_long_image(str(img_path))
        got = {r["word"].lower(): r["meaning"] for r in out}
        hit = sum(1 for w, m in pairs if w in got and m[:2] in got[w])
        accuracy = hit / len(pairs)
        print(f"OCR 导入准确率: {accuracy:.0%}（{hit}/{len(pairs)}）", got)
        assert accuracy >= 0.9, f"识别准确率 {accuracy:.0%} 不达标：{got}"


class TestSceneKind:
    def test_passage_kind_parsed(self):
        from app.services.vocabulary_analysis import _parse_scenes_json

        content = json.dumps([
            {"kind": "passage", "words": ["hatch", "brood"],
             "sentence_en": "The hen would **brood** until the chicks **hatch**.",
             "sentence_zh": "母鸡孵着蛋直到小鸡破壳。", "tip": "brood 守孵，hatch 破壳。"},
            {"kind": "sentence", "words": ["affect", "effect"],
             "sentence_en": "A", "sentence_zh": "B", "tip": "C"},
            {"words": ["run"],  # 缺 kind → 默认 sentence
             "sentence_en": "A", "sentence_zh": "B", "tip": "C"},
            {"kind": "bogus", "words": ["x", "y"],  # 非法 kind → 归 sentence
             "sentence_en": "A", "sentence_zh": "B", "tip": "C"},
        ])
        out = _parse_scenes_json(content, {"hatch", "brood", "affect", "effect", "x", "y", "run"})
        assert out[0]["kind"] == "passage"
        assert out[1]["kind"] == "sentence"
        assert out[2]["kind"] == "sentence"
        assert out[3]["kind"] == "sentence"

    def test_truncated_json_salvaged(self):
        """截断/夹带坏行的响应：打捞完整对象，丢弃坏尾（Sider 长输出实测场景）。"""
        from app.services.vocabulary_analysis import _parse_scenes_json

        good1 = {"kind": "sentence", "words": ["hatch"],
                 "sentence_en": "A", "sentence_zh": "B", "tip": "C"}
        good2 = {"kind": "passage", "words": ["brood"],
                 "sentence_en": "D", "sentence_zh": "E", "tip": "F"}
        content = json.dumps([good1, good2])
        truncated = content[:-40]  # 切掉 good2 尾部与数组收尾 → 整体 json.loads 必失败
        out = _parse_scenes_json(truncated, {"hatch", "brood"})
        assert len(out) == 1 and out[0]["words"] == ["hatch"]


class TestAssocSearch:
    """联想搜索端点：候选词限定词表、关系白名单、幻觉词/查询词过滤、去重。"""

    def _seed(self, db, name="联想本", words=("abandon", "quit", "desert", "retain")):
        from app.services.vocabulary_service import create_book

        b = create_book(db, name)
        for w in words:
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        return b

    def test_assoc_search_filters_and_whitelists(self, db, monkeypatch):
        """幻觉词/非法关系/空 reason/重复/查询词本身全部过滤，返回合法关联词。"""
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.llm.base import LLMResponse

        b = self._seed(db)
        _word(db, "global_only")  # 全局存在但不在本子 → 候选池外，必须被过滤

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([
                    {"word": "quit", "relation": "synonym", "reason": "都是‘放弃’"},
                    {"word": "global_only", "relation": "synonym", "reason": "候选池外的词"},
                    {"word": "desert", "relation": "bogus", "reason": "非法关系"},
                    {"word": "retain", "relation": "antonym", "reason": "反义：保留"},
                    {"word": "QUIT", "relation": "related", "reason": "大小写重复"},
                    {"word": "abandon", "relation": "synonym", "reason": "查询词本身"},
                ]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        with TestClient(app) as client:
            r = client.post("/vocabulary/assoc-search",
                            json={"query": "abandon", "book_id": b.id})
        assert r.status_code == 200
        suggs = r.json()["suggestions"]
        assert [s["word"] for s in suggs] == ["quit", "retain"]
        assert suggs[0]["relation"] == "synonym"

    def test_assoc_search_no_words_zero_llm(self, db, monkeypatch):
        """空候选池：直接返回空，不调 LLM。"""
        from fastapi.testclient import TestClient
        from app.main import app

        b = self._seed(db, words=())

        def fake_provider():
            raise AssertionError("空候选池不应调 LLM")

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", fake_provider
        )
        with TestClient(app) as client:
            r = client.post("/vocabulary/assoc-search",
                            json={"query": "abandon", "book_id": b.id})
        assert r.status_code == 200
        assert r.json() == {"query": "abandon", "suggestions": []}

    def test_assoc_search_missing_book_404(self, db):
        from fastapi.testclient import TestClient
        from app.main import app

        with TestClient(app) as client:
            r = client.post("/vocabulary/assoc-search",
                            json={"query": "abandon", "book_id": 9999})
        assert r.status_code == 404

    def test_assoc_search_blank_query_422(self, db):
        from fastapi.testclient import TestClient
        from app.main import app

        with TestClient(app) as client:
            r = client.post("/vocabulary/assoc-search", json={"query": "", "book_id": None})
        assert r.status_code == 422


class TestCustomScenes:
    """自定义场景：选组（必含+配比贪心）、参数校验、输出质量把关、与全量场景分存。"""

    def _groups(self):
        g = []
        for i in range(1, 13):
            t = "similar_spelling" if i <= 3 else ("related" if i <= 8 else "similar_meaning")
            g.append({"id": f"g{i}", "type": t,
                      "words": [f"w{i}a", f"w{i}b"], "note": f"组{i}"})
        return g

    def test_select_custom_groups_greedy_ratio(self):
        """12 组（拼写3/主题5/同义4），选 6 组、配比 40/30/30 → 类型数贴近期望。"""
        from app.services.vocabulary_analysis import _select_custom_groups

        selected, config = _select_custom_groups(
            self._groups(), 6,
            {"similar_meaning": 40, "related": 30, "similar_spelling": 30},
            ["g12"],  # 必含一个同义组
        )
        assert config["group_ids"][0] == "g12"
        assert len(selected) == 6
        counts = config["picked_counts"]
        # 期望 6 组：拼写 1.8 / 主题 1.8 / 同义 2.4 → 贪心最接近的整数解 2/2/2
        assert counts["similar_spelling"] == 2
        assert counts["related"] == 2
        assert counts["similar_meaning"] == 2

    def test_select_custom_groups_limits(self):
        from app.services.vocabulary_analysis import (
            CUSTOM_MAX_GROUPS,
            _select_custom_groups,
        )
        import pytest as _pytest

        groups = self._groups()
        with _pytest.raises(ValueError, match="1~60"):
            _select_custom_groups(groups, 0, {"similar_meaning": 100}, [])
        with _pytest.raises(ValueError, match="1~60"):
            _select_custom_groups(groups, CUSTOM_MAX_GROUPS + 1,
                                  {"similar_meaning": 100}, [])
        with _pytest.raises(ValueError, match="合计必须等于 100"):
            _select_custom_groups(groups, 3,
                                  {"similar_meaning": 50, "related": 40}, [])
        with _pytest.raises(ValueError, match="未知组类型"):
            _select_custom_groups(groups, 3, {"bogus": 100}, [])
        with _pytest.raises(ValueError, match="必含组不存在"):
            _select_custom_groups(groups, 3, {"similar_meaning": 100}, ["g99"])
        with _pytest.raises(ValueError, match="超过组数上限"):
            _select_custom_groups(groups, 2, {"similar_meaning": 100}, ["g1", "g2", "g3"])

    def test_run_custom_scenes_pipeline(self, db, monkeypatch):
        """全链：选组 → LLM 出一个聚合场景容纳全部选中组 → 写 custom_scenes_json（不碰 scenes_json）。"""
        from app.services.llm.base import LLMResponse
        from app.services.vocabulary_analysis import run_book_custom_scenes

        b = vocabulary_service.create_book(db, "自定义本")
        for w in ("affect", "effect", "hatch", "brood", "run", "jog"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近"}],
            "llm": [
                {"type": "similar_meaning", "words": ["run", "jog"], "note": "跑"},
                {"type": "related", "words": ["hatch", "brood"], "note": "孵化"},
            ],
        })
        b.scenes_json = json.dumps([{
            "words": ["affect", "effect"], "sentence_en": "Old **affect**.",
            "sentence_zh": "旧场景", "tip": "旧",
        }])
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                # 一个聚合场景，词来自 3 个组
                return LLMResponse(content=json.dumps({
                    "words": ["affect", "jog", "hatch"],
                    "sentence_en": "Running **affect**s how you **jog**, "
                                   "and hens **hatch**.",
                    "sentence_zh": "聚合场景", "kind": "passage", "tip": "串记",
                }))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-cs", title="自定义场景")
        asyncio.run(run_book_custom_scenes(
            b.id, task, 3, {"similar_meaning": 34, "related": 33, "similar_spelling": 33},
            ["g1"],
        ))
        db.expire_all()
        book = db.get(VocabularyBook, b.id)
        payload = json.loads(book.custom_scenes_json)
        assert payload["config"]["group_ids"][0] == "g1"  # 必含组最先
        # 一个聚合场景：group_ids 由词集交集本地计算，覆盖全部 3 组
        scene = payload["scene"]
        assert scene["group_ids"] == ["g1", "g2", "g3"]
        assert set(scene["words"]) == {"affect", "jog", "hatch"}
        assert scene["kind"] == "passage"
        assert payload["coverage"]["uncovered_group_ids"] == []
        assert payload["coverage"]["required_uncovered"] == []
        # 全量场景不受影响
        assert json.loads(book.scenes_json)[0]["sentence_en"].startswith("Old")

    def test_run_custom_scenes_coverage_honest(self, db, monkeypatch):
        """LLM 漏组/夹带组外词：组外词剔除，未覆盖组（含必含缺口）如实进 coverage。"""
        from app.services.llm.base import LLMResponse
        from app.services.vocabulary_analysis import run_book_custom_scenes

        b = vocabulary_service.create_book(db, "覆盖本")
        for w in ("affect", "effect", "hatch", "brood", "run", "jog", "stray"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写相近"}],
            "llm": [
                {"type": "similar_meaning", "words": ["run", "jog"], "note": "跑"},
                {"type": "related", "words": ["hatch", "brood"], "note": "孵化"},
            ],
        })
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                # 只用 g1 的词，漏掉 g2/g3（g3 是必含组）；还夹带组外词 stray
                return LLMResponse(content=json.dumps({
                    "words": ["affect", "stray"],
                    "sentence_en": "The **affect** is a stray.",
                    "sentence_zh": "漏组场景", "kind": "sentence", "tip": "漏",
                }))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-cov", title="自定义场景")
        asyncio.run(run_book_custom_scenes(
            b.id, task, 3, {"similar_meaning": 34, "related": 33, "similar_spelling": 33},
            ["g3"],
        ))
        db.expire_all()
        payload = json.loads(db.get(VocabularyBook, b.id).custom_scenes_json)
        # 组外词剔除；覆盖组按词集交集本地计算（不采信 LLM）
        assert payload["scene"]["words"] == ["affect"]
        assert payload["scene"]["group_ids"] == ["g1"]
        assert set(payload["coverage"]["uncovered_group_ids"]) == {"g2", "g3"}
        assert payload["coverage"]["required_uncovered"] == ["g3"]

    def test_run_custom_scenes_invalid_output(self, db, monkeypatch):
        """LLM 输出不可解析：scene=null，coverage 全未覆盖，如实写回。"""
        from app.services.llm.base import LLMResponse
        from app.services.vocabulary_analysis import run_book_custom_scenes

        b = vocabulary_service.create_book(db, "坏输出本")
        for w in ("affect", "effect"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        b.analysis_json = json.dumps({
            "spelling": [{"type": "similar_spelling", "words": ["affect", "effect"],
                          "note": "拼写"}],
        })
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content="抱歉，我无法生成场景。")

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-bad", title="自定义场景")
        asyncio.run(run_book_custom_scenes(
            b.id, task, 1, {"similar_spelling": 100}, [],
        ))
        db.expire_all()
        payload = json.loads(db.get(VocabularyBook, b.id).custom_scenes_json)
        assert payload["scene"] is None
        assert payload["coverage"]["covered_group_ids"] == []
        assert payload["coverage"]["uncovered_group_ids"] == ["g1"]

    def test_custom_scenes_endpoint_validation(self, db):
        """配比合计≠100 → 400；本子不存在 → 404。"""
        from fastapi.testclient import TestClient
        from app.main import app

        b = vocabulary_service.create_book(db, "自定义校验本")
        with TestClient(app) as client:
            r = client.post(f"/vocabulary/books/{b.id}/custom-scenes",
                            json={"group_count": 4,
                                  "ratios": {"similar_meaning": 60}})
            assert r.status_code == 400
            r = client.post("/vocabulary/books/9999/custom-scenes",
                            json={"group_count": 4,
                                  "ratios": {"similar_meaning": 100}})
            assert r.status_code == 404


class TestFavoriteScenes:
    """收藏自定义场景 + 生成时避开收藏组（模块 3c 收藏）。"""

    def test_favorited_group_ids(self):
        from app.services.vocabulary_analysis import _favorited_group_ids

        class Book:
            favorite_scenes_json = json.dumps([
                {"group_ids": ["g1", "g2"], "words": ["a"]},
                {"group_ids": ["g2", "g3"], "words": ["b"]},
                {"group_id": "g5", "words": ["c"]},
            ])

        assert _favorited_group_ids(Book()) == {"g1", "g2", "g3", "g5"}

        class Empty:
            favorite_scenes_json = None

        assert _favorited_group_ids(Empty()) == set()

    def test_favorite_and_unfavorite_endpoints(self, db):
        from fastapi.testclient import TestClient
        from app.main import app

        b = vocabulary_service.create_book(db, "收藏本")
        b.custom_scenes_json = json.dumps({
            "config": {},
            "scene": {
                "kind": "passage", "words": ["affect", "effect"],
                "sentence_en": "Lack **affect**; the **effect**.",
                "sentence_zh": "缺觉影响。", "tip": "动/名",
                "group_ids": ["g1", "g2"],
            },
        })
        db.commit()

        with TestClient(app) as client:
            r = client.post(f"/vocabulary/books/{b.id}/custom-scenes/favorite")
            assert r.status_code == 200 and r.json()["favorited"] is True
            r2 = client.post(f"/vocabulary/books/{b.id}/custom-scenes/favorite")
            assert r2.status_code == 200 and r2.json()["favorited"] is False
            assert r2.json()["count"] == 1

            got = client.get(f"/vocabulary/books/{b.id}/analysis").json()
            assert len(got["favorites"]) == 1
            assert got["favorites"][0]["group_ids"] == ["g1", "g2"]

            d = client.delete(f"/vocabulary/books/{b.id}/favorite-scenes/0")
            assert d.status_code == 200 and d.json()["count"] == 0

    def test_run_book_scenes_skips_favorited_groups(self, db, monkeypatch):
        from app.services.llm.base import LLMResponse

        b = vocabulary_service.create_book(db, "收藏避开本")
        for w in ("affect", "effect", "hatch"):
            entry = _word(db, w)
            vocabulary_service.add_word_to_book(db, b.id, entry.id)
        b.analysis_json = json.dumps({
            "spelling": [
                {"type": "similar_spelling", "words": ["affect", "effect"], "note": "n1", "id": "g1"},
                {"type": "similar_spelling", "words": ["hatch"], "note": "n2", "id": "g2"},
            ],
            "llm": [],
        })
        b.favorite_scenes_json = json.dumps([{
            "words": ["affect", "effect"], "sentence_en": "x", "sentence_zh": "y", "tip": "z",
            "group_ids": ["g1"],
        }])
        db.commit()

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content=json.dumps([{
                    "words": ["hatch"], "sentence_en": "A **hatch**.",
                    "sentence_zh": "破壳。", "tip": "t",
                }]))

        monkeypatch.setattr(
            "app.services.llm.factory.create_default_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-fav", title="场景")
        asyncio.run(run_book_scenes(b.id, task))
        db.expire_all()
        scenes = json.loads(db.get(VocabularyBook, b.id).scenes_json)
        words = {w for s in scenes for w in s["words"]}
        assert "hatch" in words
        assert "affect" not in words and "effect" not in words


class TestSceneWordAnalysis:
    """逐词场景解析（word_analysis）：点击句中单词展示该词及同组词的场景解析。"""

    def test_scene_word_analysis_extracted(self):
        from app.services.vocabulary_analysis import _parse_scenes_json

        scenes = _parse_scenes_json(json.dumps([{
            "words": ["affect", "effect"],
            "sentence_en": "The news can **affect** her.",
            "sentence_zh": "消息会影响她。",
            "tip": "affect 动 effect 名。",
            "word_analysis": {"affect": "这里是动作", "effect": "这里是结果", "ghost": "幻觉词"},
        }]), {"affect", "effect"})
        assert scenes[0]["word_analysis"] == {"affect": "这里是动作", "effect": "这里是结果"}

    def test_custom_scene_word_analysis(self):
        from app.services.vocabulary_analysis import _parse_custom_scene

        groups = [{"id": "g1", "type": "similar_meaning", "words": ["affect", "effect"]}]
        scene = _parse_custom_scene(json.dumps({
            "kind": "sentence", "words": ["affect", "effect"],
            "sentence_en": "**affect** / **effect**.", "sentence_zh": "影响。", "tip": "t",
            "word_analysis": {"affect": "动作", "effect": "结果"},
        }), {"affect", "effect"}, groups)
        assert scene["word_analysis"] == {"affect": "动作", "effect": "结果"}

    def test_fill_word_analysis_repairs_missing(self):
        from app.services.llm.base import LLMResponse
        from app.services.vocabulary_analysis import _fill_word_analysis

        class FakeProvider:
            name = "mock"

            def chat(self, *a, **k):
                return LLMResponse(content='{"word_analysis": {"affect": "动作", "effect": "结果"}}')

        wa = _fill_word_analysis(
            {"words": ["affect", "effect"], "sentence_en": "**affect** / **effect**",
             "sentence_zh": "影响。"},
            FakeProvider(),
        )
        assert wa == {"affect": "动作", "effect": "结果"}
