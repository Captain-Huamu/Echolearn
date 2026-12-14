"""ASR 纠错（A 模式 / 带置信度）单测：确定性应用规则 + 词级合并 + 写回字幕文件。"""

import asyncio
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.llm.base import LLMResponse
from app.services.subtitle import align_service, asr_correct
from app.tasks.manager import TaskInfo


def _words(*ws):
    out = []
    t = 0.0
    for w in ws:
        out.append({"word": w, "start": t, "end": t + 0.3, "probability": 0.9})
        t += 0.3
    return out


class _FakeProvider:
    def __init__(self, response):
        self._response = response
        self.calls = 0

    def chat(self, messages, temperature=0.3, json_mode=False):
        self.calls += 1
        return LLMResponse(content=self._response)


class TestShouldApply:
    def test_high_always_applies(self):
        assert asr_correct._should_apply("high", False)
        assert asr_correct._should_apply("high", True)

    def test_medium_nonword_applies(self):
        assert asr_correct._should_apply("medium", True)

    def test_medium_real_word_skipped(self):
        # 真词 vs 真词的判断性纠错：保守不动
        assert not asr_correct._should_apply("medium", False)

    def test_low_skipped(self):
        assert not asr_correct._should_apply("low", True)
        assert not asr_correct._should_apply("low", False)


class TestMergeCorrection:
    def test_preserves_leading_space(self):
        assert asr_correct._merge_correction(" honorated", "underrated") == " underrated"

    def test_preserves_trailing_punctuation(self):
        assert asr_correct._merge_correction(" skills?", "skill") == " skill?"

    def test_preserves_capitalization(self):
        assert asr_correct._merge_correction(" Day", "daily") == " Daily"

    def test_no_change_on_empty(self):
        assert asr_correct._merge_correction(" day", "") == " day"


class TestFindSpan:
    def test_word_by_word_match(self):
        line = {"words": _words(" a", " gap", " top")}
        assert asr_correct._find_span(line, ["a", "gap"]) == (0, 2)

    def test_single_word_match(self):
        line = {"words": _words(" honorated", " yet")}
        assert asr_correct._find_span(line, ["honorated"]) == (0, 1)

    def test_concatenation_fallback(self):
        # 模型把短语合成一个词（"a gap" → "agap"），仍能靠拼接定位到两个 token
        line = {"words": _words(" a", " gap")}
        assert asr_correct._find_span(line, ["agap"]) == (0, 2)

    def test_no_match(self):
        line = {"words": _words(" hello")}
        assert asr_correct._find_span(line, ["world"]) is None


class TestReplaceSpan:
    def _line(self, *ws):
        return {"start": 0.0, "end": 1.0, "text": "", "words": list(_words(*ws))}

    def test_merge_two_tokens_into_contraction(self):
        line = self._line(" should", " of")
        asr_correct._replace_span(line, 0, 2, ["should've"])
        assert [w["word"] for w in line["words"]] == [" should've"]
        assert line["words"][0]["start"] == 0.0
        assert line["words"][0]["end"] == 0.6  # 两 token 时间戳合并

    def test_split_one_token_into_two(self):
        line = self._line(" wanna")
        asr_correct._replace_span(line, 0, 1, ["want", "to"])
        assert [w["word"] for w in line["words"]] == [" want", " to"]
        # 时间戳按词长比例摊（want 4 字符 > to 2 字符）
        assert line["words"][0]["start"] == 0.0
        assert line["words"][0]["end"] > line["words"][0]["start"]
        assert line["words"][1]["end"] == 0.3

    def test_same_count_preserves_capitalization_and_punct(self):
        line = self._line(" Day", " lives?")
        asr_correct._replace_span(line, 0, 2, ["daily", "lives"])
        assert [w["word"] for w in line["words"]] == [" Daily", " lives?"]

    def test_capitalization_of_first_stem(self):
        line = self._line(" A gap")
        asr_correct._replace_span(line, 0, 2, ["the", "gift"])
        assert [w["word"] for w in line["words"]] == [" The", " gift"]


