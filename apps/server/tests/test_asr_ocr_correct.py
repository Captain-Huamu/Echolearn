"""ASR 精校准（分支 2）单测：Fable 检测 + OCR 词级 diff（以 OCR 为准）的纯逻辑与编排。"""

import json

import pytest

from app.services.llm.base import LLMResponse
from app.services.subtitle import asr_ocr_correct as ocr_correct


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


class _FakeBackend:
    """伪造 OCR 后端：对任意帧返回同一段英文文本（不落盘、不调真实 OCR）。"""

    def __init__(self, text):
        self._text = text

    def recognize(self, image_path):
        return [([(0, 0), (1, 0), (1, 1), (0, 1)], self._text, 0.99)]


class _FakeExtractor:
    def __init__(self, text):
        self.backend = _FakeBackend(text)


class TestParseErrorResponse:
    def test_object_form(self):
        assert ocr_correct.parse_error_response(
            '{"errors": [{"line": 0, "reason": "x"}, {"line": 2}]}'
        ) == [0, 2]

    def test_empty(self):
        assert ocr_correct.parse_error_response('{"errors": []}') == []

    def test_dedup_and_sort(self):
        assert ocr_correct.parse_error_response(
            '{"errors": [{"line": 3}, {"line": 1}, {"line": 3}]}'
        ) == [1, 3]


class TestMergeSequential:
    def test_scrolling_overlap(self):
        texts = [
            "how to master",
            "how to master the most underrated",
            "yet vital social skills",
        ]
        assert ocr_correct._merge_sequential(texts) == (
            "how to master the most underrated yet vital social skills"
        )

    def test_dedup_identical(self):
        assert ocr_correct._merge_sequential(["same text", "same text"]) == "same text"

    def test_no_overlap_appends_with_space(self):
        assert ocr_correct._merge_sequential(["foo", "bar"]) == "foo bar"


class TestDiffOcrToAsr:
    def _line(self, text, *ws):
        return {"start": 0.0, "end": 3.0, "text": text, "words": list(_words(*ws))}

    def test_single_word_correction(self):
        line = self._line(
            "How to master the most honorated yet vital social skills?",
            " How", " to", " master", " the", " most", " honorated", " yet",
            " vital", " social", " skills?",
        )
        changes = ocr_correct._diff_ocr_to_asr(
            line, "how to master the most underrated yet vital social skills"
        )
        assert changes == [(5, 1, ["underrated"])]

    def test_partial_ocr_no_deletion(self):
        """OCR 读到半截（词数不等）：等长替换护栏，不删 ASR 词，返回空。"""
        line = self._line(
            "How to master the most honorated yet vital social skills?",
            " How", " to", " master", " the", " most", " honorated", " yet",
            " vital", " social", " skills?",
        )
        assert ocr_correct._diff_ocr_to_asr(line, "how to master the most underrated") == []

    def test_different_subtitle_low_similarity(self):
        line = self._line("How to master the most honorated skills?",
                          " How", " to", " master", " the", " most", " honorated", " skills?")
        assert ocr_correct._diff_ocr_to_asr(line, "welcome to today's lesson") == []

    def test_equal_length_replaces_applied(self):
        line = self._line(
            "You should of studied harder for the exam",
            " You", " should", " of", " studied", " harder", " for", " the", " exam",
        )
        changes = ocr_correct._diff_ocr_to_asr(line, "you should have studied harder for the exam")
        assert changes == [(2, 1, ["have"])]

    def test_unequal_length_replace_skipped(self):
        """跨词习语（a gap → the gift of gab，2→4 词数不等）在精校准下跳过，交给微校准。"""
        line = self._line(
            "the speaker has a gap and top tire advice",
            " the", " speaker", " has", " a", " gap", " and", " top", " tire", " advice",
        )
        changes = ocr_correct._diff_ocr_to_asr(
            line, "the speaker has the gift of gab and top tier advice"
        )
        assert changes == [(7, 1, ["tier"])]  # 只有 1→1 的 tire→tier 应用


class TestDetectErrorLines:
    def test_flags_reported_lines(self):
        lines = [{"start": 0.0, "end": 1.0, "text": "a"}, {"start": 1.0, "end": 2.0, "text": "b"}]
        flagged = ocr_correct._detect_error_lines(
            lines, _FakeProvider(json.dumps({"errors": [{"line": 1, "reason": "x"}]}))
        )
        assert flagged == [lines[1]]

    def test_out_of_range_ignored(self):
        lines = [{"start": 0.0, "end": 1.0, "text": "a"}]
        flagged = ocr_correct._detect_error_lines(
            lines, _FakeProvider(json.dumps({"errors": [{"line": 5}]}))
        )
        assert flagged == []


class TestCorrectLinesWithOcr:
    def test_corrects_with_ocr_ground_truth(self, monkeypatch):
        """Fable 报错 → 实时 OCR 读英文硬字幕 → 以 OCR 为准写回 underrated。"""
        lines = [{
            "start": 0.0, "end": 3.0,
            "text": "How to master the most honorated yet vital social skills?",
            "words": _words(
                " How", " to", " master", " the", " most", " honorated", " yet",
                " vital", " social", " skills?",
            ),
        }]
        monkeypatch.setattr(ocr_correct, "SubtitleOCRExtractor",
                            lambda: _FakeExtractor(
                                "how to master the most underrated yet vital social skills"
                            ))
        monkeypatch.setattr(ocr_correct, "_extract_frame", lambda *a, **k: "fake.jpg")
        provider = _FakeProvider(json.dumps({"errors": [{"line": 0, "reason": "非词"}]}))

        stats = ocr_correct.correct_lines_with_ocr(lines, "/fake/video.mp4", provider)
        assert stats == {"applied": 1, "skipped": 0, "detected": 1}
        assert lines[0]["text"] == "How to master the most underrated yet vital social skills?"
        assert " underrated" in [w["word"] for w in lines[0]["words"]]
        assert " honorated" not in [w["word"] for w in lines[0]["words"]]

    def test_no_error_detected_returns_early(self, monkeypatch):
        lines = [{
            "start": 0.0, "end": 1.0, "text": "hello world",
            "words": _words(" hello", " world"),
        }]
        provider = _FakeProvider(json.dumps({"errors": []}))
        stats = ocr_correct.correct_lines_with_ocr(lines, "/fake/video.mp4", provider)
        assert stats == {"applied": 0, "skipped": 0, "detected": 0}
        assert lines[0]["text"] == "hello world"

    def test_ocr_partial_or_unmatched_skips(self, monkeypatch):
        """OCR 读到别的字幕（低相似度）→ 跳过，ASR 原文保留。"""
        lines = [{
            "start": 0.0, "end": 1.0, "text": "How to master the most honorated skills?",
            "words": _words(" How", " to", " master", " the", " most", " honorated", " skills?"),
        }]
        monkeypatch.setattr(ocr_correct, "SubtitleOCRExtractor",
                            lambda: _FakeExtractor("welcome to today's lesson"))
        monkeypatch.setattr(ocr_correct, "_extract_frame", lambda *a, **k: "fake.jpg")
        provider = _FakeProvider(json.dumps({"errors": [{"line": 0, "reason": "非词"}]}))

        stats = ocr_correct.correct_lines_with_ocr(lines, "/fake/video.mp4", provider)
        assert stats["applied"] == 0 and stats["skipped"] == 1
        assert "honorated" in lines[0]["text"]
