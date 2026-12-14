"""备忘录批次 2：整句解析缓存与长句意群时间轴。"""

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services import sentence_analysis
from app.services.llm.base import LLMResponse


class FakeProvider:
    name = "mock"

    def __init__(self, content):
        self.content = content
        self.calls = 0

    def chat(self, messages, temperature=0.3, json_mode=False):
        self.calls += 1
        return LLMResponse(content=self.content)


class CapturingProvider:
    """记录发给 LLM 的 messages，便于断言上下文是否被投喂。"""

    name = "mock"

    def __init__(self, content):
        self.content = content
        self.messages = []

    def chat(self, messages, temperature=0.3, json_mode=False):
        self.messages = messages
        return LLMResponse(content=self.content)


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/sentence.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    video = Video(title="t", source_type="local")
    db.add(video)
    db.flush()
    track = SubtitleTrack(video_id=video.id, kind="en_original", language="en", source="embedded")
    db.add(track)
    db.flush()
    segment = Segment(video_id=video.id, index=0, start=0.0, end=2.0)
    db.add(segment)
    db.flush()
    words = [
        {"word": "Although ", "start": 0.0, "end": 0.3},
        {"word": "it ", "start": 0.3, "end": 0.5},
        {"word": "rained, ", "start": 0.5, "end": 0.9},
        {"word": "we ", "start": 1.0, "end": 1.2},
        {"word": "went ", "start": 1.2, "end": 1.5},
        {"word": "out.", "start": 1.5, "end": 1.8},
    ]
    db.add(SegmentText(
        segment_id=segment.id,
        track_id=track.id,
        text="Although it rained, we went out.",
        words_json=json.dumps(words),
    ))
    db.commit()
    try:
        yield db, segment.id
    finally:
        db.close()


def test_analysis_mock_llm_and_cache(db_session, monkeypatch, tmp_path):
    db, segment_id = db_session
    monkeypatch.setattr(sentence_analysis, "ANALYSIS_CACHE_DIR", tmp_path / "analysis")
    provider = FakeProvider(json.dumps({
        "pattern": "让步状语从句 + 主句",
        "structure": ["Although it rained：让步状语从句", "we went out：主句"],
        "difficulties": ["went out 可发生连读"],
        "highlights": ["Although 引导让步关系"],
    }))
    expected = {
        "pattern": "让步状语从句 + 主句",
        "structure": ["Although it rained：让步状语从句", "we went out：主句"],
        "difficulties": ["went out 可发生连读"],
        "highlights": ["Although 引导让步关系"],
    }
    assert sentence_analysis.analyze_sentence(db, segment_id, "en_original", provider) == expected
    assert sentence_analysis.analyze_sentence(db, segment_id, "en_original", provider) == expected
    assert provider.calls == 1


def test_chunks_use_word_timestamps_and_cache(db_session, monkeypatch, tmp_path):
    db, segment_id = db_session
    monkeypatch.setattr(sentence_analysis, "CHUNKS_CACHE_DIR", tmp_path / "chunks")
    provider = FakeProvider(json.dumps({"clauses": ["Although it rained,", "we went out."]}))
    chunks = sentence_analysis.get_sentence_chunks(db, segment_id, "en_original", provider)
    assert chunks == [
        {"text": "Although it rained,", "start": 0.0, "end": 0.9},
        {"text": "we went out.", "start": 1.0, "end": 1.8},
    ]
    sentence_analysis.get_sentence_chunks(db, segment_id, "en_original", provider)
    assert provider.calls == 1


def test_chunk_timing_fallback_interpolates_without_words():
    chunks = sentence_analysis.compute_chunk_timings(
        "one two three four", ["one two", "three four"], None, 10.0, 14.0
    )
    assert chunks == [
        {"text": "one two", "start": 10.0, "end": 11.6},
        {"text": "three four", "start": 11.6, "end": 14.0},
    ]


