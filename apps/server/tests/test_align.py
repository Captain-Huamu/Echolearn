"""字幕对齐算法单测：合并/拆分边界、重叠度分配、基准轨选择。"""

import pytest

from app.services.subtitle.align import (
    MAX_SEGMENT_DURATION,
    align_track_to_segments,
    build_segments,
    choose_base_track,
    merge_short_lines,
    split_long_segment,
)


def _line(text: str, start: float, end: float) -> dict:
    return {"start": start, "end": end, "text": text}


class TestMergeShortLines:
    def test_short_line_merges_into_previous(self):
        """时长 < 0.8s 的句子并入上一句。"""
        lines = [_line("First sentence.", 0.0, 2.0), _line("Yes.", 2.5, 3.0)]
        merged = merge_short_lines(lines)
        assert len(merged) == 1
        assert merged[0]["text"] == "First sentence. Yes."
        assert merged[0]["end"] == 3.0

    def test_small_gap_merges(self):
        """间隔 < 0.3s 的相邻句合并。"""
        lines = [_line("Hello there.", 0.0, 2.0), _line("How are you?", 2.1, 3.5)]
        assert len(merge_short_lines(lines)) == 1

    def test_normal_lines_stay_separate(self):
        """时长与间隔都正常时不合并。"""
        lines = [_line("Hello there.", 0.0, 2.0), _line("How are you?", 2.5, 4.0)]
        assert len(merge_short_lines(lines)) == 2

    def test_first_short_line_kept(self):
        """首句过短时无前句可并，保留为独立段。"""
        merged = merge_short_lines([_line("Hi.", 0.0, 0.3)])
        assert len(merged) == 1


class TestSplitLongSegment:
    def test_long_segment_splits_at_punctuation(self):
        """> 8s 的句子在最近中点的标点处拆分。"""
        seg = _line("This is the first part. And this is the second part here.", 0.0, 10.0)
        parts = split_long_segment(seg)
        assert len(parts) == 2
        assert parts[0]["text"] == "This is the first part."
        assert parts[1]["text"] == "And this is the second part here."
        # 时间按字符比例分配
        assert parts[0]["end"] == pytest.approx(parts[1]["start"])
        assert 0.0 < parts[0]["end"] < 10.0

    def test_long_segment_without_punctuation_bisects(self):
        seg = _line("abcdefghijklmnopqrstuvwxyz", 0.0, 10.0)
        parts = split_long_segment(seg)
        assert len(parts) == 2
        assert parts[0]["end"] == pytest.approx(5.0)

    def test_normal_segment_untouched(self):
        seg = _line("Short one.", 0.0, 2.0)
        assert split_long_segment(seg) == [seg]

    def test_boundary_exactly_max_untouched(self):
        """恰好等于 8s 不拆（超过才拆）。"""
        seg = _line("Boundary check text.", 0.0, MAX_SEGMENT_DURATION)
        assert len(split_long_segment(seg)) == 1


class TestBuildSegments:
    def test_merge_then_split_pipeline(self):
        lines = [
            _line("Okay.", 0.0, 0.4),                       # 过短 → 与下句间隔小，并入…
            _line("Welcome to the show.", 0.5, 2.0),
            _line("A very long sentence with two parts. And it keeps going on.", 3.0, 12.0),
        ]
        segments = build_segments(lines)
        # 短句并入 → 长句拆分
        assert segments[0]["text"].startswith("Okay. Welcome")
        assert len(segments) == 3  # 合并后 2 段，长句再拆成 2
        assert all(s["end"] - s["start"] <= MAX_SEGMENT_DURATION + 0.01 for s in segments)


class TestAlignTrackToSegments:
    def test_max_overlap_assignment(self):
        """行归入重叠度最大的段。"""
        segments = [_line("seg0", 0.0, 3.0), _line("seg1", 3.0, 6.0)]
        # 与 seg1 重叠更多
        lines = [_line("你好世界", 2.5, 5.5)]
        aligned = align_track_to_segments(lines, segments)
        assert aligned == {1: "你好世界"}

    def test_multiple_lines_concatenate_in_time_order(self):
        segments = [_line("seg0", 0.0, 10.0)]
        lines = [_line("后半句", 5.0, 8.0), _line("前半句", 1.0, 4.0)]
        aligned = align_track_to_segments(lines, segments)
        assert aligned == {0: "前半句 后半句"}

    def test_zero_overlap_goes_to_nearest(self):
        segments = [_line("seg0", 0.0, 1.0), _line("seg1", 10.0, 11.0)]
        lines = [_line("游离字幕", 4.0, 5.0)]
        aligned = align_track_to_segments(lines, segments)
        # 中点 4.5 距 seg0 中点 0.5 为 4.0，距 seg1 中点 10.5 为 6.0 → 归入 seg0
        assert aligned == {0: "游离字幕"}

    def test_empty_inputs(self):
        assert align_track_to_segments([], [_line("s", 0, 1)]) == {}
        assert align_track_to_segments([_line("t", 0, 1)], []) == {}


class _FakeTrack:
    def __init__(self, kind: str):
        self.kind = kind


class TestChooseBaseTrack:
    def test_priority_en_original_first(self):
        tracks = [_FakeTrack("zh_original"), _FakeTrack("en_original"), _FakeTrack("zh_ocr")]
        assert choose_base_track(tracks).kind == "en_original"

    def test_fallback_to_asr(self):
        tracks = [_FakeTrack("zh_original"), _FakeTrack("en_asr")]
        assert choose_base_track(tracks).kind == "en_asr"

    def test_fallback_any_available(self):
        tracks = [_FakeTrack("zh_ocr")]
        assert choose_base_track(tracks).kind == "zh_ocr"

    def test_empty(self):
        assert choose_base_track([]) is None
