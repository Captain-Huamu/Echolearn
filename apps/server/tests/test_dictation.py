"""阶段 6 单测：标准化、词级 diff、评分公式、提交入库、错题查询。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.dictation.diff import diff_words
from app.services.dictation.normalize import normalize_text, tokenize
from app.services.dictation.score import compute_score
from app.services.dictation import service


# ---------- 标准化 ----------

class TestNormalize:
    def test_case_and_punctuation(self):
        assert normalize_text("Hello, World!") == "hello world"

    def test_contractions(self):
        assert normalize_text("I don't know, it's fine.") == "i do not know it is fine"
        assert normalize_text("We can't won't") == "we cannot will not"

    def test_numbers_to_words(self):
        assert normalize_text("I have 10 apples") == "i have ten apples"
        assert tokenize("ten apples") == tokenize("10 apples")

    def test_uk_us_on(self):
        assert normalize_text("What colour is the centre?", uk_us=True) == "what color is the center"

    def test_uk_us_off(self):
        assert normalize_text("colour", uk_us=False) == "colour"

    def test_hyphen(self):
        assert normalize_text("well-known") == "well known"


# ---------- 词级 diff ----------

class TestDiffWords:
    def test_all_correct(self):
        diff = diff_words("Hello world", "hello world")
        assert [d["type"] for d in diff] == ["correct", "correct"]

    def test_spelling(self):
        """拼写接近（相似度 >= 75）标黄色。"""
        diff = diff_words("I like apples", "I like appels")
        assert diff[2]["type"] == "spelling"
        assert diff[2]["ref"] == "apples"
        assert diff[2]["input"] == "appels"

    def test_wrong(self):
        diff = diff_words("I like apples", "I like bananas")
        assert diff[2]["type"] == "wrong"

    def test_missing(self):
        diff = diff_words("I really like apples", "I like apples")
        types = [d["type"] for d in diff]
        assert "missing" in types
        missing = [d for d in diff if d["type"] == "missing"]
        assert missing[0]["ref"] == "really"

    def test_extra(self):
        diff = diff_words("I like apples", "I really like apples")
        extra = [d for d in diff if d["type"] == "extra"]
        assert extra[0]["input"] == "really"

    def test_mixed(self):
        """综合：correct + spelling + wrong + missing + extra。"""
        diff = diff_words(
            "The quick brown fox jumps over the lazy dog",
            "the quick brown fox jamps over lazy dog oops",
        )
        types = [d["type"] for d in diff]
        assert "correct" in types
        assert "spelling" in types   # jamps ≈ jumps
        assert "missing" in types    # the（第二个）
        assert "extra" in types      # oops

    def test_normalization_applied(self):
        """缩写与标点差异不算错。"""
        diff = diff_words("I don't know.", "i do not know")
        assert all(d["type"] == "correct" for d in diff)


# ---------- 评分 ----------

class TestScore:
    def test_perfect(self):
        diff = diff_words("hello world", "hello world")
        assert compute_score(diff) == 100.0

    def test_spelling_half_credit(self):
        diff = diff_words("hello world", "hello wurld")
        # 1 correct + 1 spelling(0.5) / 2 = 75
        assert compute_score(diff) == 75.0

    def test_replay_deduction(self):
        diff = diff_words("hello world", "hello world")
        # 1 次免费，超出每次扣 2：replay=3 → 扣 4
        assert compute_score(diff, replay_count=3) == 96.0

    def test_hint_deduction(self):
        diff = diff_words("hello world", "hello world")
        assert compute_score(diff, hint_count=2) == 90.0

    def test_extra_penalty(self):
        diff = diff_words("hello world", "hello big wide world")
        # (2 - 2*0.5)/2 = 50
        assert compute_score(diff) == 50.0

    def test_floor_zero(self):
        diff = diff_words("hello world", "completely different words here now")
        assert compute_score(diff, replay_count=99, hint_count=99) == 0.0


# ---------- 提交入库与错题查询 ----------

@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/d.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


def _seed(db):
    """造视频 + en_original 轨 + 2 个片段。"""
    video = Video(title="听写测试", source_type="local")
    db.add(video)
    db.flush()
    track = SubtitleTrack(video_id=video.id, kind="en_original", language="en",
                          source="embedded", file_path="x")
    db.add(track)
    db.flush()
    seg_ids = []
    texts = ["I like apples very much.", "Let's get started now."]
    for i, t in enumerate(texts):
        seg = Segment(video_id=video.id, index=i, start=i * 5.0, end=i * 5.0 + 4)
        db.add(seg)
        db.flush()
        db.add(SegmentText(segment_id=seg.id, track_id=track.id, text=t))
        seg_ids.append(seg.id)
    db.commit()
    return video.id, seg_ids


class TestSubmitAndWrongSegments:
    def test_submit_persists(self, db_session):
        video_id, seg_ids = _seed(db_session)
        result = service.submit_attempt(
            db_session, seg_ids[0], "I like appels very much", "en_original",
            replay_count=2, hint_count=1, duration_ms=5000,
        )
        assert 0 < result["score"] < 100
        assert any(d["type"] == "spelling" for d in result["diff"])
        assert result["reference"] == "I like apples very much."
        assert result["attempt_id"] > 0

    def test_wrong_segments_latest_score(self, db_session):
        video_id, seg_ids = _seed(db_session)
        # 第一句：错 → 对（最新为高分，不应算错题）
        service.submit_attempt(db_session, seg_ids[0], "wrong wrong wrong", "en_original")
        service.submit_attempt(db_session, seg_ids[0], "I like apples very much", "en_original")
        # 第二句：低分
        service.submit_attempt(db_session, seg_ids[1], "completely wrong", "en_original")
        wrong = service.get_wrong_segments(db_session, video_id, threshold=80)
        assert wrong == [seg_ids[1]]

    def test_available_reference_kinds(self, db_session):
        video_id, _ = _seed(db_session)
        assert service.available_reference_kinds(db_session, video_id) == ["en_original"]

    def test_reference_kinds_include_en_ocr(self, db_session):
        """en_ocr 轨（OCR 烧录英文）可作为参考答案，排在 en_asr 后、AI 翻译前。"""
        video_id, seg_ids = _seed(db_session)
        # 追加 en_ocr 轨与 en_asr 轨
        ocr = SubtitleTrack(video_id=video_id, kind="en_ocr", language="en",
                            source="ocr", file_path="x")
        asr = SubtitleTrack(video_id=video_id, kind="en_asr", language="en",
                            source="faster-whisper", file_path="y")
        db_session.add_all([ocr, asr])
        db_session.flush()
        for seg_id in seg_ids:
            db_session.add(SegmentText(segment_id=seg_id, track_id=ocr.id, text="OCR text."))
            db_session.add(SegmentText(segment_id=seg_id, track_id=asr.id, text="ASR text."))
        db_session.commit()
        kinds = service.available_reference_kinds(db_session, video_id)
        assert kinds == ["en_original", "en_asr", "en_ocr"]
        # en_ocr 轨提交链路可用
        result = service.submit_attempt(
            db_session, seg_ids[0], "OCR text", "en_ocr", duration_ms=1000
        )
        assert result["score"] == 100.0
        assert result["reference"] == "OCR text."

    def test_missing_reference_raises(self, db_session):
        _, seg_ids = _seed(db_session)
        with pytest.raises(RuntimeError, match="没有"):
            service.submit_attempt(db_session, seg_ids[0], "x", "en_asr")


class TestDictationProgress:
    def test_progress_uses_furthest_attempt_and_total(self, db_session):
        video1, segments1 = _seed(db_session)
        video2, segments2 = _seed(db_session)
        untouched = Video(title="未练习", source_type="local")
        db_session.add(untouched)
        db_session.commit()
        # 同一句重复提交不应把片段总数算成两遍
        service.submit_attempt(db_session, segments1[0], "I like apples very much", "en_original")
        service.submit_attempt(db_session, segments1[0], "I like apples very much", "en_original")
        service.submit_attempt(db_session, segments1[1], "Let's get started now", "en_original")
        service.submit_attempt(db_session, segments2[0], "I like apples very much", "en_original")

        progress = service.dictation_progress_map(
            db_session, [video1, video2, untouched.id]
        )
        assert progress[video1] == {
            "practiced": True, "last_index": 2, "total": 2, "percent": 100,
        }
        assert progress[video2] == {
            "practiced": True, "last_index": 1, "total": 2, "percent": 50,
        }
        assert progress[untouched.id]["practiced"] is False
        assert progress[untouched.id]["total"] == 0


class TestSummaryErrors:
    def test_filters_function_words_and_labels_types(self):
        diffs = [
            [
                {"type": "wrong", "ref": "the", "input": "a"},
                {"type": "missing", "ref": "apples", "input": None},
                {"type": "correct", "ref": "quick", "input": "quick"},
            ],
            [
                {"type": "wrong", "ref": "apples", "input": "apple"},
                {"type": "missing", "ref": "and", "input": None},
                {"type": "spelling", "ref": "played", "input": "playing"},
            ],
        ]
        errors = service.summarize_error_words(diffs)
        assert [item["word"] for item in errors] == ["apples", "played"]
        assert errors[0]["count"] == 2
        assert errors[0]["kinds"] == ["missing", "wrong"]
        assert errors[1]["tense"] is True

    def test_ing_ed_pair_with_dropped_e(self):
        diffs = [[
            {"type": "wrong", "ref": "loved", "input": "loving"},
            {"type": "wrong", "ref": "apples", "input": "bananas"},
        ]]
        errors = service.summarize_error_words(diffs)
        assert errors[0]["tense"] is True
        assert errors[1]["tense"] is False


class TestTranslationTrackWiring:
    def test_both_ai_translation_kinds_share_render_collection(self):
        """en2zh 视频的 zh_ai_translate 也必须出现在听写开关和对照渲染集合。"""
        from pathlib import Path

        page = Path(__file__).resolve().parents[2] / "desktop" / "src" / "features" / "dictation" / "DictationPage.tsx"
        source = page.read_text(encoding="utf-8")
        kinds = source.split("const SUBTITLE_KINDS =", 1)[1].split("] as const;", 1)[0]
        assert '"zh_ai_translate"' in kinds and '"en_ai_translate"' in kinds
        assert "SUBTITLE_KINDS.map((kind)" in source
        assert "SUBTITLE_KINDS\n              .filter" in source


class TestAnswerMemoryWiring:
    def test_saved_answers_restore_result_and_skip_autoplay(self):
        """已答片段从断点恢复输入/diff/得分，且拨回不自动播放。"""
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        page = (root / "desktop" / "src" / "features" / "dictation" / "DictationPage.tsx").read_text(encoding="utf-8")
        store = (root / "desktop" / "src" / "stores" / "dictation.ts").read_text(encoding="utf-8")
        assert "answers?: Record<number, SavedAnswer>" in store
        assert "answersRef.current[queue[idx]?.id ?? -1]" in page
        assert "setResult(saved?.result ?? null)" in page
        assert "if (autoplay && !saved)" in page
        assert page.count("answers: answersRef.current") >= 2
