"""字幕解析器单测：SRT / VTT / ASS / B站JSON / json3 小样例字符串。"""

import pytest

from app.services.subtitle.parser import (
    AssParser,
    BilibiliJsonParser,
    Json3Parser,
    SrtParser,
    VttParser,
    parse_subtitle_safe,
)

SRT_SAMPLE = """1
00:00:01,000 --> 00:00:03,500
Hello world

2
00:00:04,000 --> 00:00:06,000
Second line here
"""

VTT_SAMPLE = """WEBVTT

00:01.000 --> 00:03.000 align:start position:0%
Short form cue

00:00:04.000 --> 00:00:05.500
Full form cue
"""

ASS_SAMPLE = """[Script Info]
Title: test

[V4+ Styles]
Format: Name, Fontname, PrimaryColour
Style: Default,Arial,&H00FFFFFF

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,{\\an8}Hello {\\i1}world{\\i0}
Dialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,Second line\\Nwith break
"""

BILI_JSON_SAMPLE = '{"body": [{"from": 1.0, "to": 3.5, "content": "你好，世界"}, {"from": 4.0, "to": 6.0, "content": "第二行字幕"}]}'

JSON3_SAMPLE = '{"events": [{"tStartMs": 1000, "tDurationMs": 2500, "segs": [{"utf8": "Hello "}, {"utf8": "world"}]}, {"tStartMs": 4000, "tDurationMs": 2000, "segs": [{"utf8": "Second cue"}]}]}'


class TestSrtParser:
    def test_parse(self):
        lines = SrtParser().parse(SRT_SAMPLE)
        assert len(lines) == 2
        assert lines[0] == {"start": 1.0, "end": 3.5, "text": "Hello world"}
        assert lines[1]["start"] == 4.0

    def test_sniff(self):
        assert SrtParser().sniff(SRT_SAMPLE)
        assert not SrtParser().sniff('{"body": []}')


class TestVttParser:
    def test_parse_with_position_params(self):
        """VTT 时间行带定位参数、可省略小时位。"""
        lines = VttParser().parse(VTT_SAMPLE)
        assert len(lines) == 2
        assert lines[0]["text"] == "Short form cue"
        assert lines[0]["start"] == 1.0
        assert lines[1]["end"] == 5.5

    def test_sniff(self):
        assert VttParser().sniff(VTT_SAMPLE)
        assert not VttParser().sniff(SRT_SAMPLE)


class TestAssParser:
    def test_parse(self):
        """ASS：剥离覆盖代码、\\N 换行转空格。"""
        lines = AssParser().parse(ASS_SAMPLE)
        assert len(lines) == 2
        assert lines[0]["text"] == "Hello world"
        assert lines[0]["start"] == pytest.approx(1.0)
        assert lines[1]["text"] == "Second line with break"

    def test_sniff(self):
        assert AssParser().sniff(ASS_SAMPLE)
        assert not AssParser().sniff(SRT_SAMPLE)


class TestBilibiliJsonParser:
    def test_parse(self):
        lines = BilibiliJsonParser().parse(BILI_JSON_SAMPLE)
        assert len(lines) == 2
        assert lines[0] == {"start": 1.0, "end": 3.5, "text": "你好，世界"}

    def test_sniff(self):
        assert BilibiliJsonParser().sniff(BILI_JSON_SAMPLE)
        assert not BilibiliJsonParser().sniff(JSON3_SAMPLE)


class TestJson3Parser:
    def test_parse(self):
        """json3：segs 拼接，毫秒转秒。"""
        lines = Json3Parser().parse(JSON3_SAMPLE)
        assert len(lines) == 2
        assert lines[0]["text"] == "Hello world"
        assert lines[0]["end"] == 3.5


class TestAutoDetect:
    """按扩展名 + 内容嗅探自动选择解析器。"""

    @pytest.mark.parametrize(
        "filename,content,expected_first",
        [
            ("a.srt", SRT_SAMPLE, "Hello world"),
            ("a.vtt", VTT_SAMPLE, "Short form cue"),
            ("a.ass", ASS_SAMPLE, "Hello world"),
            ("cc.zh-CN.json", BILI_JSON_SAMPLE, "你好，世界"),
            ("cc.en.json3", JSON3_SAMPLE, "Hello world"),
        ],
    )
    def test_parse_by_file(self, tmp_path, filename, content, expected_first):
        p = tmp_path / filename
        p.write_text(content, encoding="utf-8")
        lines = parse_subtitle_safe(str(p))
        assert lines[0]["text"] == expected_first

    def test_unknown_returns_empty(self, tmp_path):
        p = tmp_path / "a.srt"
        p.write_text("not a subtitle at all", encoding="utf-8")
        assert parse_subtitle_safe(str(p)) == []