class TestCorrectLinesPhrase:
    def test_phrase_contraction_applied(self):
        """短语级放宽：should of → should've（high + 真词），合并两个 token。"""
        lines = [{
            "start": 0.0, "end": 2.4,
            "text": "You should of studied.",
            "words": _words(" You", " should", " of", " studied."),
        }]
        resp = json.dumps({"corrections": [
            {"line": 0, "original": "should of", "corrected": "should've",
             "confidence": "high", "original_is_nonword": False, "reason": "连读"}
        ]})
        stats = asr_correct.correct_lines(lines, _FakeProvider(resp))
        assert stats == {"applied": 1, "skipped": 0}
        assert lines[0]["text"] == "You should've studied."
        assert " should've" in [w["word"] for w in lines[0]["words"]]

    def test_phrase_low_confidence_skipped(self):
        lines = [{
            "start": 0.0, "end": 1.0, "text": "a gap top",
            "words": _words(" a", " gap", " top"),
        }]
        resp = json.dumps({"corrections": [
            {"line": 0, "original": "a gap", "corrected": "the gift of gab",
             "confidence": "medium", "original_is_nonword": False, "reason": "习语拿不准"}
        ]})
        stats = asr_correct.correct_lines(lines, _FakeProvider(resp))
        assert stats == {"applied": 0, "skipped": 1}
        assert lines[0]["text"] == "a gap top"


class TestParseResponse:
    def test_object_form(self):
        out = asr_correct.parse_corrections_response(
            '{"corrections": [{"line": 0, "original": "x", "corrected": "y"}]}'
        )
        assert out == [{"line": 0, "original": "x", "corrected": "y"}]

    def test_markdown_fence(self):
        out = asr_correct.parse_corrections_response(
            '```json\n{"corrections": [{"line": 0, "original": "x"}]}\n```'
        )
        assert len(out) == 1

    def test_empty(self):
        assert asr_correct.parse_corrections_response('{"corrections": []}') == []

    def test_trailing_content_ignored(self):
        """模型在 JSON 后多输出重复对象/说明文字（Extra data）→ 取第一个 JSON 对象。"""
        out = asr_correct.parse_corrections_response(
            '{"corrections": [{"line": 0, "original": "x"}]}\n\n{"corrections": []}'
        )
        assert out == [{"line": 0, "original": "x"}]

    def test_array_form(self):
        """模型直接输出数组也兼容。"""
        out = asr_correct.parse_corrections_response('[{"line": 0, "original": "x"}]')
        assert out == [{"line": 0, "original": "x"}]


class TestCorrectLines:
    def test_confidence_gating_and_rebuild(self):
        """高置信 + 中置信非词应用；中置信真词与低置信不动；text 由 words 重建。"""
        lines = [{
            "start": 0.0, "end": 3.6,
            "text": "Share their day lives and honorated a gap top tire skills.",
            "words": _words(
                " Share", " their", " day", " lives", " and", " honorated",
                " a", " gap", " top", " tire", " skills.",
            ),
        }]
        resp = json.dumps({"corrections": [
            {"line": 0, "original": "day", "corrected": "daily",
             "confidence": "high", "original_is_nonword": False, "reason": "固定搭配 daily lives"},
            {"line": 0, "original": "honorated", "corrected": "underrated",
             "confidence": "medium", "original_is_nonword": True, "reason": "非词"},
            {"line": 0, "original": "gap", "corrected": "gab",
             "confidence": "medium", "original_is_nonword": False, "reason": "习语，但拿不准"},
            {"line": 0, "original": "tire", "corrected": "tier",
             "confidence": "low", "original_is_nonword": False, "reason": "猜"},
        ]})
        stats = asr_correct.correct_lines(lines, _FakeProvider(resp))
        assert stats == {"applied": 2, "skipped": 2}

        words = [w["word"] for w in lines[0]["words"]]
        assert " daily" in words
        assert " underrated" in words
        assert " gap" in words       # 中置信真词：不动
        assert " tire" in words      # 低置信：不动
        assert lines[0]["text"] == (
            "Share their daily lives and underrated a gap top tire skills."
        )

    def test_timestamps_preserved(self):
        lines = [{
            "start": 0.0, "end": 1.0, "text": "honorated",
            "words": [{"word": " honorated", "start": 0.0, "end": 0.4, "probability": 0.31}],
        }]
        resp = json.dumps({"corrections": [
            {"line": 0, "original": "honorated", "corrected": "underrated",
             "confidence": "medium", "original_is_nonword": True, "reason": "非词"}
        ]})
        asr_correct.correct_lines(lines, _FakeProvider(resp))
        tok = lines[0]["words"][0]
        assert tok["word"] == " underrated"
        assert tok["start"] == 0.0 and tok["end"] == 0.4  # 时间戳不变

    def test_no_words_skips_line(self):
        """无词级时间戳的行：无法定位 token，纠错不落任何改动。"""
        lines = [{"start": 0.0, "end": 1.0, "text": "honorated"}]
        resp = json.dumps({"corrections": [
            {"line": 0, "original": "honorated", "corrected": "underrated",
             "confidence": "high", "original_is_nonword": True, "reason": "x"}
        ]})
        stats = asr_correct.correct_lines(lines, _FakeProvider(resp))
        assert stats["applied"] == 0
        assert lines[0]["text"] == "honorated"

    def test_parse_failure_propagates(self):
        """LLM 返回垃圾 → 抛错（调用方 best-effort 吞掉、保留原文），不产生半成品改动。"""
        lines = [{
            "start": 0.0, "end": 1.0, "text": "honorated",
            "words": _words(" honorated"),
        }]
        with pytest.raises(Exception):
            asr_correct.correct_lines(lines, _FakeProvider("not json at all"))
        # 阶段一失败 → 未应用任何改动
        assert lines[0]["words"][0]["word"] == " honorated"


