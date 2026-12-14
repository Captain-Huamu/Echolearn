"""批次 3 单测：AI 语义断句 / LLM 清洗（全部 mock）。"""

import json

import pytest

from app.services.llm.base import LLMMessage, LLMResponse
from app.services.llm.prompt_loader import render_prompt
from app.services.subtitle.llm_clean import clean_lines_llm, judge_zone_llm
from app.services.subtitle.llm_segment import (
    LLMResegmentError,
    assemble_segments,
    llm_analyze,
    parse_analysis_response,
    validate_groups,
)


# ---------- 分组校验 ----------

class TestValidateGroups:
    def test_valid(self):
        assert validate_groups([[0, 1], [2], [3, 4]], 5) == [[0, 1], [2], [3, 4]]

    def test_unsorted_groups_normalized(self):
        assert validate_groups([[3, 4], [0, 1], [2]], 5) == [[0, 1], [2], [3, 4]]

    def test_missing_line_fails(self):
        with pytest.raises(LLMResegmentError, match="覆盖不完整"):
            validate_groups([[0, 1], [3, 4]], 5)

    def test_overlap_fails(self):
        with pytest.raises(LLMResegmentError, match="覆盖不完整|重复"):
            validate_groups([[0, 1, 2], [2, 3, 4]], 5)

    def test_out_of_range_fails(self):
        with pytest.raises(LLMResegmentError, match="覆盖不完整"):
            validate_groups([[0, 1], [2, 5]], 5)

    def test_gap_fails(self):
        with pytest.raises(LLMResegmentError, match="覆盖不完整|不连续"):
            validate_groups([[0], [2], [3]], 4)

    def test_empty_fails(self):
        with pytest.raises(LLMResegmentError):
            validate_groups([], 3)
        with pytest.raises(LLMResegmentError):
            validate_groups([[0]], 0)


class TestParseAnalysisResponse:
    def test_clean(self):
        out = parse_analysis_response(
            '{"sentences": [{"lines": [0], "clauses": [{"text": "Hello.", "can_split_before": false, "reason": "句首"}]}]}'
        )
        assert len(out) == 1
        assert out[0]["lines"] == [0]
        assert out[0]["clauses"][0]["can_split_before"] is False

    def test_fenced(self):
        out = parse_analysis_response(
            '```json\n{"sentences": [{"lines": [0], "clauses": [{"text": "Hi.", "can_split_before": false}]}]}\n```'
        )
        assert len(out) == 1

    def test_invalid(self):
        with pytest.raises(LLMResegmentError):
            parse_analysis_response("no json")
        with pytest.raises(LLMResegmentError):
            parse_analysis_response('{"wrong": []}')
        with pytest.raises(LLMResegmentError):
            parse_analysis_response('{"sentences": []}')
        with pytest.raises(LLMResegmentError):
            parse_analysis_response('{"sentences": [{"lines": [0], "clauses": []}]}')


# ---------- llm_analyze 端到端（mock provider） ----------

class _MockProvider:
    def __init__(self, content: str):
        self.content = content
        self.calls = 0

    def chat(self, messages, temperature=0.3, json_mode=False):
        self.calls += 1
        return LLMResponse(content=self.content)


def _analysis_json(groups_with_clauses) -> str:
    """构造层级分析响应：[([行号...], [(分句文本, 可拆)]...)]。"""
    sentences = [
        {
            "lines": lines,
            "clauses": [
                {"text": t, "can_split_before": split, "reason": "r"}
                for t, split in clauses
            ],
        }
        for lines, clauses in groups_with_clauses
    ]
    return json.dumps({"sentences": sentences}, ensure_ascii=False)


