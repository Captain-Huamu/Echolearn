"""断句优化单测：AI 模式免强拆（>20s 极端保护）+ 降级透明化。

回归背景：AI 语义断句合并的长句被对齐流水线「>8s 强制拆分」再次拆坏
（实例：video 12 "may work over time every day" 19.54-34.56 被中点拆回）。
"""

import asyncio
import json
import logging

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.subtitle import align_service
from app.services.subtitle.align import build_segments
from app.services.subtitle.align_service import AI_MAX_SENTENCE_DURATION, warn_long_ai_sentences
from app.tasks.manager import TaskInfo


def _line(text: str, start: float, end: float) -> dict:
    return {"start": start, "end": end, "text": text}


class TestAiModeNoForceSplit:
    def test_ai_12s_sentence_kept(self):
        """AI 模式：12s 句子不被强拆（机械上限已从 AI 路径移除）。"""
        text = "This is a fairly long sentence that the AI merged on purpose, keep it whole."
        out = build_segments([_line(text, 0.0, 12.0)], max_duration=AI_MAX_SENTENCE_DURATION)
        assert len(out) == 1
        assert out[0]["end"] - out[0]["start"] == pytest.approx(12.0)
        assert out[0]["text"] == text

    def test_ai_over_20s_split_with_warning(self, caplog):
        """AI 模式：>20s 极端保护仍拆分，并记 warning 日志。"""
        text = "word " * 60 + "end"
        lines = [_line(text, 0.0, 25.0)]
        with caplog.at_level(logging.WARNING, logger="app.services.subtitle.align_service"):
            n = warn_long_ai_sentences(lines)
        assert n == 1
        assert any("警告性拆分" in r.message for r in caplog.records)

        out = build_segments(lines, max_duration=AI_MAX_SENTENCE_DURATION)
        assert len(out) >= 2

    def test_ai_under_20s_no_warning(self, caplog):
        with caplog.at_level(logging.WARNING, logger="app.services.subtitle.align_service"):
            assert warn_long_ai_sentences([_line("x", 0.0, 19.9)]) == 0

    def test_heuristic_12s_still_split(self):
        """启发式模式规则完全不变：12s 句子仍按 8s 上限强拆。"""
        text = "word " * 30 + "end"
        out = build_segments([_line(text, 0.0, 12.0)])  # 默认 max_duration=8s
        assert len(out) >= 2


# ---------- 端到端：run_align llm 模式 ----------

def _setup_video(db, tmp_path, lines):
    """建视频 + en_asr 轨（CC JSON 文件）。"""
    sub = tmp_path / "asr.json"
    sub.write_text(
        json.dumps({"body": [{"from": l["start"], "to": l["end"], "content": l["text"]} for l in lines]}),
        encoding="utf-8",
    )
    v = Video(title="t", source_type="bilibili", source_url="https://www.bilibili.com/video/BV1xxxxxxxxx1")
    db.add(v)
    db.flush()
    db.add(SubtitleTrack(video_id=v.id, kind="en_asr", language="en",
                         source="whisper", file_path=str(sub)))
    db.commit()
    return v


@pytest.fixture()
def align_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/a.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(align_service, "SessionLocal", Session)
    db = Session()
    yield db, tmp_path
    db.close()