class TestPrompt:
    def test_prompt_renders_and_contains_judgment(self):
        """纠错提示词必须：渲染字幕数据 + 明确「判断方式」与「思考方式」（给 Fable 的上下文）。"""
        from app.services.llm.prompt_loader import render_prompt

        out = render_prompt(
            "correct_asr",
            lines_json='[{"index": 0, "text": "honorated"}]',
            count=1,
        )
        assert "honorated" in out            # 字幕数据已渲染
        assert "共 1 行" in out               # count 已渲染
        assert "判断方式" in out              # 判断方式显式给出
        assert "思考方式" in out              # 思考/上下文显式给出
        assert "high" in out and "original_is_nonword" in out  # 置信度契约
        assert "{{" not in out and "}}" not in out  # 无残留未替换的花括号


# ---------- 端到端：run_align 纠错 + 写回字幕文件 ----------

def _setup_words_video(db, tmp_path):
    sub = tmp_path / "asr_en.json"
    sub.write_text(json.dumps([{
        "start": 0.0, "end": 3.4,
        "text": "How to master the most honorated yet vital social skills?",
        "words": _words(
            " How", " to", " master", " the", " most", " honorated", " yet",
            " vital", " social", " skills?",
        ),
    }], ensure_ascii=False), encoding="utf-8")
    v = Video(title="t", source_type="bilibili",
              source_url="https://www.bilibili.com/video/BV1xxxxxxxxx1")
    db.add(v)
    db.flush()
    db.add(SubtitleTrack(video_id=v.id, kind="en_asr", language="en",
                         source="whisper", file_path=str(sub)))
    db.commit()
    return v, sub


@pytest.fixture()
def align_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/a.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(align_service, "SessionLocal", Session)
    db = Session()
    yield db, tmp_path
    db.close()


class TestRunAlignCorrection:
    def test_corrects_and_persists(self, align_db, monkeypatch):
        db, tmp_path = align_db
        v, sub = _setup_words_video(db, tmp_path)

        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider",
            lambda: _FakeProvider(json.dumps({"corrections": [
                {"line": 0, "original": "honorated", "corrected": "underrated",
                 "confidence": "medium", "original_is_nonword": True,
                 "reason": "非词，语境「最被低估」+ 语音接近"}
            ]})),
        )

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            text = lines[0]["text"]
            return ([{"text": text, "start": 0.0, "end": 3.4,
                      "clauses": [{"text": text, "start": 0.0, "end": 3.4,
                                   "can_split_before": False, "reason": "句首"}]}],
                    produced_by, False)

        monkeypatch.setattr(
            "app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze
        )
        task = TaskInfo(id="t-correct", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        # 字幕文件已写回纠正词，词级时间戳保留
        content = json.loads(sub.read_text(encoding="utf-8"))
        assert content[0]["text"] == "How to master the most underrated yet vital social skills?"
        assert " underrated" in [w["word"] for w in content[0]["words"]]
        assert " honorated" not in [w["word"] for w in content[0]["words"]]
        # 任务回执
        assert any("应用 1 处" in line for line in task.logs)

    def test_correction_failure_keeps_original(self, align_db, monkeypatch):
        """纠错失败（best-effort）：对齐照常完成，字幕文件保持原文。"""
        db, tmp_path = align_db
        v, sub = _setup_words_video(db, tmp_path)

        class BoomProvider:
            def chat(self, messages, temperature=0.3, json_mode=False):
                raise RuntimeError("Sider 超时")

        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: BoomProvider()
        )

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            text = lines[0]["text"]
            return ([{"text": text, "start": 0.0, "end": 3.4,
                      "clauses": [{"text": text, "start": 0.0, "end": 3.4,
                                   "can_split_before": False, "reason": "句首"}]}],
                    produced_by, False)

        monkeypatch.setattr(
            "app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze
        )
        task = TaskInfo(id="t-correct-fail", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        content = json.loads(sub.read_text(encoding="utf-8"))
        assert "honorated" in content[0]["text"]  # 原文保留
        assert any("ASR 校对不可用" in line for line in task.logs)
        # 断句仍照常完成（纠错失败不拖垮对齐）
        db.expire_all()
        assert db.get(Video, v.id).align_mode == "llm"