class TestLlmAnalyze:
    def test_end_to_end_hierarchical(self, tmp_path, monkeypatch):
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        lines = [
            {"start": 0.0, "end": 1.0, "text": "The most important",
             "words": [{"word": " The", "start": 0.0, "end": 0.3},
                       {"word": " most", "start": 0.3, "end": 0.6},
                       {"word": " important", "start": 0.6, "end": 1.0}]},
            {"start": 1.0, "end": 2.0, "text": "quality is",
             "words": [{"word": " quality", "start": 1.0, "end": 1.5},
                       {"word": " is", "start": 1.5, "end": 2.0}]},
            {"start": 2.0, "end": 3.0, "text": "empathy.",
             "words": [{"word": " empathy.", "start": 2.0, "end": 3.0}]},
        ]
        provider = _MockProvider(_analysis_json([
            ([0, 1, 2], [("The most important quality", False),
                         ("is empathy.", True)]),
        ]))
        out = llm_analyze(lines, provider)
        assert provider.calls == 1
        assert len(out) == 1
        assert out[0]["start"] == 0.0 and out[0]["end"] == 3.0
        assert out[0]["text"] == "The most important quality is empathy."
        # 分句边界落到词级时间戳
        c0, c1 = out[0]["clauses"]
        assert c0["text"] == "The most important quality"
        assert c0["end"] == 1.5 and c1["start"] == 1.5
        assert c1["can_split_before"] is True

    def test_partial_words_interpolated(self, tmp_path, monkeypatch):
        """部分行缺词级时间戳 → 分句边界按字符比例插值（不报错）。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        lines = [
            {"start": 0.0, "end": 5.0, "text": "Hello world",
             "words": [{"word": " Hello", "start": 0.0, "end": 2.5}]},
            {"start": 5.0, "end": 10.0, "text": "and goodbye"},  # 无 words
        ]
        provider = _MockProvider(_analysis_json([
            ([0, 1], [("Hello world", False), ("and goodbye", True)]),
        ]))
        out = llm_analyze(lines, provider)
        c0, c1 = out[0]["clauses"]
        assert c0["start"] == 0.0 and c1["end"] == 10.0
        assert 4.0 < c0["end"] < 6.0  # 插值中点附近

    def test_provider_failure_raises(self):
        class BadProvider:
            def chat(self, *a, **k):
                raise RuntimeError("LLM 不可用")

        with pytest.raises(LLMResegmentError, match="调用失败"):
            llm_analyze([{"start": 0, "end": 1, "text": "x"}], BadProvider())

    def test_invalid_groups_raises(self, tmp_path, monkeypatch):
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        provider = _MockProvider(_analysis_json([([0, 0], [("a", False)])]))
        with pytest.raises(LLMResegmentError):
            llm_analyze(
                [{"start": 0, "end": 1, "text": "a"}, {"start": 1, "end": 2, "text": "b"}],
                provider,
            )

    def test_clause_text_mismatch_raises(self, tmp_path, monkeypatch):
        """分句拼接与原文不一致 → 报错降级（防 LLM 改写原文）。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        provider = _MockProvider(_analysis_json([([0], [("被改写的文本", False)])]))
        with pytest.raises(LLMResegmentError, match="不一致|映射"):
            llm_analyze([{"start": 0, "end": 1, "text": "original text"}], provider)

    def test_batch_retry_on_validation_failure(self, tmp_path, monkeypatch):
        """单批校验失败（组间不连续/顺序回退/覆盖不完整）自动重试同批，成功即不再整视频降级。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")

        class FlakyProvider:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, temperature=0.3, json_mode=False):
                self.calls += 1
                if self.calls == 1:
                    # 覆盖不完整（缺行 1）→ 触发校验失败重试
                    return LLMResponse(
                        content=_analysis_json([([0], [("a", False)]), ([2], [("c", False)])])
                    )
                return LLMResponse(content=_analysis_json([([0, 1, 2], [("a b c", False)])]))

        lines = [
            {"start": 0, "end": 1, "text": "a"},
            {"start": 1, "end": 2, "text": "b"},
            {"start": 2, "end": 3, "text": "c"},
        ]
        provider = FlakyProvider()
        out = llm_analyze(lines, provider, video_id=9)
        assert provider.calls == 2
        assert len(out) == 1
        assert out[0]["text"] == "a b c"


# ---------- 本地组装（按等级） ----------

def _clause(text, start, end, can_split):
    return {"text": text, "start": start, "end": end, "can_split_before": can_split, "reason": ""}


def _sentence(text, start, end, clauses):
    return {"text": text, "start": start, "end": end, "clauses": clauses}


class TestAssembleSegments:
    def test_independent_sentences_never_merged(self):
        """两个正常长度独立完整句绝不合并成一段。"""
        sents = [
            _sentence("First sentence here.", 0.0, 6.0, [_clause("First sentence here.", 0.0, 6.0, False)]),
            _sentence("Second sentence here.", 6.5, 12.0, [_clause("Second sentence here.", 6.5, 12.0, False)]),
        ]
        out = assemble_segments(sents, level=1)
        assert len(out) == 2

    def test_two_short_sentences_not_mechanically_merged(self):
        """两句都很短也不本地合并——合并/拆分只信 AI 的边界（AI 在提示词里判断）。"""
        sents = [
            _sentence("Yes.", 0.0, 1.5, [_clause("Yes.", 0.0, 1.5, False)]),
            _sentence("I agree.", 2.0, 3.5, [_clause("I agree.", 2.0, 3.5, False)]),
        ]
        out = assemble_segments(sents, level=1)  # 上限 8s，合计 3.5s
        assert len(out) == 2
        assert out[0]["text"] == "Yes."
        assert out[1]["text"] == "I agree."

    def test_long_sentence_splits_only_at_allowed_boundaries(self):
        """长难句只在 can_split_before=true 的分句边界拆。"""
        clauses = [
            _clause("He said that", 0.0, 3.0, False),
            _clause("the plan which we made together", 3.0, 8.0, False),   # 定语从句不可拆
            _clause("and it worked well.", 8.0, 13.0, True),               # and 并列可拆
            _clause("because everyone helped.", 13.0, 17.0, False),        # because 不可拆
        ]
        sents = [_sentence(" ".join(c["text"] for c in clauses), 0.0, 17.0, clauses)]
        out = assemble_segments(sents, level=1)  # 上限 8s
        # 唯一允许拆的点在 8s 处（and 前）
        assert len(out) == 2
        assert out[0]["end"] == 8.0
        assert out[0]["text"].endswith("together")
        assert out[1]["text"].startswith("and it worked")

    def test_long_sentence_no_allowed_boundary_kept_whole(self):
        """长句没有任何允许拆的点 → 整句保留（不在非法点强拆）。"""
        clauses = [
            _clause("He said that", 0.0, 4.0, False),
            _clause("the plan which we made together would work.", 4.0, 18.0, False),
        ]
        sents = [_sentence("He said that the plan which we made together would work.", 0.0, 18.0, clauses)]
        out = assemble_segments(sents, level=1)
        assert len(out) == 1
        assert out[0]["end"] == 18.0

    def test_level_targets_differ(self):
        """同一份层级分析，不同等级组装出不同粗细的段（等级 3 更倾向整句）。"""
        clauses = [
            _clause("First part of the sentence,", 0.0, 5.0, False),
            _clause("and the second part.", 5.0, 10.0, True),
        ]
        sents = [_sentence("First part of the sentence, and the second part.", 0.0, 10.0, clauses)]
        lv1 = assemble_segments(sents, level=1)  # 上限 8s → 拆
        lv3 = assemble_segments(sents, level=3)  # 上限 15s → 整句
        assert len(lv1) == 2
        assert len(lv3) == 1


# ---------- LLM 清洗与区域判断 ----------

class TestJudgeZone:
    def _probes(self):
        return [
            [{"text": "大标题", "y_center": 0.1, "confidence": 0.9},
             {"text": f"字幕句{i}", "y_center": 0.9, "confidence": 0.9}]
            for i in range(4)
        ]

    def test_valid_zone(self):
        provider = _MockProvider('{"zone_ymin": 0.8, "zone_ymax": 1.0, "persistent_texts": ["大标题"], "reason": "底部"}')
        zone, persistent = judge_zone_llm(self._probes(), provider)
        assert zone == (0.8, 1.0)
        assert persistent == ["大标题"]

    def test_invalid_json_fallback(self):
        provider = _MockProvider("不是 JSON")
        zone, persistent = judge_zone_llm(self._probes(), provider)
        assert zone is None and persistent == []

    def test_bad_range_fallback(self):
        provider = _MockProvider('{"zone_ymin": 0.9, "zone_ymax": 0.3, "persistent_texts": []}')
        zone, _ = judge_zone_llm(self._probes(), provider)
        assert zone is None

    def test_provider_failure_fallback(self):
        class BadProvider:
            def chat(self, *a, **k):
                raise RuntimeError("x")

        zone, persistent = judge_zone_llm(self._probes(), BadProvider())
        assert zone is None and persistent == []


class TestCleanLines:
    def _lines(self):
        return [
            {"start": 0.0, "end": 1.0, "text": "正常字幕一"},
            {"start": 1.0, "end": 2.0, "text": "广告条"},
            {"start": 2.0, "end": 3.0, "text": "正常字幕二"},
        ]

    def test_clean_with_drop_and_fix(self):
        content = json.dumps([
            {"start": 0.0, "end": 1.0, "text": "正常字幕一"},
            {"start": 1.0, "end": 2.0, "text": "广告条", "drop": True},
            {"start": 2.0, "end": 3.0, "text": "正常字幕二（已修正）"},
        ], ensure_ascii=False)
        out, dropped = clean_lines_llm(self._lines(), _MockProvider(content))
        assert dropped == 1
        assert len(out) == 2
        assert out[1]["text"] == "正常字幕二（已修正）"

    def test_count_mismatch_keeps_original(self):
        out, dropped = clean_lines_llm(self._lines(), _MockProvider('[{"start":0,"end":1,"text":"x"}]'))
        assert len(out) == 3 and dropped == 0  # 校验不过保留原文

    def test_timestamp_mismatch_keeps_original(self):
        content = json.dumps([
            {"start": 0.0, "end": 1.0, "text": "a"},
            {"start": 1.0, "end": 9.9, "text": "b"},
            {"start": 2.0, "end": 3.0, "text": "c"},
        ])
        out, dropped = clean_lines_llm(self._lines(), _MockProvider(content))
        assert len(out) == 3 and dropped == 0

    def test_provider_failure_keeps_original(self):
        class BadProvider:
            def chat(self, *a, **k):
                raise RuntimeError("x")

        out, dropped = clean_lines_llm(self._lines(), BadProvider())
        assert len(out) == 3 and dropped == 0


class TestMinimalInterventionPrompt:
    """防回归：zh2en 校对提示词必须保持「最小干预」原则（听写忠实性优先）。"""

    def test_zh2en_prompt_has_minimal_intervention(self):
        out = render_prompt(
            "translate_zh2en", segments_json="[]",
            context_before="x", context_after="y", count=1,
        )
        assert "最小干预" in out
        assert "忠实于实际发音" in out
        assert "听写参考答案" in out
        assert "宁可不改" in out
        # 禁止润色改写的反例必须在
        assert "run out of funding" in out
        # notes 空串约定
        assert "空字符串" in out


class TestResegmentCache:
    """层级分析缓存：命中直接用、内容变化失效、与等级无关（改等级零 LLM 调用重组装）。"""

    def test_cache_hit_and_invalidate(self, tmp_path, monkeypatch):
        from app.services.subtitle import llm_segment

        cache_dir = tmp_path / "reseg_cache"
        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", cache_dir)

        lines = [
            {"start": 0.0, "end": 1.0, "text": "Hello world"},
            {"start": 1.0, "end": 2.0, "text": "How are you"},
        ]
        calls = {"n": 0}
        resp = _analysis_json([([0, 1], [("Hello world", False), ("How are you", False)])])

        class CountingProvider:
            def chat(self, *a, **k):
                calls["n"] += 1
                return LLMResponse(content=resp)

        # 第一次：调 LLM 并写缓存
        out1 = llm_segment.llm_analyze(lines, CountingProvider(), video_id=1)
        assert calls["n"] == 1
        assert len(out1) == 1
        assert len(out1[0]["clauses"]) == 2

        # 第二次（同内容）：命中缓存，不调 LLM
        out2 = llm_segment.llm_analyze(lines, CountingProvider(), video_id=1)
        assert calls["n"] == 1
        assert out2 == out1

        # 内容变化（基准轨重跑）→ 缓存失效重算
        lines_changed = lines + [{"start": 2.0, "end": 3.0, "text": "Fine"}]
        resp3 = _analysis_json([([0, 1], [("Hello world", False), ("How are you", False)]),
                                ([2], [("Fine", False)])])

        class ThreeLineProvider:
            def chat(self, *a, **k):
                calls["n"] += 1
                return LLMResponse(content=resp3)

        llm_segment.llm_analyze(lines_changed, ThreeLineProvider(), video_id=1)
        assert calls["n"] == 2

    def test_level_switch_zero_llm_calls(self, tmp_path, monkeypatch):
        """缓存的是层级分析（不含等级）：改学习等级后本地重组装，零 LLM 调用。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        lines = [
            {"start": 0.0, "end": 5.0, "text": "First part of the sentence,"},
            {"start": 5.0, "end": 10.0, "text": "and the second part."},
        ]
        calls = {"n": 0}
        resp = _analysis_json([([0, 1], [("First part of the sentence,", False),
                                         ("and the second part.", True)])])

        class CountingProvider:
            def chat(self, *a, **k):
                calls["n"] += 1
                return LLMResponse(content=resp)

        analysis1 = llm_segment.llm_analyze(lines, CountingProvider(), video_id=2)
        lv1 = assemble_segments(analysis1, level=1)
        # 模拟「设置页改等级 3 后重新断句」：再次分析命中缓存
        analysis2 = llm_segment.llm_analyze(lines, CountingProvider(), video_id=2)
        lv3 = assemble_segments(analysis2, level=3)
        assert calls["n"] == 1  # 全程只调 1 次 LLM
        assert len(lv1) == 2    # 等级 1（上限 8s）：在 and 边界拆开
        assert len(lv3) == 1    # 等级 3（上限 15s）：整句保留


