"""ASR 相关单测：结果转换、词级时间戳聚合、云端请求构造（mock，不下载模型不联网）。"""

import json

from app.services.asr.base import ASRSegment, ASRWord
from app.services.asr.openai_whisper import OpenAIWhisperProvider
from app.services.asr.transcribe_service import segments_to_lines
from app.services.subtitle.align import align_track_with_words


def _seg(start: float, end: float, text: str, words: list[tuple[str, float, float]] | None = None):
    return ASRSegment(
        start=start,
        end=end,
        text=text,
        words=[ASRWord(word=w, start=s, end=e, probability=0.9) for w, s, e in (words or [])],
    )


class TestSegmentsToLines:
    """模拟 faster-whisper 输出对象 → 字幕行（含词级时间戳）。"""

    def test_conversion_with_words(self):
        segments = [
            _seg(0.0, 1.5, " Hello world ", [("Hello", 0.0, 0.5), ("world", 0.6, 1.4)]),
            _seg(2.0, 3.0, "Second sentence."),
            _seg(4.0, 4.5, "   "),  # 空文本应被过滤
        ]
        lines = segments_to_lines(segments)
        assert len(lines) == 2
        assert lines[0]["text"] == "Hello world"
        assert len(lines[0]["words"]) == 2
        assert lines[0]["words"][0]["word"] == "Hello"
        assert lines[1]["words"] == []

    def test_lines_json_roundtrip(self, tmp_path):
        """行 JSON 保存后可被 LinesJsonParser 解析且保留 words。"""
        from app.services.subtitle.parser import parse_subtitle

        lines = segments_to_lines([_seg(0.0, 1.0, "Hi there", [("Hi", 0.0, 0.3)])])
        p = tmp_path / "asr_en.json"
        p.write_text(json.dumps(lines, ensure_ascii=False), encoding="utf-8")
        parsed = parse_subtitle(str(p))
        assert parsed[0]["text"] == "Hi there"
        assert parsed[0]["words"][0]["word"] == "Hi"


class TestAlignWithWords:
    """对齐时词级时间戳聚合到 SegmentText.words_json。"""

    def test_words_aggregated_per_segment(self):
        segments = [{"start": 0.0, "end": 3.0, "text": "base"}]
        lines = [
            {
                "start": 0.0, "end": 1.5, "text": "Hello world",
                "words": [{"word": "Hello", "start": 0.0, "end": 0.5},
                          {"word": "world", "start": 0.6, "end": 1.4}],
            },
            {
                "start": 1.6, "end": 2.8, "text": "again",
                "words": [{"word": "again", "start": 1.6, "end": 2.0}],
            },
        ]
        aligned = align_track_with_words(lines, segments)
        assert aligned[0]["text"] == "Hello world again"
        assert [w["word"] for w in aligned[0]["words"]] == ["Hello", "world", "again"]

    def test_no_words_gives_empty_list(self):
        segments = [{"start": 0.0, "end": 3.0, "text": "base"}]
        aligned = align_track_with_words([{"start": 0.0, "end": 1.0, "text": "plain"}], segments)
        assert aligned[0] == {"text": "plain", "words": [], "notes": ""}


class TestOpenAIWhisperProvider:
    """云端 provider：解析 verbose_json + 请求构造（mock httpx）。"""

    def test_parse_verbose_json(self):
        data = {
            "text": "Hello world",
            "segments": [{"start": 0.0, "end": 1.5, "text": "Hello world"}],
            "words": [
                {"word": "Hello", "start": 0.0, "end": 0.5, "confidence": 0.9},
                {"word": "world", "start": 0.6, "end": 1.4, "confidence": 0.95},
                {"word": "outside", "start": 9.0, "end": 9.5},  # 不在该句时间范围内
            ],
        }
        segments = OpenAIWhisperProvider._parse_verbose_json(data)
        assert len(segments) == 1
        assert segments[0].text == "Hello world"
        assert [w.word for w in segments[0].words] == ["Hello", "world"]

    def test_missing_config_raises(self, tmp_path):
        provider = OpenAIWhisperProvider(base_url="", api_key="")
        audio = tmp_path / "a.wav"
        audio.write_bytes(b"RIFF")
        try:
            provider.transcribe(str(audio))
            raise AssertionError("应抛出未配置错误")
        except RuntimeError as exc:
            assert "未配置" in str(exc)

    def test_request_construction(self, tmp_path, monkeypatch):
        """mock httpx.post 验证请求 URL/头/字段构造正确。"""
        captured = {}

        class FakeResp:
            status_code = 200

            def json(self):
                return {"segments": [], "words": []}

        def fake_post(url, files=None, data=None, headers=None, timeout=None):
            captured.update({"url": url, "data": data, "headers": headers})
            return FakeResp()

        monkeypatch.setattr("httpx.post", fake_post)
        audio = tmp_path / "a.wav"
        audio.write_bytes(b"RIFF" + b"\x00" * 100)

        provider = OpenAIWhisperProvider(
            base_url="https://api.example.com/v1/", api_key="sk-test", model="whisper-1"
        )
        provider.transcribe(str(audio), language="en")

        assert captured["url"] == "https://api.example.com/v1/audio/transcriptions"
        assert captured["headers"]["Authorization"] == "Bearer sk-test"
        assert captured["data"]["model"] == "whisper-1"
        assert captured["data"]["response_format"] == "verbose_json"
        assert captured["data"]["language"] == "en"


class TestSettingsService:
    """设置读写：DB 覆盖默认值。"""

    def test_defaults_and_override(self, tmp_path):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from app.models import Base
        from app.services.settings_service import get_all_settings, update_settings

        engine = create_engine(f"sqlite:///{tmp_path}/t.db")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        try:
            values = get_all_settings(db)
            assert values["asr.provider"] == "faster-whisper"
            assert values["asr.hf_endpoint"] == "https://hf-mirror.com"
            # 更新后覆盖
            update_settings(db, {"asr.provider": "openai-whisper", "asr.model": "tiny"})
            values = get_all_settings(db)
            assert values["asr.provider"] == "openai-whisper"
            assert values["asr.model"] == "tiny"
            # 未知 key 拒绝
            try:
                update_settings(db, {"hack.key": "x"})
                raise AssertionError("应拒绝未知设置项")
            except RuntimeError:
                pass
        finally:
            db.close()
