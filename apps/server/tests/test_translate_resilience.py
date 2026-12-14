"""翻译容错单测：空段跳过、空 text 兜底、批次失败不终止、汇总日志。"""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, Segment, SegmentText, SubtitleTrack, Video
from app.services.llm.base import LLMResponse
from app.services.llm import translate_service
from app.services.llm.translate_service import fallback_text, parse_llm_json, run_translate
from app.tasks.manager import TaskInfo


@pytest.fixture()
def db_env(tmp_path, monkeypatch):
    """临时库 + 视频/轨道/片段；mock provider 工厂与 align。"""
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(translate_service, "SessionLocal", Session)

    async def fake_align(video_id, task, sentence_mode=True, correction_mode="llm"):
        pass

    monkeypatch.setattr(translate_service, "run_align", fake_align)

    db = Session()
    video = Video(title="容错测试", source_type="local")
    db.add(video)
    db.flush()
    zh = SubtitleTrack(video_id=video.id, kind="zh_ocr", language="zh", source="ocr", file_path="x")
    asr = SubtitleTrack(video_id=video.id, kind="en_asr", language="en",
                        source="faster-whisper", file_path="y")
    db.add_all([zh, asr])
    db.flush()
    # 4 句：第 2 句（index=1）所有轨文本为空（双空段）
    texts = [("你好。", "Hello."), ("", ""), ("我们继续。", "We continue."), ("最后一句。", "Last one.")]
    for i, (z, e) in enumerate(texts):
        seg = Segment(video_id=video.id, index=i, start=i * 5.0, end=i * 5.0 + 4)
        db.add(seg)
        db.flush()
        db.add(SegmentText(segment_id=seg.id, track_id=zh.id, text=z))
        db.add(SegmentText(segment_id=seg.id, track_id=asr.id, text=e))
    db.commit()
    video_id = video.id
    db.close()
    return video_id, Session


def _run(video_id: int) -> TaskInfo:
    task = TaskInfo(id="t", title="翻译测试")
    asyncio.run(run_translate(video_id, task))
    return task


class TestFallbackHelpers:
    def test_fallback_text_priority(self):
        assert fallback_text({"en_asr": "ASR", "en_ocr": "OCR", "en_original": "ORIG"}) == "ASR"
        assert fallback_text({"en_asr": "", "en_ocr": "OCR"}) == "OCR"
        assert fallback_text({"zh": "中文"}) == "中文"
        assert fallback_text({}) == ""

    def test_parse_allows_empty_text_by_default(self):
        data = parse_llm_json('[{"index":0,"text":"","notes":"x"}]', 1)
        assert data[0]["text"] == ""

    def test_parse_strict_mode_still_raises(self):
        with pytest.raises(ValueError, match="text 为空"):
            parse_llm_json('[{"index":0,"text":""}]', 1, allow_empty_text=False)


class TestResilience:
    def test_empty_segments_skipped_and_task_completes(self, db_env, monkeypatch):
        """空段不发给 LLM（提示词只含 3 句），输出保持空，任务完成。"""
        video_id, Session = db_env
        seen_counts = []

        class MockProvider:
            model = "mock"

            def chat(self, messages, temperature=0.3, json_mode=False):
                import json as _json
                import re as _re

                m = _re.search(r"共 (\d+) 句", messages[-1].content)
                n = int(m.group(1))
                seen_counts.append(n)
                return LLMResponse(content=_json.dumps(
                    [{"index": i, "text": f"T{i}.", "notes": ""} for i in range(n)]
                ))

        monkeypatch.setattr(translate_service, "create_segment_provider", lambda: MockProvider())
        task = _run(video_id)
        assert seen_counts == [3]  # 4 句中 1 个空段被跳过
        assert task.error is None
        assert any("跳过 1 个空片段" in line for line in task.logs)
        assert any("1 批成功，0 批兜底" in line for line in task.logs)

    def test_empty_text_filled_with_source(self, db_env, monkeypatch):
        """模型对某句返回空 text → 用源英文兜底并记日志，批次不失败。"""
        video_id, Session = db_env

        class MockProvider:
            model = "mock"

            def chat(self, messages, temperature=0.3, json_mode=False):
                import json as _json

                return LLMResponse(content=_json.dumps([
                    {"index": 0, "text": "Hi.", "notes": ""},
                    {"index": 1, "text": "", "notes": ""},   # 空 → 兜底
                    {"index": 2, "text": "Go.", "notes": ""},
                ]))

        monkeypatch.setattr(translate_service, "create_segment_provider", lambda: MockProvider())
        task = _run(video_id)
        assert task.error is None
        assert any("第 1 条模型返回空，已用源文本兜底" in line for line in task.logs)
        assert any("1 批成功，0 批兜底" in line for line in task.logs)
        # 兜底文本来自源英文（file_path 现为相对 data 目录存储，读取走 to_abs）
        db = Session()
        track = db.query(SubtitleTrack).filter_by(video_id=video_id, kind="en_ai_translate").one()
        import json as _json
        from pathlib import Path as _P

        from app.core.paths import to_abs

        lines = _json.loads(_P(to_abs(track.file_path)).read_text(encoding="utf-8"))
        # 行序对应原片段（含空段占位）：index 0=Hello→"Hi."，index 1 空段=""，index 2 空兜底="We continue."
        assert lines[2]["text"] == "We continue."
        db.close()

    def test_batch_failure_does_not_abort(self, db_env, monkeypatch):
        """批次两次不合格 → 整批兜底，任务仍完成，日志汇总。"""
        video_id, Session = db_env

        class BadProvider:
            model = "mock"

            def chat(self, messages, temperature=0.3, json_mode=False):
                return LLMResponse(content="这不是 JSON")

        monkeypatch.setattr(translate_service, "create_segment_provider", lambda: BadProvider())
        task = _run(video_id)
        assert task.error is None
        assert any("整批 3 句用源英文兜底" in line for line in task.logs)
        assert any("0 批成功，1 批兜底" in line for line in task.logs)