class TestUserLevel:
    """断句学习等级计算。"""

    def test_levels(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from app.models import Base, DictationAttempt
        from app.services.subtitle.llm_segment import compute_user_level

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()

        assert compute_user_level(db) == 1  # 无记录 → 新手

        # 进阶：30 句均分 75
        for i in range(30):
            db.add(DictationAttempt(segment_id=1, user_input="x", reference_track="en_asr", score=75.0))
        db.commit()
        assert compute_user_level(db) == 2

        # 熟练：60 句均分 90
        for i in range(30):
            db.add(DictationAttempt(segment_id=1, user_input="x", reference_track="en_asr", score=90.0))
        db.commit()
        assert compute_user_level(db) == 3
        db.close()


# ---------- 共享边界行（whisper 一行含两句） ----------

class TestSharedBoundaryLine:
    def test_validate_allows_shared_boundary(self):
        from app.services.subtitle.llm_segment import validate_sentence_groups

        # 相邻句共享边界行 2
        groups = validate_sentence_groups([[0, 1, 2], [2, 3]], 4)
        assert groups == [[0, 1, 2], [2, 3]]

    def test_validate_allows_gap_and_rejects_regression(self):
        from app.services.subtitle.llm_segment import validate_sentence_groups

        # 覆盖缺口不再判失败（词流映射按 clause 文本兜底）
        assert validate_sentence_groups([[0], [2]], 3) == [[0], [2]]  # 缺行 1
        with pytest.raises(LLMResegmentError, match="顺序回退"):
            validate_sentence_groups([[1], [0], [2]], 3)  # 覆盖完整但顺序错乱

    def test_validate_allows_triple_shared_line(self):
        """一行含三句片段时允许三句共享（词流映射负责精确切分）。"""
        from app.services.subtitle.llm_segment import validate_sentence_groups

        groups = validate_sentence_groups([[0, 1], [1], [1, 2]], 3)
        assert groups == [[0, 1], [1], [1, 2]]

    def test_word_stream_splits_shared_line(self, tmp_path, monkeypatch):
        """词流映射：共享边界行在词级切开，两句时间轴不重叠。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        # 行 1 含两句：前半 "goal." 属句 0，后半 "We win." 属句 1
        lines = [
            {"start": 0.0, "end": 2.0, "text": "Growth is the",
             "words": [{"word": " Growth", "start": 0.0, "end": 0.7},
                       {"word": " is", "start": 0.7, "end": 1.0},
                       {"word": " the", "start": 1.0, "end": 2.0}]},
            {"start": 2.0, "end": 5.0, "text": "goal. We win.",
             "words": [{"word": " goal.", "start": 2.0, "end": 3.0},
                       {"word": " We", "start": 3.5, "end": 4.0},
                       {"word": " win.", "start": 4.0, "end": 5.0}]},
        ]
        resp = json.dumps({"sentences": [
            {"lines": [0, 1], "clauses": [
                {"text": "Growth is the goal.", "can_split_before": False, "reason": "句首"}]},
            {"lines": [1], "clauses": [
                {"text": "We win.", "can_split_before": False, "reason": "句首"}]},
        ]})

        class P:
            def chat(self, *a, **k):
                return LLMResponse(content=resp)

        out = llm_analyze(lines, P(), video_id=3)
        assert len(out) == 2
        assert out[0]["text"] == "Growth is the goal."
        assert out[0]["end"] == 3.0            # 句 0 结束在 goal. 词尾（行内）
        assert out[1]["text"] == "We win."
        assert out[1]["start"] == 3.5          # 句 1 从 We 词头开始
        assert out[0]["end"] <= out[1]["start"]  # 词级切开，时间不重叠

    def test_word_stream_covers_gap_in_lines(self, tmp_path, monkeypatch):
        """lines 字段漏行（覆盖缺口）不再判失败：词流映射按 clause 文本补全，词不丢。"""
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        lines = [
            {"start": 0.0, "end": 1.0, "text": "hello",
             "words": [{"word": " hello", "start": 0.0, "end": 1.0}]},
            {"start": 1.0, "end": 2.0, "text": "world",
             "words": [{"word": " world", "start": 1.0, "end": 2.0}]},
            {"start": 2.0, "end": 3.0, "text": "bye",
             "words": [{"word": " bye", "start": 2.0, "end": 3.0}]},
        ]
        # lines 漏了行 1，但 clause 文本覆盖全部三个词
        resp = json.dumps({"sentences": [
            {"lines": [0, 2], "clauses": [
                {"text": "hello world bye", "can_split_before": False, "reason": "句首"}]},
        ]})

        class P:
            def chat(self, *a, **k):
                return LLMResponse(content=resp)

        out = llm_analyze(lines, P(), video_id=8)
        assert len(out) == 1
        assert out[0]["text"] == "hello world bye"