def test_chunk_timing_rejects_incomplete_coverage():
    with pytest.raises(RuntimeError, match="完整覆盖"):
        sentence_analysis.compute_chunk_timings(
            "one two three", ["one two"], None, 0.0, 3.0
        )


def test_chunk_timing_maps_to_asr_words_by_overlap():
    """参考文本与 ASR 有差异时，仍用 ASR 词时间戳而不是字符比例。"""
    words = [
        {"word": "Although ", "start": 0.0, "end": 0.3},
        {"word": "it ", "start": 0.3, "end": 0.5},
        {"word": "rain ", "start": 0.5, "end": 0.9},
        {"word": "we ", "start": 1.1, "end": 1.3},
        {"word": "went ", "start": 1.3, "end": 1.6},
        {"word": "out.", "start": 1.6, "end": 1.8},
    ]
    chunks = sentence_analysis.compute_chunk_timings(
        "Although it rained, we went out.",
        ["Although it rained,", "we went out."],
        words,
        0.0,
        2.0,
    )
    assert chunks == [
        {"text": "Although it rained,", "start": 0.0, "end": 0.9},
        {"text": "we went out.", "start": 1.1, "end": 1.8},
    ]


def test_analysis_formats_structured_items():
    parsed = sentence_analysis.parse_sentence_analysis(json.dumps({
        "pattern": "主谓宾",
        "structure": [{"segment": "we went out", "explanation": "主句"}],
        "difficulties": [],
        "highlights": [],
    }))
    assert parsed["structure"] == ["we went out：主句"]


def test_review_translate_mock_llm_and_cache(db_session, monkeypatch, tmp_path):
    db, segment_id = db_session
    monkeypatch.setattr(sentence_analysis, "TRANSLATE_CACHE_DIR", tmp_path / "translate")
    provider = FakeProvider("尽管下雨了，我们还是出去了。")
    translated = sentence_analysis.translate_review_sentence(db, segment_id, provider)
    assert translated == "尽管下雨了，我们还是出去了。"
    # 同 segment + 文本 hash 直接读缓存，不重复调 LLM
    assert sentence_analysis.translate_review_sentence(db, segment_id, provider) == translated
    assert provider.calls == 1


def test_parse_selection_analysis():
    parsed = sentence_analysis.parse_selection_analysis(json.dumps({
        "translation": "我们出去了。",
        "pattern": "主谓宾",
        "structure": [{"segment": "we went out", "explanation": "主句"}],
        "difficulties": ["went out 连读"],
        "highlights": [],
    }))
    assert parsed["translation"] == "我们出去了。"
    assert parsed["pattern"] == "主谓宾"
    assert parsed["structure"] == ["we went out：主句"]
    assert parsed["difficulties"] == ["went out 连读"]
    assert parsed["highlights"] == []


def test_parse_selection_analysis_missing_translation():
    with pytest.raises(RuntimeError, match="translation"):
        sentence_analysis.parse_selection_analysis(json.dumps({"pattern": "主谓宾"}))


def test_analyze_selection_mock_and_feeds_context():
    provider = CapturingProvider(json.dumps({
        "translation": "尽管下雨了，我们还是出去了。",
        "pattern": "让步状语从句 + 主句",
        "structure": ["Although it rained：让步状语从句"],
        "difficulties": ["went out 连读"],
        "highlights": ["Although 引导让步关系"],
    }))
    result = sentence_analysis.analyze_selection(
        "we went out", "Although it rained,\nwe went out.\nIt was fine.", provider
    )
    assert result["translation"] == "尽管下雨了，我们还是出去了。"
    assert result["pattern"] == "让步状语从句 + 主句"
    # 上下文应被投喂进提示词
    prompt = provider.messages[0].content
    assert "we went out" in prompt
    assert "Although it rained," in prompt


def test_analyze_selection_empty_text():
    with pytest.raises(RuntimeError, match="为空"):
        sentence_analysis.analyze_selection("   ")