class TestRunAlignLlmMode:
    def test_llm_long_sentence_survives(self, align_db, monkeypatch):
        """端到端回归（video 12 案例）：AI 合并的 15s 长句经流水线后完整保留。"""
        db, tmp_path = align_db
        raw = [_line("Part one of a sentence", 0.0, 5.0),
               _line("may work over time every day", 5.0, 15.0)]
        v = _setup_video(db, tmp_path, raw)

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            return ([{
                "text": "Part one of a sentence may work over time every day",
                "start": 0.0, "end": 15.0,
                "clauses": [{"text": "Part one of a sentence may work over time every day",
                             "start": 0.0, "end": 15.0, "can_split_before": False, "reason": "句首"}],
            }], produced_by or "kimi-cli", False)

        monkeypatch.setattr(
            "app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze
        )
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-align-llm", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        segs = db.scalars(select(Segment).where(Segment.video_id == v.id)).all()
        assert len(segs) == 1  # 未被 8s 强拆（唯一分句边界不允许拆）
        assert segs[0].end - segs[0].start == pytest.approx(15.0)
        assert db.get(Video, v.id).align_mode == "llm"
        assert "fallback" not in task.metadata

    def test_llm_fallback_marks_metadata(self, align_db, monkeypatch):
        """best-effort 场景（strict_llm=False，如下载/导入收尾）：降级启发式仍算完成，
        只带 fallback 标记与原因，不计 failed。"""
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])

        def boom(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            raise RuntimeError("kimi CLI 输出截断")

        monkeypatch.setattr("app.services.subtitle.llm_segment.llm_analyze_provenance", boom)
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-align-fallback", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm", strict_llm=False))

        db.expire_all()
        assert db.get(Video, v.id).align_mode == "heuristic"
        assert task.metadata["fallback"] == "heuristic"
        assert "截断" in task.metadata["fallback_reason"]
        assert any("改用启发式" in line for line in task.logs)
        assert task.status != "failed"  # best-effort：降级不叫失败

    def test_llm_fallback_strict_marks_failed(self, align_db, monkeypatch):
        """显式「AI 断句」指令（strict_llm=True）降级启发式：任务必须计为 failed（用户规则）。"""
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])

        def boom(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            raise RuntimeError("kimi CLI 输出截断")

        monkeypatch.setattr("app.services.subtitle.llm_segment.llm_analyze_provenance", boom)
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-align-strict-fallback", title="AI 断句")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm", strict_llm=True))

        assert task.status == "failed"
        assert "降级" in (task.error or "")
        assert any("任务失败" in line for line in task.logs)


# ---------- 断句收尾（v2）：AI 模式信任 AI 边界 + 提示词版本缓存 ----------

class TestAiModeNoGapMerge:
    def test_ai_mode_no_gap_merge(self):
        """AI 模式：gap<0.3s 的相邻句不再被 merge_short_lines 链成一块。"""
        lines = [
            _line("First complete sentence.", 0.0, 3.0),
            _line("Second complete sentence.", 3.1, 6.0),  # gap=0.1s
        ]
        out = build_segments(lines, max_duration=AI_MAX_SENTENCE_DURATION, merge_short=False)
        assert len(out) == 2
        assert out[0]["text"] == "First complete sentence."

    def test_ai_mode_short_line_kept(self):
        """AI 模式：<0.8s 短句也不并入上一句。"""
        lines = [_line("Main sentence here.", 0.0, 4.0), _line("Yes.", 5.0, 5.5)]
        out = build_segments(lines, max_duration=AI_MAX_SENTENCE_DURATION, merge_short=False)
        assert len(out) == 2

    def test_heuristic_still_merges(self):
        """启发式路径不变：gap<0.3s 相邻行仍合并。"""
        lines = [
            _line("First complete sentence.", 0.0, 3.0),
            _line("Second complete sentence.", 3.1, 6.0),
        ]
        out = build_segments(lines)
        assert len(out) == 1

    def test_run_align_llm_keeps_ai_boundaries(self, align_db, monkeypatch):
        """端到端：AI 给出的两个相邻正常长度句（gap 0.1s）经流水线后仍是两段。"""
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("raw line", 0.0, 12.0)])

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            return ([
                {"text": "Growth is the goal.", "start": 0.0, "end": 6.0,
                 "clauses": [{"text": "Growth is the goal.", "start": 0.0, "end": 6.0,
                              "can_split_before": False, "reason": "句首"}]},
                {"text": "We are only executors.", "start": 6.1, "end": 12.0,
                 "clauses": [{"text": "We are only executors.", "start": 6.1, "end": 12.0,
                              "can_split_before": False, "reason": "句首"}]},
            ], produced_by, False)

        monkeypatch.setattr(
            "app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze
        )
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-align-nomerge", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        segs = db.scalars(
            select(Segment).where(Segment.video_id == v.id).order_by(Segment.index)
        ).all()
        assert len(segs) == 2
        assert db.get(Video, v.id).align_mode == "llm"