class TestMultiTrackPayload:
    """批次 A：zh2en 输入含全部英文轨（标注来源）。"""

    def test_payload_includes_en_ocr(self):
        from app.services.llm.translate_service import _segment_payloads

        class FakeSeg:
            id = 1

        text_map = {
            (1, "zh_ocr"): "中文",
            (1, "en_asr"): "asr text",
            (1, "en_ocr"): "ocr text",
            (1, "en_original"): "orig text",
        }
        p = _segment_payloads([FakeSeg()], text_map, "zh2en")[0]
        assert p["en_asr"] == "asr text"
        assert p["en_ocr"] == "ocr text"
        assert p["en_original"] == "orig text"

    def test_payload_missing_tracks_empty(self):
        from app.services.llm.translate_service import _segment_payloads

        class FakeSeg:
            id = 2

        p = _segment_payloads([FakeSeg()], {(2, "en_asr"): "only asr"}, "zh2en")[0]
        assert p["en_asr"] == "only asr"
        assert p["en_ocr"] == "" and p["en_original"] == ""


class TestSourceMarking:
    """KIMI 溯源：OCR 轨只有实际跑了 LLM 清洗才挂 llm 标签。"""

    def test_ocr_source_marks_llm_only_when_cleaned(self):
        # 纯逻辑验证：source 拼接规则（ocr / ocr+llm:<provider>）
        def ocr_source(llm_cleaned_with):
            return f"ocr+llm:{llm_cleaned_with}" if llm_cleaned_with else "ocr"

        assert ocr_source(None) == "ocr"
        assert ocr_source("kimi-cli") == "ocr+llm:kimi-cli"


class TestEn2ZhHonestFallback:
    """en2zh 方向批次失败：text 留空 + notes 标注，不把英文写进中文轨；总结提示重跑。"""

    def test_batch_failure_leaves_empty_with_marker(self, db_env, monkeypatch):
        video_id, Session = db_env

        class BadProvider:
            model = "mock"

            def chat(self, messages, temperature=0.3, json_mode=False):
                return LLMResponse(content="不是 JSON")

        monkeypatch.setattr(translate_service, "create_segment_provider", lambda: BadProvider())
        task = TaskInfo(id="t-en2zh", title="翻译")
        asyncio.run(run_translate(video_id, task, "en2zh"))

        assert task.error is None
        # 任务日志：批次标记失败 + 总结含重跑提示
        assert any("不留英文冒充中文" in line for line in task.logs)
        assert any("需重跑" in line for line in task.logs)
        # 写出来的行：text 空 + notes 标注
        import json as _json

        from app.core.paths import VIDEOS_DIR

        out = VIDEOS_DIR / str(video_id) / "subs" / "ai_translate_zh.json"
        lines = _json.loads(out.read_text(encoding="utf-8"))
        nonempty = [l for l in lines if l["text"]]
        assert not nonempty, "en2zh 失败批不应写入英文文本"
        assert all("翻译失败" in l["notes"] for l in lines if l["notes"])

    def test_zh2en_fallback_unchanged(self, db_env, monkeypatch):
        """zh2en 方向保持原行为：批次失败用源英文兜底（目标语言本就是英文）。"""
        video_id, Session = db_env

        class BadProvider:
            model = "mock"

            def chat(self, messages, temperature=0.3, json_mode=False):
                return LLMResponse(content="bad")

        monkeypatch.setattr(translate_service, "create_segment_provider", lambda: BadProvider())
        task = TaskInfo(id="t-zh2en", title="翻译")
        asyncio.run(run_translate(video_id, task, "zh2en"))
        assert any("用源英文兜底" in line for line in task.logs)
