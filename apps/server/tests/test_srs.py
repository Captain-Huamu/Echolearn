"""阶段 7 单测：SM-2 算法、分数映射、到期查询、自动建卡、生词本导出。"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, DictationAttempt, ReviewCard, Segment, SegmentText, SubtitleTrack, Video, VocabularyWord
from app.services import vocabulary_service
from app.services.srs import service as srs
from app.services.srs.sm2 import review, score_to_quality

NOW = datetime(2026, 10, 14, 12, 0, 0)

# ---------- SM-2 算法 ----------

class TestSM2:
    def test_interval_progression(self):
        """interval 序列：1 → 6 → ×EF。"""
        s1 = review(4, now=NOW)
        assert s1["interval"] == 1 and s1["repetitions"] == 1
        assert s1["due_at"] == NOW + timedelta(days=1)

        s2 = review(4, s1["ease_factor"], s1["interval"], s1["repetitions"], now=NOW)
        assert s2["interval"] == 6 and s2["repetitions"] == 2

        s3 = review(4, s2["ease_factor"], s2["interval"], s2["repetitions"], now=NOW)
        # EF 随 quality=4 略降（-0.14），interval = round(6 × EF)
        assert s3["interval"] == round(6 * s3["ease_factor"])
        assert s3["repetitions"] == 3

    def test_quality5_increases_ef(self):
        s = review(5, now=NOW)
        assert s["ease_factor"] > 2.5

    def test_quality3_slightly_decreases_ef(self):
        s = review(3, now=NOW)
        assert s["ease_factor"] < 2.5
        assert s["interval"] == 1 and s["repetitions"] == 1

    def test_quality_below3_resets(self):
        """quality < 3：重置 repetitions 与 interval（重来）。"""
        s = review(2, ease_factor=2.5, interval=30, repetitions=5, now=NOW)
        assert s["repetitions"] == 0
        assert s["interval"] == 1

    def test_ef_floor(self):
        """连续低分时 EF 不低于 1.3。"""
        ef = 2.5
        for _ in range(10):
            s = review(0, ef, 1, 0, now=NOW)
            ef = s["ease_factor"]
        assert ef == 1.3

    def test_quality_range_validation(self):
        with pytest.raises(ValueError):
            review(6, now=NOW)

class TestScoreToQuality:
    @pytest.mark.parametrize("score,expected", [
        (100, 5), (95, 5), (94.9, 4), (80, 4), (79.9, 3), (60, 3), (59.9, 0), (0, 0),
    ])
    def test_boundaries(self, score, expected):
        assert score_to_quality(score) == expected

# ---------- 复习卡联动与到期查询 ----------

@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/srs.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()

def _seed(db):
    video = Video(title="复习测试", source_type="local")
    db.add(video)
    db.flush()
    track = SubtitleTrack(video_id=video.id, kind="en_original", language="en",
                          source="embedded", file_path="x")
    db.add(track)
    db.flush()
    seg = Segment(video_id=video.id, index=0, start=0.0, end=3.0)
    db.add(seg)
    db.flush()
    db.add(SegmentText(segment_id=seg.id, track_id=track.id, text="Hello world."))
    db.commit()
    return video.id, seg.id

class TestCardLifecycle:
    def test_low_score_auto_creates_card(self, db_session):
        """低分提交自动建卡；高分不建。"""
        _, seg_id = _seed(db_session)
        assert srs.upsert_segment_card(db_session, seg_id, 95.0) is None
        card = srs.upsert_segment_card(db_session, seg_id, 55.0)
        assert card is not None
        assert card.repetitions == 0  # quality 0 → 重置
        assert card.interval == 1

    def test_answer_pushes_due_date(self, db_session):
        """答题后 due_at 正确推迟。"""
        _, seg_id = _seed(db_session)
        card = srs.upsert_segment_card(db_session, seg_id, 50.0)
        assert card.due_at <= datetime.now() + timedelta(days=2)
        updated = srs.answer_card(db_session, card.id, score=97.0)  # quality 5
        assert updated.repetitions == 1
        assert updated.due_at > datetime.now() + timedelta(hours=12)

    def test_word_and_segment_cards_coexist(self, db_session):
        """单词卡与句子卡并存，到期查询返回两类。"""
        _, seg_id = _seed(db_session)
        srs.upsert_segment_card(db_session, seg_id, 40.0)
        word = VocabularyWord(word="apple", phonetic="/ˈæpl/", meaning="n. 苹果")
        db_session.add(word)
        db_session.commit()
        srs.create_word_card(db_session, word.id)

        due = srs.get_due_cards(db_session)
        assert len(due) == 2
        types = {c["type"] for c in due}
        assert types == {"segment", "word"}
        word_card = next(c for c in due if c["type"] == "word")
        assert word_card["word"]["meaning"] == "n. 苹果"

    def test_due_api_includes_type_and_last_score(self, db_session):
        """复习列表 API 给窗格卡片提供类型与上次分数字段。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        _, seg_id = _seed(db_session)
        srs.upsert_segment_card(db_session, seg_id, 42.0)
        db_session.add(DictationAttempt(
            segment_id=seg_id, user_input="Hello", reference_track="en_original", score=42.0,
        ))
        word = VocabularyWord(word="apple", meaning="苹果")
        db_session.add(word)
        db_session.commit()
        srs.create_word_card(db_session, word.id)

        def override_db():
            yield db_session

        app.dependency_overrides[get_db] = override_db
        try:
            response = TestClient(app).get("/review/due")
        finally:
            app.dependency_overrides.clear()
        assert response.status_code == 200
        cards = response.json()["cards"]
        assert {c["type"] for c in cards} == {"segment", "word"}
        segment = next(c for c in cards if c["type"] == "segment")
        word_card = next(c for c in cards if c["type"] == "word")
        assert segment["last_score"] == 42.0
        assert word_card["last_score"] is None
        assert segment["context"] == {
            "video_id": segment["segment"]["video_id"],
            "video_title": "复习测试",
            "segment_id": segment["segment"]["id"],
            "segment_index": 0,
        }
        assert word_card["context"] is None

    def test_future_card_not_due(self, db_session):
        """未到期的卡不出现在 due 列表。"""
        _, seg_id = _seed(db_session)
        card = srs.upsert_segment_card(db_session, seg_id, 40.0)
        srs.answer_card(db_session, card.id, quality=5)  # interval=1 天
        assert srs.get_due_cards(db_session) == []

    def test_due_api_filters_type_and_error_type(self, db_session):
        """复习窗格筛选：type=word + error_type=spelling 只返回拼写错误词卡。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        _, seg_id = _seed(db_session)
        srs.upsert_segment_card(db_session, seg_id, 40.0)
        spelling = VocabularyWord(word="apple", meaning="苹果")
        missing = VocabularyWord(word="world", meaning="世界")
        db_session.add_all([spelling, missing])
        db_session.commit()
        c1 = srs.create_word_card(db_session, spelling.id)
        c2 = srs.create_word_card(db_session, missing.id)
        c1.error_type = "spelling"
        c2.error_type = "missing"
        db_session.commit()

        app.dependency_overrides[get_db] = lambda: db_session
        try:
            client = TestClient(app)
            words = client.get("/review/due?type=word").json()["cards"]
            spelling_cards = client.get("/review/due?type=word&error_type=spelling").json()["cards"]
        finally:
            app.dependency_overrides.clear()
        assert len(words) == 2
        assert [c["word"]["word"] for c in spelling_cards] == ["apple"]

    @pytest.mark.parametrize("quality,expected_repetitions", [(5, 1), (3, 1), (0, 0)])
    def test_recall_self_grade_quality_mapping(self, db_session, quality, expected_repetitions):
        """回溯回忆：记住了/模糊/没记住分别按 quality 5/3/0 推进 SM-2。"""
        word = VocabularyWord(word="recall")
        db_session.add(word)
        db_session.commit()
        card = srs.create_word_card(db_session, word.id)
        updated = srs.answer_card(db_session, card.id, quality=quality)
        assert updated.repetitions == expected_repetitions
        assert updated.interval == 1

    def test_error_type_from_diff_and_backfill_idempotent(self, db_session):
        """错词按 diff 分为拼写错误/没听出来；回填可重复执行。"""
        import json

        _, seg_id = _seed(db_session)
        spelling_word = VocabularyWord(word="apple", context_segment_id=seg_id)
        missing_word = VocabularyWord(word="world", context_segment_id=seg_id)
        db_session.add_all([spelling_word, missing_word])
        db_session.commit()
        spelling_card = srs.create_word_card(db_session, spelling_word.id)
        missing_card = srs.create_word_card(db_session, missing_word.id)
        diff = [
            {"type": "wrong", "ref": "apple", "input": "banana"},
            {"type": "missing", "ref": "world", "input": None},
        ]
        assert srs.tag_words_from_diff(db_session, diff) == 2
        assert spelling_card.error_type == "spelling"
        assert missing_card.error_type == "missing"

        spelling_card.error_type = "unknown"
        missing_card.error_type = "unknown"
        db_session.add(DictationAttempt(
            segment_id=seg_id, user_input="banana", reference_track="en_original",
            score=50.0, diff_json=json.dumps(diff),
        ))
        db_session.commit()
        first = srs.backfill_error_types(db_session)
        assert first["changed"] == 2 and first["spelling"] == 1 and first["missing"] == 1
        second = srs.backfill_error_types(db_session)
        assert second["changed"] == 0 and second["unknown"] == 0

    def test_word_context_fallback_from_diff_history(self, db_session):
        """老错词缺少出处字段时，从历史听写 diff 反查最近位置。"""
        import json

        _, seg_id = _seed(db_session)
        db_session.add(DictationAttempt(
            segment_id=seg_id, user_input="banana", reference_track="en_original",
            score=50.0, diff_json=json.dumps([{"type": "wrong", "ref": "apple", "input": "banana"}]),
        ))
        word = VocabularyWord(word="apple")
        db_session.add(word)
        db_session.commit()
        srs.create_word_card(db_session, word.id)
        due = srs.get_due_cards(db_session)
        card = next(c for c in due if c["type"] == "word")
        assert card["context"]["segment_id"] == seg_id
        assert card["context"]["video_title"] == "复习测试"

    def test_delete_card_api(self, db_session):
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models.database import get_db

        _, seg_id = _seed(db_session)
        card = srs.upsert_segment_card(db_session, seg_id, 40.0)
        app.dependency_overrides[get_db] = lambda: db_session
        try:
            response = TestClient(app).delete(f"/review/cards/{card.id}")
        finally:
            app.dependency_overrides.clear()
        assert response.status_code == 200
        assert db_session.get(ReviewCard, card.id) is None

# ---------- 生词本导出 ----------

class TestVocabularyExport:
    def _seed_words(self, db):
        db.add(VocabularyWord(word="apple", phonetic="/ˈæpl/", meaning="n. 苹果", tags="fruit"))
        db.add(VocabularyWord(word="run", meaning="v. 跑"))
        db.commit()

    def test_csv_format(self, db_session):
        self._seed_words(db_session)
        content = vocabulary_service.export_csv(vocabulary_service.list_words(db_session))
        lines = content.strip().splitlines()
        assert lines[0].lstrip("﻿") == "word,phonetic,meaning,tags,mastery,context"
        assert len(lines) == 3
        # 同秒创建顺序不定，按内容找行
        apple = next(l for l in lines if l.startswith("apple,"))
        assert "apple,/ˈæpl/,n. 苹果,fruit,新词," in apple

    def test_anki_format(self, db_session):
        self._seed_words(db_session)
        content = vocabulary_service.export_anki(vocabulary_service.list_words(db_session))
        lines = content.strip().splitlines()
        assert len(lines) == 2
        fields = lines[0].split("\t")
        # 同秒创建顺序不定，按内容找行
        apple_line = next(l for l in lines if l.startswith("apple"))
        fields = apple_line.split("	")
        assert len(fields) == 3  # 正面 / 背面 / 标签
        assert fields[2] == "fruit"

    def test_search_and_tag_filter(self, db_session):
        self._seed_words(db_session)
        assert len(vocabulary_service.list_words(db_session, q="app")) == 1
        assert len(vocabulary_service.list_words(db_session, tag="fruit")) == 1
        assert vocabulary_service.list_words(db_session, q="xyz") == []

    def test_mastery_derivation(self, db_session):
        """掌握程度由复习卡 SM-2 状态推导。"""
        self._seed_words(db_session)
        word = db_session.scalar(
            select(VocabularyWord).where(VocabularyWord.word == "apple")
        )
        card = srs.create_word_card(db_session, word.id)
        # 连续答对 3 次 → 熟练
        for _ in range(3):
            srs.answer_card(db_session, card.id, quality=5)
        words = vocabulary_service.list_words(db_session)
        assert next(w for w in words if w["word"] == "apple")["mastery"] == "熟练"
        assert next(w for w in words if w["word"] == "run")["mastery"] == "新词"

    def test_lookup_without_llm_key_fails_loudly(self, db_session, monkeypatch):
        """LLM 未配置时查词报错而非静默。"""
        # lookup 走全局 SessionLocal（conftest 指向的临时库），确保表存在
        from app.models.database import engine

        Base.metadata.create_all(engine)
        # 默认 provider 已改为 deepseek，需清掉环境里的 DEEPSEEK_API_KEY 才能测「无 key」路径
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        with pytest.raises(RuntimeError, match="api_key"):
            vocabulary_service.lookup_word(db_session, "noncachedword")