class TestPromptV4:
    def test_prompt_hierarchical_contract(self):
        """提示词必须含层级化结构契约：半截句铁律 + can_split_before 标准 + 听写目的。"""
        from app.services.llm.prompt_loader import render_prompt

        out = render_prompt("resegment", lines_json="[]", count=1, count_minus_one=0)
        assert "绝不输出半截句" in out
        assert "can_split_before" in out
        assert "定语从句" in out
        assert "练听力" in out
        assert "小写字母开头" in out

    def test_prompt_substitutes_subtitle_data(self):
        """字幕行数据与行数必须真正替换进提示词（回归：曾把 {{var}} 误写成双花括号，
        导致 {lines_json}/{count} 不被替换、Sider 收到全提示词却无字幕）。"""
        from app.services.llm.prompt_loader import render_prompt

        out = render_prompt(
            "resegment",
            lines_json='[{"index": 0, "text": "Hello world."}]',
            count=1, count_minus_one=0,
        )
        assert "Hello world." in out  # 字幕数据已渲染
        assert "共 1 行" in out       # count 已渲染


class TestCachePromptVersion:
    def test_prompt_version_bump_invalidates_cache(self, tmp_path, monkeypatch):
        """PROMPT_VERSION 变化 → 同内容缓存失效，重新调 LLM。"""
        from app.services.subtitle import llm_segment
        from app.services.llm.base import LLMResponse

        cache_dir = tmp_path / "reseg_cache"
        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", cache_dir)

        lines = [
            {"start": 0.0, "end": 1.0, "text": "Hello world"},
            {"start": 1.0, "end": 2.0, "text": "How are you"},
        ]
        calls = {"n": 0}
        resp = json.dumps({"sentences": [
            {"lines": [0, 1], "clauses": [
                {"text": "Hello world", "can_split_before": False, "reason": "句首"},
                {"text": "How are you", "can_split_before": False, "reason": "独立句"},
            ]}
        ]})

        class CountingProvider:
            def chat(self, *a, **k):
                calls["n"] += 1
                return LLMResponse(content=resp)

        llm_segment.llm_analyze(lines, CountingProvider(), video_id=7)
        assert calls["n"] == 1
        # 同版本：命中缓存
        llm_segment.llm_analyze(lines, CountingProvider(), video_id=7)
        assert calls["n"] == 1
        # bump 版本：缓存失效，重新调 LLM
        monkeypatch.setattr(llm_segment, "PROMPT_VERSION", "v999")
        llm_segment.llm_analyze(lines, CountingProvider(), video_id=7)
        assert calls["n"] == 2


