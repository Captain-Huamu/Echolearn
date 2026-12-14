"""句子完整性拼接单测（用户反馈问题 6）。"""

from app.services.subtitle.sentences import (
    merge_into_sentences,
    should_merge,
)


def _l(text: str, start: float, end: float) -> dict:
    return {"start": start, "end": end, "text": text}


class TestShouldMerge:
    def test_sentence_end_stops(self):
        assert not should_merge(_l("Hello world.", 0, 2), _l("Next one.", 2, 4))
        assert not should_merge(_l("你好吗？", 0, 2), _l("下一句。", 2, 4))

    def test_no_punctuation_merges(self):
        """上行无标点收尾（字幕按画面截断）→ 合并。"""
        assert should_merge(_l("This is a very", 0, 2), _l("important point", 2, 4))

    def test_comma_continuation(self):
        assert should_merge(_l("When you go there,", 0, 2), _l("You will see.", 2, 4))

    def test_conjunction_ending(self):
        assert should_merge(_l("I think that", 0, 2), _l("It works.", 2, 4))

    def test_lowercase_continuation(self):
        assert should_merge(_l("The quick brown", 0, 2), _l("fox jumps over.", 2, 4))

    def test_unclosed_quote(self):
        assert should_merge(_l('He said "hello', 0, 2), _l('world" today.', 2, 4))

    def test_chinese_no_end_punct(self):
        assert should_merge(_l("领导力最关键的品质", 0, 2), _l("是同理心。", 2, 4))


class TestMergeIntoSentences:
    def test_fragments_merged_with_timeline(self):
        """半截句合并，时间轴取首行 start ~ 末行 end。"""
        lines = [
            _l("The most important", 0.0, 1.5),
            _l("quality of a leader", 1.5, 3.0),
            _l("is empathy.", 3.0, 4.0),
            _l("Next sentence here.", 4.5, 6.0),
        ]
        out = merge_into_sentences(lines)
        assert len(out) == 2
        assert out[0]["text"] == "The most important quality of a leader is empathy."
        assert out[0]["start"] == 0.0 and out[0]["end"] == 4.0
        assert out[1]["text"] == "Next sentence here."

    def test_chinese_merge(self):
        lines = [
            _l("罗伯特·迪尔茨融合50年研究", 0.0, 2.0),
            _l("与实践，构建了一套体系。", 2.0, 4.0),
        ]
        out = merge_into_sentences(lines)
        assert len(out) == 1

    def test_complete_sentences_untouched(self):
        lines = [_l("First one.", 0, 2), _l("Second one.", 2.5, 4)]
        assert len(merge_into_sentences(lines)) == 2

    def test_words_and_notes_preserved(self):
        """拼句时词级时间戳拼接、notes 连接。"""
        lines = [
            {"start": 0.0, "end": 1.0, "text": "Hello", "words": [{"word": "Hello"}], "notes": "n1"},
            {"start": 1.0, "end": 2.0, "text": "world.", "words": [{"word": "world"}], "notes": "n2"},
        ]
        out = merge_into_sentences(lines)
        assert [w["word"] for w in out[0]["words"]] == ["Hello", "world"]
        assert out[0]["notes"] == "n1 / n2"

    def test_long_sentence_splits_at_clause(self):
        """拼句后 >10s 的按从句边界（逗号+连词）拆分。"""
        text = "When you look at the evidence carefully, you will see that the answer is obvious."
        lines = [_l(text, 0.0, 12.0)]
        out = merge_into_sentences(lines)
        assert len(out) == 2
        assert out[0]["text"].endswith(",")
        assert "you will see" in out[1]["text"]
        assert out[0]["end"] == out[1]["start"]

    def test_short_lines_also_merged(self):
        """单行过短且无标点（如画面上一个词一行的标题字）也合并。"""
        lines = [_l("理论", 0.0, 0.5), _l("体系", 0.5, 1.0), _l("完整。", 1.0, 1.8)]
        out = merge_into_sentences(lines)
        assert len(out) == 1
        assert out[0]["text"] == "理论 体系 完整。"
