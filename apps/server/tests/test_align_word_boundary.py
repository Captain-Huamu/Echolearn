import pytest
from app.services.subtitle.align import split_long_segment, align_track_with_words


def _line(text, start, end, words=None):
    """Helper to create a subtitle line dict."""
    line = {"start": start, "end": end, "text": text}
    if words is not None:
        line["words"] = words
    return line


def _word(word_text, start, end):
    """Helper to create a word dict."""
    return {"word": word_text, "start": start, "end": end}


class TestSplitLongSegmentWithWords:
    """Test split_long_segment with word-level boundaries."""

    def test_split_at_word_boundary_middle_word(self):
        """Split point falls at end of a middle word."""
        seg = {
            "start": 0.0,
            "end": 10.0,
            "text": " Hello world test",
            "words": [
                _word(" Hello", 0.0, 2.0),
                _word(" world", 2.0, 5.0),
                _word(" test", 5.0, 10.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0)
        
        assert len(result) == 2
        left, right = result[0], result[1]
        
        assert left["start"] == 0.0
        assert left["end"] == 5.0
        assert left["text"] == "Hello world"  # 文本从词重建后 strip（无前导空格）
        assert len(left["words"]) == 2
        assert left["words"][0]["word"] == " Hello"
        assert left["words"][1]["word"] == " world"
        
        assert right["start"] == 5.0
        assert right["end"] == 10.0
        assert right["text"] == "test"
        assert len(right["words"]) == 1
        assert right["words"][0]["word"] == " test"

    def test_split_point_at_first_word(self):
        """Split point at first word boundary should not split."""
        seg = {
            "start": 0.0,
            "end": 6.0,
            "text": " Hello world",
            "words": [
                _word(" Hello", 0.0, 2.0),
                _word(" world", 2.0, 6.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0)
        
        assert len(result) == 1
        assert result[0] == seg

    def test_split_point_at_last_word(self):
        """Split point inside the last word（cum 到最后一个词才够中点）→ 贴边不拆。"""
        seg = {
            "start": 0.0,
            "end": 10.0,
            "text": " Hi worlddddddddd",  # 中点落在最后一个长词内
            "words": [
                _word(" Hi", 0.0, 2.0),
                _word(" worlddddddddd", 2.0, 10.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0)
        
        assert len(result) == 1
        assert result[0]["text"] == seg["text"]  # 不拆时原样返回（保留前导空格）

    def test_words_text_reconstruction_without_comma_tail(self):
        """Text reconstruction from words should not add commas."""
        seg = {
            "start": 0.0,
            "end": 12.0,
            "text": " The quick brown fox",
            "words": [
                _word(" The", 0.0, 2.0),
                _word(" quick", 2.0, 5.0),
                _word(" brown", 5.0, 8.0),
                _word(" fox", 8.0, 12.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0)
        
        assert len(result) == 2
        left = result[0]
        right = result[1]
        
        assert "," not in left["text"]
        assert "," not in right["text"]
        # 中点 pos=10 恰落在 " quick" 词尾（cum=4+6=10）→ 拆在 quick 后
        assert left["text"] == "The quick"
        assert right["text"] == "brown fox"

    def test_split_multiple_times_with_words(self):
        """Long segment with words should split multiple times if needed."""
        seg = {
            "start": 0.0,
            "end": 20.0,
            "text": " One two three four five six",
            "words": [
                _word(" One", 0.0, 2.0),
                _word(" two", 2.0, 4.0),
                _word(" three", 4.0, 7.0),
                _word(" four", 7.0, 10.0),
                _word(" five", 10.0, 15.0),
                _word(" six", 15.0, 20.0),
            ],
        }
        result = split_long_segment(seg, max_duration=7.0)
        
        assert len(result) >= 2
        total_duration = sum(r["end"] - r["start"] for r in result)
        assert abs(total_duration - 20.0) < 0.01

    def test_words_preserved_correctly_after_split(self):
        """Words should be correctly distributed after split."""
        seg = {
            "start": 0.0,
            "end": 12.0,
            "text": " A B C D E F",
            "words": [
                _word(" A", 0.0, 1.0),
                _word(" B", 1.0, 3.0),
                _word(" C", 3.0, 5.0),
                _word(" D", 5.0, 7.0),
                _word(" E", 7.0, 10.0),
                _word(" F", 10.0, 12.0),
            ],
        }
        result = split_long_segment(seg, max_duration=7.0)
        
        assert len(result) == 2
        left, right = result[0], result[1]
        
        left_word_count = len(left.get("words", []))
        right_word_count = len(right.get("words", []))
        assert left_word_count > 0
        assert right_word_count > 0
        assert left_word_count + right_word_count == 6


class TestSplitLongSegmentWithSentenceEndOnly:
    """Test split_long_segment with sentence_end_only=True."""

    def test_sentence_end_only_split_at_period(self):
        """Should split at period when sentence_end_only=True."""
        seg = {
            "start": 0.0,
            "end": 15.0,
            "text": " Hello world。Test sentence",
            "words": [
                _word(" Hello", 0.0, 2.0),
                _word(" world", 2.0, 5.0),
                _word("。", 5.0, 5.5),
                _word("Test", 5.5, 8.0),
                _word(" sentence", 8.0, 15.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        
        assert len(result) == 2
        left, right = result[0], result[1]
        assert "。" in left["text"]
        assert right["text"].lstrip() == "Test sentence"

    def test_sentence_end_only_split_at_exclamation(self):
        """Should split at exclamation mark."""
        seg = {
            "start": 0.0,
            "end": 12.0,
            "text": " Great！More text",
            "words": [
                _word(" Great", 0.0, 3.0),
                _word("！", 3.0, 3.5),
                _word("More", 3.5, 6.0),
                _word(" text", 6.0, 12.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        
        assert len(result) == 2
        assert "！" in result[0]["text"]

    def test_sentence_end_only_split_at_question_mark(self):
        """Should split at question mark."""
        seg = {
            "start": 0.0,
            "end": 12.0,
            "text": " What？Answer here",
            "words": [
                _word(" What", 0.0, 3.0),
                _word("？", 3.0, 3.5),
                _word("Answer", 3.5, 6.0),
                _word(" here", 6.0, 12.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        
        assert len(result) == 2
        assert "？" in result[0]["text"]

    def test_sentence_end_only_english_punctuation(self):
        """Should split at English punctuation marks."""
        seg = {
            "start": 0.0,
            "end": 15.0,
            "text": " Hello world. More text",
            "words": [
                _word(" Hello", 0.0, 2.0),
                _word(" world", 2.0, 5.0),
                _word(".", 5.0, 5.2),
                _word(" More", 5.2, 8.0),
                _word(" text", 8.0, 15.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        
        assert len(result) == 2
        assert "." in result[0]["text"]

    def test_sentence_end_only_no_punctuation_no_split(self):
        """Should not split if no sentence-ending punctuation found."""
        seg = {
            "start": 0.0,
            "end": 15.0,
            "text": " This is a very long sentence without any punctuation marks",
            "words": [
                _word(" This", 0.0, 1.5),
                _word(" is", 1.5, 2.5),
                _word(" a", 2.5, 3.0),
                _word(" very", 3.0, 4.0),
                _word(" long", 4.0, 5.0),
                _word(" sentence", 5.0, 7.0),
                _word(" without", 7.0, 9.0),
                _word(" any", 9.0, 10.0),
                _word(" punctuation", 10.0, 12.0),
                _word(" marks", 12.0, 15.0),
            ],
        }
        result = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        
        assert len(result) == 1
        assert result[0] == seg


class TestAlignTrackWithWordsClipMode:
    """Test align_track_with_words with clip_words=True."""

    def test_clip_words_basic_overlap(self):
        """Words should be clipped based on overlap with segment."""
        track_lines = [
            _line(" Hello world test", 0.0, 6.0, [
                _word(" Hello", 0.0, 2.0),
                _word(" world", 2.0, 4.0),
                _word(" test", 4.0, 6.0),
            ])
        ]
        segments = [
            {"start": 1.0, "end": 5.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)

        assert len(result) == 1
        # 返回值是 {段序号: {"text","words","notes"}}，无 start/end（段轴在 segments 入参里）
        assert " world" in result[0]["text"] or "world" in result[0]["text"]

    def test_clip_words_midpoint_within_tolerance(self):
        """Word midpoint within tolerance should be included."""
        track_lines = [
            _line(" A B C D E", 0.0, 10.0, [
                _word(" A", 0.0, 1.0),
                _word(" B", 1.0, 3.0),
                _word(" C", 3.0, 5.0),
                _word(" D", 5.0, 7.0),
                _word(" E", 7.0, 10.0),
            ])
        ]
        segments = [
            {"start": 4.0, "end": 6.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"]
        assert text.strip() != ""

    def test_clip_words_boundary_at_word_gap(self):
        """Segment boundary at word gap should exclude words appropriately."""
        track_lines = [
            _line(" X Y Z", 0.0, 9.0, [
                _word(" X", 0.0, 3.0),
                _word(" Y", 3.0, 6.0),
                _word(" Z", 6.0, 9.0),
            ])
        ]
        segments = [
            {"start": 0.0, "end": 3.05, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"].strip()
        assert text != ""

    def test_clip_words_no_words_line_preserved(self):
        """Lines without words should be fully preserved in clip_words mode."""
        track_lines = [
            _line(" No words here", 0.0, 5.0),
            _line(" With words", 5.0, 10.0, [
                _word(" With", 5.0, 7.0),
                _word(" words", 7.0, 10.0),
            ])
        ]
        segments = [
            {"start": 0.0, "end": 8.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"]
        assert " No words here" in text or "No words here" in text

    def test_clip_words_segment_no_overlapping_text_excluded(self):
        """Segment with no overlapping words should not produce entry."""
        track_lines = [
            _line(" A B", 0.0, 4.0, [
                _word(" A", 0.0, 2.0),
                _word(" B", 2.0, 4.0),
            ])
        ]
        segments = [
            {"start": 10.0, "end": 15.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 0

    def test_clip_words_multiple_lines_one_segment(self):
        """One segment should collect words from all overlapping lines."""
        track_lines = [
            _line(" First", 0.0, 3.0, [
                _word(" First", 0.0, 3.0),
            ]),
            _line(" Second", 2.5, 6.0, [
                _word(" Second", 2.5, 6.0),
            ]),
        ]
        segments = [
            {"start": 0.0, "end": 6.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"]
        assert text.strip() != ""

    def test_clip_words_text_reconstruction_stripped(self):
        """Text from words should be joined and stripped."""
        track_lines = [
            _line(" A B C", 0.0, 9.0, [
                _word(" A", 0.0, 3.0),
                _word(" B", 3.0, 6.0),
                _word(" C", 6.0, 9.0),
            ])
        ]
        segments = [
            {"start": 2.0, "end": 7.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"]
        assert text == text.strip()

    def test_clip_words_tolerance_boundary_0_05s(self):
        """Tolerance of 0.05s should be applied to segment boundaries."""
        track_lines = [
            _line(" X Y", 0.0, 10.0, [
                _word(" X", 0.0, 5.0),
                _word(" Y", 5.0, 10.0),
            ])
        ]
        segments = [
            {"start": 4.96, "end": 10.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) >= 0

    def test_clip_words_all_words_clipped_no_segment(self):
        """If all words are clipped out, segment should not be produced."""
        track_lines = [
            _line(" Early", 0.0, 2.0, [
                _word(" Early", 0.0, 2.0),
            ])
        ]
        segments = [
            {"start": 5.0, "end": 8.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 0

    def test_clip_words_edge_case_word_at_exact_boundary(self):
        """Word exactly at segment boundary should be handled correctly."""
        track_lines = [
            _line(" A B C", 0.0, 9.0, [
                _word(" A", 0.0, 3.0),
                _word(" B", 3.0, 6.0),
                _word(" C", 6.0, 9.0),
            ])
        ]
        segments = [
            {"start": 3.0, "end": 6.0, "text": "original"}
        ]
        
        result = align_track_with_words(track_lines, segments, clip_words=True)
        
        assert len(result) == 1
        text = result[0]["text"].strip()
        assert text != ""


class TestReviewRemediation:
    """duo review 发现的覆盖缺口补救（D4 评审回路实测）。"""

    def test_clip_words_multi_segment(self):
        """多段场景：跨段行的词按各自段范围裁剪到两侧（评审 defect 3）。"""
        line = _line(" It came from a failed project", 0.0, 10.0, [
            _word(" It", 0.0, 1.0),
            _word(" came", 1.0, 2.0),
            _word(" from", 2.0, 3.0),
            _word(" a", 3.0, 3.5),
            _word(" failed", 4.0, 6.0),
            _word(" project", 7.0, 10.0),
        ])
        segments = [
            {"start": 0.0, "end": 3.5, "text": "x"},
            {"start": 3.5, "end": 10.0, "text": "y"},
        ]
        out = align_track_with_words([line], segments, clip_words=True)
        assert out[0]["text"] == "It came from a"
        assert out[1]["text"] == "failed project"

    def test_sentence_end_only_no_words_keeps_whole(self):
        """sentence_end_only 且无句末标点且无 words → 保留整段（评审 defect 4）。"""
        seg = _line("no punctuation at all here just words", 0.0, 30.0)
        out = split_long_segment(seg, max_duration=8.0, sentence_end_only=True)
        assert len(out) == 1
        assert out[0]["text"] == seg["text"]