class TestWordConservationAndPunctuation:
    """AI 补标点 + 词守恒：文本用 AI 补好的标点，但词必须与 Whisper 原词逐字一致。"""

    def _words(self, *ws):
        out = []
        t = 0.0
        for w in ws:
            out.append({"word": w, "start": t, "end": t + 0.3})
            t += 0.3
        return out

    def test_word_stream_uses_fable_punctuation(self):
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [{"start": 0.0, "end": 3.0, "text": "Self driven people",
                  "words": self._words(" Self", " driven", " people", " Second", " watch")}]
        sentences = [{
            "lines": [0],
            "clauses": [
                {"text": "Self-driven people.", "can_split_before": False, "reason": "句首"},
                {"text": "Second, watch", "can_split_before": True, "reason": "过渡词"},
            ],
        }]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 1
        assert out[0]["text"] == "Self-driven people. Second, watch"

    def test_word_altered_falls_back_to_original(self):
        """单分句映射失败 → 回归原句（原文词重建整句），不再整批降级。"""
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [{"start": 0.0, "end": 1.0, "text": "Hello",
                  "words": self._words(" Hello")}]
        sentences = [{
            "lines": [0],
            "clauses": [{"text": "World", "can_split_before": False, "reason": "句首"}],
        }]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 1
        assert out[0]["fallback"] is True
        assert out[0]["text"] == "Hello"
        assert [w["word"] for w in out[0]["words"]] == [" Hello"]
        # 无 clauses → 组装阶段视为整句，不再细拆分句
        assert "clauses" not in out[0]

    def test_word_fallback_keeps_other_sentences(self):
        """多句：一句映射失败退回原文，其余句的 AI 分句不受影响。"""
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [
            {"start": 0.0, "end": 1.0, "text": "First fine.",
             "words": self._words(" First", " fine.")},
            {"start": 1.0, "end": 2.0, "text": "Second bad.",
             "words": self._words(" Second", " bad.")},
        ]
        sentences = [
            {"lines": [0], "clauses": [
                {"text": "First fine.", "can_split_before": False, "reason": "句首"}]},
            {"lines": [1], "clauses": [
                {"text": "Second wrong.", "can_split_before": False, "reason": "句首"}]},
        ]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 2
        assert out[0].get("fallback") is None
        assert out[0]["text"] == "First fine."
        assert out[1]["fallback"] is True
        assert out[1]["text"] == "Second bad."

    def test_word_mid_sentence_fallback_returns_whole_sentence(self):
        """分句 2 映射失败 → 整句退回原文（丢弃该句已成功的分句拆分，仍保时间戳正确）。"""
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [{"start": 0.0, "end": 2.0,
                  "text": "One two three four.",
                  "words": self._words(" One", " two", " three", " four.")}]
        sentences = [{
            "lines": [0],
            "clauses": [
                {"text": "One two.", "can_split_before": False, "reason": "句首"},
                {"text": "Five six.", "can_split_before": True, "reason": "新句"},
            ],
        }]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 1
        assert out[0]["fallback"] is True
        assert out[0]["text"] == "One two three four."
        assert [w["word"] for w in out[0]["words"]] == [" One", " two", " three", " four."]

    def test_word_uncovered_tail_falls_back(self):
        """LLM 漏词导致尾部未覆盖 → 剩余词退回原文兜底，而非整批降级。"""
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [{"start": 0.0, "end": 1.2, "text": "A B C",
                  "words": self._words(" A", " B", " C")}]
        sentences = [{
            "lines": [0],
            "clauses": [{"text": "A B", "can_split_before": False, "reason": "句首"}],
        }]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 2
        assert out[0].get("fallback") is None
        assert out[1]["fallback"] is True
        assert out[1]["text"] == "C"
        assert [w["word"] for w in out[1]["words"]] == [" C"]

    def test_word_slightly_altered_maps_fuzzy(self):
        """模型偶发轻微改词（honorated→honored）不整体降级：词流映射仍按顺序切开分句。"""
        from app.services.subtitle.llm_segment import _map_sentences_word_stream

        batch = [{
            "start": 0.0, "end": 6.4,
            "text": "How to master the most honorated yet vital social skills? Responding in conversations.",
            "words": self._words(
                " How", " to", " master", " the", " most", " honorated", " yet",
                " vital", " social", " skills?", " Responding", " in", " conversations.",
            ),
        }]
        sentences = [{
            "lines": [0],
            "clauses": [
                {"text": "How to master the most honored yet vital social skills?",
                 "can_split_before": False, "reason": "句首"},
                {"text": "Responding in conversations.",
                 "can_split_before": True, "reason": "新句"},
            ],
        }]
        out = _map_sentences_word_stream(batch, sentences)
        assert len(out) == 1
        clauses = out[0]["clauses"]
        assert [len(c["words"]) for c in clauses] == [10, 3]
        assert out[0]["text"] == (
            "How to master the most honored yet vital social skills? Responding in conversations."
        )

    def test_assemble_no_short_merge(self):
        from app.services.subtitle.llm_segment import assemble_segments

        sentences = [
            {"start": 0.0, "end": 2.0, "text": "Growth is the goal.",
             "clauses": [{"text": "Growth is the goal.", "start": 0.0, "end": 2.0,
                          "can_split_before": False, "reason": "句首"}]},
            {"start": 2.2, "end": 4.0, "text": "Second, watch their reaction.",
             "clauses": [{"text": "Second, watch their reaction.", "start": 2.2, "end": 4.0,
                          "can_split_before": False, "reason": "句首"}]},
        ]
        # 等级 1 目标时长 5~8s，两句都很短；旧的机械合并会并成一段，现在必须保持两段
        out = assemble_segments(sentences, level=1)
        assert len(out) == 2
        assert out[0]["text"] == "Growth is the goal."
        assert out[1]["text"] == "Second, watch their reaction."

    def test_base_track_keeps_ai_punctuation(self, align_db, monkeypatch):
        """端到端：基准轨 SegmentText 用 AI 补好标点的文本，而非原始词重裁。"""
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("raw line", 0.0, 2.0)])

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            return ([{"text": "Growth is the goal.", "start": 0.0, "end": 2.0,
                      "clauses": [{"text": "Growth is the goal.", "start": 0.0, "end": 2.0,
                                   "can_split_before": False, "reason": "句首"}]}],
                     produced_by, False)

        monkeypatch.setattr(
            "app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze
        )
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-punct", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        track = db.scalar(select(SubtitleTrack).where(SubtitleTrack.video_id == v.id))
        st = db.scalar(select(SegmentText).where(SegmentText.track_id == track.id))
        assert st.text == "Growth is the goal."


class TestSentenceEndOnlySplit:
    """AI 路径警告性拆分：只在句末标点断，无句末标点宁长不断。"""

    def test_over_20s_splits_at_full_stop_not_comma(self):
        text = (
            "I spent weeks on channels, offers and plans, but results were poor. "
            "I realized I only focused on getting traffic, not understanding users."
        )
        out = build_segments(
            [_line(text, 0.0, 25.0)],
            max_duration=AI_MAX_SENTENCE_DURATION, merge_short=False,
            sentence_end_only=True,
        )
        assert len(out) == 2
        # 断点在句号后，不在逗号后
        assert out[0]["text"].endswith("poor.")
        assert out[1]["text"].startswith("I realized")

    def test_over_20s_without_full_stop_kept_whole(self, caplog):
        text = "word, " * 40 + "end"  # 只有逗号，无句末标点
        import logging as _logging

        with caplog.at_level(_logging.WARNING, logger="app.services.subtitle.align"):
            out = build_segments(
                [_line(text, 0.0, 30.0)],
                max_duration=AI_MAX_SENTENCE_DURATION, merge_short=False,
                sentence_end_only=True,
            )
        assert len(out) == 1  # 宁长不断
        assert any("无句末标点" in r.message for r in caplog.records)


class TestClipWords:
    """AI 路径词级裁剪：段边界落在原始行内部时，文本按词级时间戳裁齐。"""

    def _line_with_words(self):
        # 一行 0~10s："It came from a failed project. I spent weeks,"
        return {
            "start": 0.0, "end": 10.0, "text": "It came from a failed project. I spent weeks,",
            "words": [
                {"word": " It", "start": 0.0, "end": 0.4},
                {"word": " came", "start": 0.4, "end": 0.8},
                {"word": " from", "start": 0.8, "end": 1.2},
                {"word": " a", "start": 1.2, "end": 1.4},
                {"word": " failed", "start": 1.4, "end": 2.0},
                {"word": " project.", "start": 2.0, "end": 2.8},
                {"word": " I", "start": 3.2, "end": 3.4},
                {"word": " spent", "start": 3.4, "end": 3.9},
                {"word": " weeks,", "start": 3.9, "end": 4.5},
            ],
        }

    def test_clip_cuts_at_segment_boundary(self):
        from app.services.subtitle.align import align_track_with_words

        line = self._line_with_words()
        segments = [
            {"start": 0.0, "end": 2.8, "text": "It came from a failed project."},
            {"start": 2.8, "end": 10.0, "text": "I spent weeks,"},
        ]
        out = align_track_with_words([line], segments, clip_words=True)
        assert out[0]["text"] == "It came from a failed project."
        assert out[1]["text"] == "I spent weeks,"

    def test_no_clip_default_unchanged(self):
        from app.services.subtitle.align import align_track_with_words

        line = self._line_with_words()
        segments = [
            {"start": 0.0, "end": 2.8, "text": "x"},
            {"start": 2.8, "end": 10.0, "text": "y"},
        ]
        out = align_track_with_words([line], segments)  # 默认不裁剪（启发式路径不变）
        # 行按最大重叠归入段 1（3.2~4.5 的词占 5.5/10 > 一半？0~10 行与段 0 重叠 2.8、段 1 重叠 7.2）
        assert out[1]["text"] == line["text"]

    def test_line_without_words_kept_whole(self):
        from app.services.subtitle.align import align_track_with_words

        line = {"start": 0.0, "end": 5.0, "text": "No word timestamps here."}
        segments = [{"start": 0.0, "end": 5.0, "text": "x"}]
        out = align_track_with_words([line], segments, clip_words=True)
        assert out[0]["text"] == "No word timestamps here."


class TestAlignProviderLabel:
    """AI 断句来源标签：llm 成功记录 provider+模型；降级/启发式置空。"""

    def test_llm_success_records_provider(self, align_db, monkeypatch):
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])

        class FakeProvider:
            name = "deepseek"
            model = "deepseek-chat"

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            return ([{"text": "Hello world.", "start": 0.0, "end": 2.0,
                      "clauses": [{"text": "Hello world.", "start": 0.0, "end": 2.0,
                                   "can_split_before": False, "reason": "句首"}]}],
                     produced_by, False)

        monkeypatch.setattr("app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze)
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: FakeProvider()
        )
        task = TaskInfo(id="t-ap", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        vv = db.get(Video, v.id)
        assert vv.align_mode == "llm"
        assert vv.align_provider == "deepseek"

    def test_fallback_clears_provider(self, align_db, monkeypatch):
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])
        # 先标记一个旧值，降级后应被清空
        v.align_provider = "sider:old"
        db.commit()

        def boom(lines, provider, progress_cb=None, video_id=0):
            raise RuntimeError("LLM 挂了")

        monkeypatch.setattr("app.services.subtitle.llm_segment.llm_analyze_provenance", boom)
        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: object()
        )
        task = TaskInfo(id="t-ap2", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        vv = db.get(Video, v.id)
        assert vv.align_mode == "heuristic"
        assert vv.align_provider is None

    def test_heuristic_clears_provider(self, align_db):
        db, tmp_path = align_db
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])
        v.align_provider = "sider:old"
        v.align_mode = "llm"
        db.commit()
        task = TaskInfo(id="t-ap3", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="heuristic"))
        db.expire_all()
        vv = db.get(Video, v.id)
        assert vv.align_mode == "heuristic"
        assert vv.align_provider is None

    def test_label_helper(self):
        from app.services.subtitle.align_service import align_provider_label

        class DeepSeek:
            name = "deepseek"
            model = "deepseek-chat"

        class OpenAI:
            name = "openai"
            model = "gpt-4o-mini"

        assert align_provider_label(DeepSeek()) == "deepseek"
        assert align_provider_label(OpenAI()) == "openai"


class TestCacheProvenance:
    """断句缓存生产者标签（诚实化）：新缓存读真标签；老缓存（裸数组）命中标 NULL。"""

    def _lines(self):
        return [
            {"start": 0.0, "end": 1.0, "text": "Hello world"},
            {"start": 1.0, "end": 2.0, "text": "How are you"},
        ]

    def test_new_cache_roundtrip_produced_by(self, tmp_path, monkeypatch):
        from app.services.subtitle import llm_segment

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        llm_segment._cache_set("k1", [{"text": "x", "start": 0, "end": 1}],
                               produced_by="sider:claude-fable-5.1")
        analysis, by = llm_segment._cache_get("k1")
        assert by == "sider:claude-fable-5.1"
        assert analysis == [{"text": "x", "start": 0, "end": 1}]

    def test_legacy_cache_no_producer(self, tmp_path, monkeypatch):
        """老格式（裸数组）→ produced_by=None（不瞎标）。"""
        from app.services.subtitle import llm_segment

        d = tmp_path / "c"
        d.mkdir()
        (d / "k2.json").write_text(json.dumps([{"text": "x", "start": 0, "end": 1}]),
                                   encoding="utf-8")
        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", d)
        analysis, by = llm_segment._cache_get("k2")
        assert analysis is not None and by is None

    def test_provenance_wrapper(self, tmp_path, monkeypatch):
        """llm_analyze_provenance：miss 记当前标签；hit 读真实生产者；老缓存 hit 标 None。"""
        from app.services.subtitle import llm_segment
        from app.services.llm.base import LLMResponse

        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", tmp_path / "c")
        lines = self._lines()
        resp = json.dumps({"sentences": [
            {"lines": [0, 1], "clauses": [
                {"text": "Hello world", "can_split_before": False, "reason": "句首"},
                {"text": "How are you", "can_split_before": False, "reason": "独立句"},
            ]}
        ]})

        class P:
            def __init__(self):
                self.calls = 0

            def chat(self, *a, **k):
                self.calls += 1
                return LLMResponse(content=resp)

        p = P()
        # miss：记当前 provider 标签
        a1, by1, hit1 = llm_segment.llm_analyze_provenance(
            lines, p, video_id=88, produced_by="kimi-cli"
        )
        assert (by1, hit1, p.calls) == ("kimi-cli", False, 1)
        # hit：读缓存里的真实生产者（即使当前换了 provider 也不变）
        a2, by2, hit2 = llm_segment.llm_analyze_provenance(
            lines, p, video_id=88, produced_by="sider:claude-fable-5.1"
        )
        assert (by2, hit2, p.calls) == ("kimi-cli", True, 1)
        assert a1 == a2

    def test_align_legacy_cache_keeps_unlabeled(self, align_db, monkeypatch, tmp_path, caplog):
        """端到端：老缓存命中 → align_provider 保持 NULL + 日志提示。"""
        import logging

        from app.services.subtitle import llm_segment

        db, tmp_path2 = align_db
        v = _setup_video(db, tmp_path2, [_line("Hello world.", 0.0, 2.0)])

        # 造老格式缓存（裸数组，键与真实内容一致）
        cache_dir = tmp_path / "legacy_cache"
        cache_dir.mkdir()
        lines = parse_lines = None
        from app.services.subtitle.parser import parse_subtitle

        track_file = db.scalar(
            select(SubtitleTrack.file_path).where(SubtitleTrack.video_id == v.id)
        )
        lines = parse_subtitle(track_file)
        key = llm_segment._cache_key(v.id, sorted(lines, key=lambda x: x["start"]))
        (cache_dir / f"{key}.json").write_text(
            json.dumps([{"start": 0.0, "end": 2.0, "text": "Hello world.",
                         "clauses": [{"text": "Hello world.", "start": 0.0, "end": 2.0,
                                      "can_split_before": False, "reason": "句首"}]}]),
            encoding="utf-8",
        )
        monkeypatch.setattr(llm_segment, "RESEGMENT_CACHE_DIR", cache_dir)

        class FakeSider:
            name = "sider"
            model = "claude-fable-5.1"

        monkeypatch.setattr(
            "app.services.llm.openai_compatible.create_segment_provider", lambda: FakeSider()
        )
        task = TaskInfo(id="t-legacy", title="对齐")
        with caplog.at_level(logging.INFO, logger="app.services.subtitle.llm_segment"):
            asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm"))

        db.expire_all()
        vv = db.get(Video, v.id)
        assert vv.align_mode == "llm"
        assert vv.align_provider is None  # 诚实：老缓存不瞎标
        assert any("无生产者信息" in r.message for r in caplog.records)


class TestRechainTranslate:
    """「先翻译后断句」强制控制链：断句成功且已有 AI 翻译轨 → 自动重跑翻译。"""

    def _run(self, db, tmp_path, monkeypatch, rechain, add_translate_track):
        v = _setup_video(db, tmp_path, [_line("Hello world.", 0.0, 2.0)])
        if add_translate_track:
            db.add(SubtitleTrack(video_id=v.id, kind="zh_ai_translate", language="zh",
                                 source="llm:mock"))
            db.commit()

        def fake_analyze(lines, provider, progress_cb=None, video_id=0, produced_by=None):
            text = lines[0]["text"]
            return ([{"text": text, "start": 0.0, "end": 2.0,
                      "clauses": [{"text": text, "start": 0.0, "end": 2.0,
                                   "can_split_before": False, "reason": "句首"}]}],
                    produced_by or "kimi-cli", False)

        monkeypatch.setattr("app.services.subtitle.llm_segment.llm_analyze_provenance", fake_analyze)
        monkeypatch.setattr("app.services.llm.openai_compatible.create_segment_provider", lambda: object())

        called = {}

        async def spy_translate(video_id, task, direction="auto", resume=False):
            called["direction"] = direction

        monkeypatch.setattr("app.services.llm.translate_service.run_translate", spy_translate)

        task = TaskInfo(id="t-rechain", title="对齐")
        asyncio.run(align_service.run_align(v.id, task, sentence_mode="llm",
                                            rechain_translate=rechain))
        return called, task

    def test_rechain_fires(self, align_db, monkeypatch):
        db, tmp_path = align_db
        called, task = self._run(db, tmp_path, monkeypatch, True, True)
        assert called == {"direction": "en2zh"}
        assert any("自动重新翻译" in line for line in task.logs)

    def test_no_translate_track_no_rechain(self, align_db, monkeypatch):
        db, tmp_path = align_db
        called, _ = self._run(db, tmp_path, monkeypatch, True, False)
        assert called == {}

    def test_default_no_rechain(self, align_db, monkeypatch):
        """默认 rechain_translate=False：有翻译轨也不重翻译（防翻译收尾自递归）。"""
        db, tmp_path = align_db
        called, _ = self._run(db, tmp_path, monkeypatch, False, True)
        assert called == {}
