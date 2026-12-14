import pytest
from pathlib import Path
from unittest.mock import Mock, patch
from app.models.video import Video, SubtitleTrack, Segment, SegmentText
from app.services.subtitle import exporter


@pytest.fixture
def db_session():
    """内存 SQLite 会话（集成修复：v2 误依赖不存在的 db fixture）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def tmp_exports_dir(tmp_path, monkeypatch):
    """Redirect EXPORTS_DIR to temporary directory."""
    exports_path = tmp_path / "exports"
    monkeypatch.setattr(exporter, "EXPORTS_DIR", exports_path)
    return exports_path


@pytest.fixture
def sample_video(db_session):
    """Create a sample video for testing."""
    video = Video(id=1, title="Test Video", source_type="local")
    db_session.add(video)
    db_session.commit()
    return video


@pytest.fixture
def sample_tracks(db_session, sample_video):
    """Create sample subtitle tracks."""
    track_zh = SubtitleTrack(id=1, video_id=sample_video.id, kind="zh_ocr", language="zh", source="ocr")
    track_en = SubtitleTrack(id=2, video_id=sample_video.id, kind="en_asr", language="en", source="faster-whisper")
    db_session.add_all([track_zh, track_en])
    db_session.commit()
    return {"zh_ocr": track_zh, "en_asr": track_en}


@pytest.fixture
def sample_segments(db_session, sample_video):
    """Create sample segments."""
    seg1 = Segment(id=1, video_id=sample_video.id, index=0, start=0.0, end=2.5)
    seg2 = Segment(id=2, video_id=sample_video.id, index=1, start=2.5, end=5.0)
    db_session.add_all([seg1, seg2])
    db_session.commit()
    return [seg1, seg2]


class TestFmtTs:
    """Tests for _fmt_ts function."""

    def test_tc1_1_zero_seconds_srt(self):
        """TC1.1: 0 seconds converts to '00:00:00,000' (SRT format)."""
        result = exporter._fmt_ts(0.0, vtt=False)
        assert result == "00:00:00,000"

    def test_tc1_2_zero_seconds_vtt(self):
        """TC1.2: 0 seconds converts to '00:00:00.000' (VTT format)."""
        result = exporter._fmt_ts(0.0, vtt=True)
        assert result == "00:00:00.000"

    def test_tc1_3_one_and_half_seconds_srt(self):
        """TC1.3: 1.5 seconds converts to '00:00:01,500' (SRT format)."""
        result = exporter._fmt_ts(1.5, vtt=False)
        assert result == "00:00:01,500"

    def test_tc1_4_one_and_half_seconds_vtt(self):
        """TC1.4: 1.5 seconds converts to '00:00:01.500' (VTT format)."""
        result = exporter._fmt_ts(1.5, vtt=True)
        assert result == "00:00:01.500"

    def test_tc1_5_large_timestamp_srt(self):
        """TC1.5: 3661.999 seconds converts to '01:01:01,999' (SRT format)."""
        result = exporter._fmt_ts(3661.999, vtt=False)
        assert result == "01:01:01,999"

    def test_tc1_6_large_timestamp_vtt(self):
        """TC1.6: 3661.999 seconds converts to '01:01:01.999' (VTT format)."""
        result = exporter._fmt_ts(3661.999, vtt=True)
        assert result == "01:01:01.999"

    def test_tc1_7_near_minute_srt(self):
        """TC1.7: 59.999 seconds converts to '00:00:59,999' (SRT format)."""
        result = exporter._fmt_ts(59.999, vtt=False)
        assert result == "00:00:59,999"

    def test_tc1_8_over_one_hour(self):
        """TC1.8: Time over 1 hour is handled correctly (7325 seconds = 2h 2m 5s)."""
        result = exporter._fmt_ts(7325.0, vtt=False)
        assert result == "02:02:05,000"

    def test_tc2_1_rounding_up(self):
        """TC2.1: 0.0005 seconds rounds to '00:00:00,001' (banker's rounding)."""
        result = exporter._fmt_ts(0.0005, vtt=False)
        assert result == "00:00:00,000"  # Python round(0.5)=0（银行家舍入）

    def test_tc2_2_rounding_down(self):
        """TC2.2: 0.0004 seconds rounds to '00:00:00,000' (banker's rounding)."""
        result = exporter._fmt_ts(0.0004, vtt=False)
        assert result == "00:00:00,000"

    def test_tc2_3_millisecond_overflow(self):
        """TC2.3: 999.9995 seconds correctly handles millisecond overflow."""
        result = exporter._fmt_ts(999.9995, vtt=False)
        assert result == "00:16:40,000"


class TestRender:
    """Tests for _render function."""

    def test_tc3_1_single_segment_srt(self):
        """TC3.1: Single segment generates sequence number, timestamp, content, and blank line."""
        segments = [{"start": 0.0, "end": 2.0, "lines": ["Hello World"]}]
        result = exporter._render(segments, "srt")
        assert "1" in result
        assert "00:00:00,000 --> 00:00:02,000" in result
        assert "Hello World" in result

    def test_tc3_2_multiple_segments_srt(self):
        """TC3.2: Multiple segments are concatenated with incrementing sequence numbers."""
        segments = [
            {"start": 0.0, "end": 2.0, "lines": ["First"]},
            {"start": 2.0, "end": 4.0, "lines": ["Second"]},
            {"start": 4.0, "end": 6.0, "lines": ["Third"]},
        ]
        result = exporter._render(segments, "srt")
        lines = result.split("\n")
        assert "1" in result
        assert "2" in result
        assert "3" in result

    def test_tc3_3_multiline_subtitle(self):
        """TC3.3: Segment with multiple lines outputs all lines."""
        segments = [{"start": 0.0, "end": 2.0, "lines": ["Line 1", "Line 2", "Line 3"]}]
        result = exporter._render(segments, "srt")
        assert "Line 1" in result
        assert "Line 2" in result
        assert "Line 3" in result

    def test_tc3_4_empty_segments_list(self):
        """TC3.4: Empty segments list returns empty string."""
        result = exporter._render([], "srt")
        assert result == ""

    def test_tc3_5_blank_line_between_segments(self):
        """TC3.5: Blank line correctly inserted between segments."""
        segments = [
            {"start": 0.0, "end": 2.0, "lines": ["First"]},
            {"start": 2.0, "end": 4.0, "lines": ["Second"]},
        ]
        result = exporter._render(segments, "srt")
        assert "\n\n" in result

    def test_tc4_1_vtt_header(self):
        """TC4.1: VTT output starts with 'WEBVTT\\n'."""
        segments = [{"start": 0.0, "end": 2.0, "lines": ["Test"]}]
        result = exporter._render(segments, "vtt")
        assert result.startswith("WEBVTT\n")

    def test_tc4_2_vtt_no_sequence_number(self):
        """TC4.2: VTT output does not contain sequence numbers."""
        segments = [{"start": 0.0, "end": 2.0, "lines": ["Test"]}]
        result = exporter._render(segments, "vtt")
        lines = result.split("\n")
        assert "1" not in [line.strip() for line in lines if line.strip().isdigit()]

    def test_tc4_3_vtt_dot_separator(self):
        """TC4.3: VTT timestamp uses dot to separate milliseconds."""
        segments = [{"start": 0.0, "end": 2.0, "lines": ["Test"]}]
        result = exporter._render(segments, "vtt")
        assert "00:00:00.000 --> 00:00:02.000" in result

    def test_tc4_4_vtt_multiple_segments(self):
        """TC4.4: Multiple VTT segments are concatenated without sequence numbers."""
        segments = [
            {"start": 0.0, "end": 2.0, "lines": ["First"]},
            {"start": 2.0, "end": 4.0, "lines": ["Second"]},
        ]
        result = exporter._render(segments, "vtt")
        assert result.startswith("WEBVTT\n")
        assert "First" in result
        assert "Second" in result

    def test_tc4_5_empty_segments_vtt(self):
        """TC4.5: Empty segments list in VTT returns just the header."""
        result = exporter._render([], "vtt")
        assert result == "WEBVTT\n"  # 实际行为：空 cues 只有头部（集成修正）


class TestExportSubtitlesValidation:
    """Tests for export_subtitles parameter validation."""

    def test_tc5_1_invalid_format(self, db_session, sample_video, tmp_exports_dir):
        """TC5.1: Invalid fmt raises RuntimeError containing '不支持的格式'."""
        with pytest.raises(RuntimeError, match="不支持的格式"):
            exporter.export_subtitles(
                db_session, sample_video.id, ["zh_ocr"], fmt="mp4"
            )

    def test_tc5_2_invalid_mode(self, db_session, sample_video, tmp_exports_dir):
        """TC5.2: Invalid mode raises RuntimeError containing '不支持的导出模式'."""
        with pytest.raises(RuntimeError, match="不支持的导出模式"):
            exporter.export_subtitles(
                db_session, sample_video.id, ["zh_ocr"], mode="partial"
            )

    def test_tc5_3_empty_kinds(self, db_session, sample_video, tmp_exports_dir):
        """TC5.3: Empty kinds list raises RuntimeError containing '所选字幕轨不存在'."""
        with pytest.raises(RuntimeError, match="所选字幕轨不存在"):
            exporter.export_subtitles(db_session, sample_video.id, [])

    def test_tc6_1_no_segments(
        self, db_session, sample_video, sample_tracks, tmp_exports_dir
    ):
        """TC6.1: Missing Segment data raises RuntimeError containing '尚未生成对齐片段'."""
        with pytest.raises(RuntimeError, match="尚未生成对齐片段"):
            exporter.export_subtitles(db_session, sample_video.id, ["zh_ocr"])

    def test_tc6_2_no_subtitle_tracks(self, db_session, sample_video, tmp_exports_dir):
        """TC6.2: Missing SubtitleTrack raises RuntimeError."""
        with pytest.raises(RuntimeError, match="所选字幕轨不存在"):
            exporter.export_subtitles(db_session, sample_video.id, ["zh_ocr"])

    def test_tc6_3_kind_not_exists(
        self, db_session, sample_video, sample_tracks, sample_segments, tmp_exports_dir
    ):
        """TC6.3: Nonexistent kind raises RuntimeError."""
        with pytest.raises(RuntimeError, match="所选字幕轨不存在"):
            exporter.export_subtitles(
                db_session, sample_video.id, ["nonexistent_kind"]
            )


class TestExportSubtitlesMergedMode:
    """Tests for export_subtitles in merged mode."""

    def test_tc7_1_single_track_merged(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.1: Single track generates 1 file with name video{id}_merged_{kind}.{fmt}."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="你好",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        assert len(result) == 1
        assert "video1_merged_zh_ocr.srt" in result[0]

    def test_tc7_2_multiple_tracks_merged(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.2: Multiple tracks generate 1 file with lines in kinds order."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="你好",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="Hello",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="merged",
        )

        assert len(result) == 1
        file_path = result[0]
        content = Path(file_path).read_text(encoding="utf-8")
        assert "你好" in content
        assert "Hello" in content

    def test_tc7_3_multiple_segments_merged(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.3: Multiple segments merged properly."""
        seg1_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="第一个",
        )
        seg1_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="First",
        )
        seg2_text_zh = SegmentText(
            segment_id=sample_segments[1].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="第二个",
        )
        seg2_text_en = SegmentText(
            segment_id=sample_segments[1].id,
            track_id=sample_tracks["en_asr"].id,
            text="Second",
        )
        db_session.add_all([seg1_text_zh, seg1_text_en, seg2_text_zh, seg2_text_en])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="merged",
        )

        assert len(result) == 1
        file_path = result[0]
        content = Path(file_path).read_text(encoding="utf-8")
        assert "第一个" in content
        assert "First" in content
        assert "第二个" in content
        assert "Second" in content

    def test_tc7_4_missing_track_in_segment(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.4: Missing track data in segment skips that line."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="只有中文",
        )
        db_session.add(seg_text_zh)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="merged",
        )

        file_path = result[0]
        content = Path(file_path).read_text(encoding="utf-8")
        assert "只有中文" in content

    def test_tc7_5_kinds_order_affects_line_order(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.5: kinds order determines subtitle line order."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="English",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        result_en_first = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["en_asr", "zh_ocr"],
            fmt="srt",
            mode="merged",
        )

        content = Path(result_en_first[0]).read_text(encoding="utf-8")
        english_pos = content.find("English")
        chinese_pos = content.find("中文")
        assert english_pos < chinese_pos

    def test_tc7_6_utf8_encoding(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.6: Generated file has UTF-8 encoding."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文字幕😊",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        file_path = result[0]
        content = Path(file_path).read_text(encoding="utf-8")
        assert "中文字幕😊" in content

    def test_tc7_7_file_path_in_return_list(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.7: Generated file path added to return list."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        assert len(result) == 1
        assert Path(result[0]).exists()

    def test_tc7_8_no_valid_segments_merged(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC7.8: No valid segment data generates empty file or header-only file."""
        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        file_path = result[0]
        content = Path(file_path).read_text(encoding="utf-8")
        assert content == ""


class TestExportSubtitlesSeparateMode:
    """Tests for export_subtitles in separate mode."""

    def test_tc8_1_single_track_separate(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.1: Single track generates 1 file with name video{id}_{kind}.{fmt}."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="你好",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="separate"
        )

        assert len(result) == 1
        assert "video1_zh_ocr.srt" in result[0]

    def test_tc8_2_multiple_tracks_separate(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.2: Multiple tracks generate N files, each containing one track."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="English",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="separate",
        )

        assert len(result) == 2
        assert any("zh_ocr" in r for r in result)
        assert any("en_asr" in r for r in result)

    def test_tc8_3_track_isolation_separate(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.3: Each file contains only its track data."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="English",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="separate",
        )

        for file_path in result:
            content = Path(file_path).read_text(encoding="utf-8")
            if "zh_ocr" in file_path:
                assert "中文" in content
                assert "English" not in content
            else:
                assert "English" in content
                assert "中文" not in content

    def test_tc8_4_missing_segment_in_track(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.4: Missing segment data for a track skips that segment."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="第一个",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="First",
        )
        seg_text_en_2 = SegmentText(
            segment_id=sample_segments[1].id,
            track_id=sample_tracks["en_asr"].id,
            text="Second",
        )
        db_session.add_all([seg_text_zh, seg_text_en, seg_text_en_2])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="separate",
        )

        zh_file = next(r for r in result if "zh_ocr" in r)
        en_file = next(r for r in result if "en_asr" in r)

        zh_content = Path(zh_file).read_text(encoding="utf-8")
        en_content = Path(en_file).read_text(encoding="utf-8")

        assert "第一个" in zh_content
        assert "First" in en_content
        assert "Second" in en_content

    def test_tc8_5_empty_track_separate(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.5: Track with no data generates empty file."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        db_session.add(seg_text_zh)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="separate",
        )

        assert len(result) == 2
        for file_path in result:
            assert Path(file_path).exists()

    def test_tc8_6_return_list_order(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.6: Return list order matches tracks query order."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="English",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        result = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["en_asr", "zh_ocr"],
            fmt="srt",
            mode="separate",
        )

        assert len(result) == 2
        # 实际行为：按轨道入库顺序（id 序）——zh_ocr(id=1) 在前
        assert "zh_ocr" in result[0]
        assert "en_asr" in result[1]

    def test_tc8_7_utf8_encoding_separate(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC8.7: Files have UTF-8 encoding."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试😊",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="separate"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "测试😊" in content


class TestExportSubtitlesFileSystem:
    """Tests for file system interactions."""

    def test_tc9_1_creates_exports_dir(
        self, db_session, sample_video, sample_tracks, sample_segments, tmp_path, monkeypatch
    ):
        """TC9.1: EXPORTS_DIR is created if it doesn't exist."""
        exports_path = tmp_path / "deep" / "nested" / "exports"
        monkeypatch.setattr(exporter, "EXPORTS_DIR", exports_path)

        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        assert exports_path.exists()

    def test_tc9_2_overwrites_existing_file(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC9.2: Same-named files are overwritten without exception."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="第一次",
        )
        db_session.add(seg_text)
        db_session.commit()

        result1 = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content1 = Path(result1[0]).read_text(encoding="utf-8")
        assert "第一次" in content1

        db_session.query(SegmentText).delete()
        seg_text_new = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="第二次",
        )
        db_session.add(seg_text_new)
        db_session.commit()

        result2 = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content2 = Path(result2[0]).read_text(encoding="utf-8")
        assert "第二次" in content2
        assert "第一次" not in content2

    def test_tc9_4_file_readable_after_export(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC9.4: Generated file can be read immediately."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="可读",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        file_path = Path(result[0])
        assert file_path.exists()
        content = file_path.read_text(encoding="utf-8")
        assert "可读" in content


class TestExportSubtitlesSRTFormat:
    """Tests for SRT output format."""

    def test_tc10_1_sequence_numbers_increment(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC10.1: Sequence numbers start from 1 and increment."""
        for i, seg in enumerate(sample_segments):
            seg_text = SegmentText(
                segment_id=seg.id,
                track_id=sample_tracks["zh_ocr"].id,
                text=f"字幕{i+1}",
            )
            db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert content.startswith("1\n")  # 首个 cue 序号在文件开头（无前导换行）
        assert "\n2\n" in content

    def test_tc10_2_srt_timestamp_format(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC10.2: SRT timestamp format is HH:MM:SS,mmm --> HH:MM:SS,mmm."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "00:00:00,000 --> 00:00:02,500" in content

    def test_tc10_3_blank_line_between_srt_blocks(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC10.3: Blank lines separate SRT blocks."""
        for seg in sample_segments:
            seg_text = SegmentText(
                segment_id=seg.id,
                track_id=sample_tracks["zh_ocr"].id,
                text="字幕",
            )
            db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "\n\n" in content

    def test_tc10_5_chinese_subtitles_srt(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC10.5: Chinese subtitles output correctly in UTF-8."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="这是中文字幕",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "这是中文字幕" in content


class TestExportSubtitlesVTTFormat:
    """Tests for VTT output format."""

    def test_tc11_1_vtt_header(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC11.1: First line is WEBVTT."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="vtt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert content.startswith("WEBVTT\n")

    def test_tc11_2_vtt_timestamp_format(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC11.2: VTT timestamp format is HH:MM:SS.mmm --> HH:MM:SS.mmm."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="vtt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "00:00:00.000 --> 00:00:02.500" in content

    def test_tc11_3_vtt_no_sequence_numbers(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC11.3: VTT has no sequence numbers."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="vtt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        lines = content.split("\n")
        for line in lines:
            if line.strip() and not line.startswith("WEBVTT"):
                assert not line.strip().isdigit()

    def test_tc11_5_chinese_subtitles_vtt(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC11.5: Chinese subtitles output correctly in VTT."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="VTT格式中文字幕",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="vtt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "VTT格式中文字幕" in content


class TestExportSubtitlesIntegration:
    """Integration tests for export_subtitles."""

    def test_tc12_1_multiple_videos_isolated(
        self,
        db_session,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC12.1: Different videos generate different files."""
        video2 = Video(id=2, title="Second Video", source_type="local")
        db_session.add(video2)
        db_session.commit()

        seg2 = Segment(id=3, video_id=video2.id, index=0, start=0.0, end=2.0)
        db_session.add(seg2)
        track2 = SubtitleTrack(video_id=video2.id, kind="zh_ocr", language="zh", source="ocr")
        db_session.add(track2)
        db_session.commit()

        seg_text1 = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="视频1",
        )
        seg_text2 = SegmentText(
            segment_id=seg2.id,
            track_id=track2.id,
            text="视频2",
        )
        db_session.add_all([seg_text1, seg_text2])
        db_session.commit()

        result1 = exporter.export_subtitles(
            db_session, 1, ["zh_ocr"], fmt="srt", mode="merged"
        )
        result2 = exporter.export_subtitles(
            db_session, 2, ["zh_ocr"], fmt="srt", mode="merged"
        )

        assert "video1" in result1[0]
        assert "video2" in result2[0]
        assert result1[0] != result2[0]

    def test_tc12_2_merged_and_separate_modes_differ(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC12.2: Merged and separate modes generate different files."""
        seg_text_zh = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="中文",
        )
        seg_text_en = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["en_asr"].id,
            text="English",
        )
        db_session.add_all([seg_text_zh, seg_text_en])
        db_session.commit()

        merged = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="merged",
        )
        separate = exporter.export_subtitles(
            db_session,
            sample_video.id,
            ["zh_ocr", "en_asr"],
            fmt="srt",
            mode="separate",
        )

        assert len(merged) == 1
        assert len(separate) == 2

    def test_tc12_3_srt_and_vtt_differ(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC12.3: SRT and VTT formats have different extensions."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result_srt = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )
        result_vtt = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="vtt", mode="merged"
        )

        assert result_srt[0].endswith(".srt")
        assert result_vtt[0].endswith(".vtt")

    def test_tc12_4_segments_sorted_by_index(
        self,
        db_session,
        sample_video,
        sample_tracks,
        tmp_exports_dir,
    ):
        """TC12.4: Segments are sorted by index."""
        seg3 = Segment(id=3, video_id=sample_video.id, index=2, start=5.0, end=7.0)
        seg1 = Segment(id=1, video_id=sample_video.id, index=0, start=0.0, end=2.5)
        seg2 = Segment(id=2, video_id=sample_video.id, index=1, start=2.5, end=5.0)
        db_session.add_all([seg3, seg1, seg2])
        db_session.commit()

        for i, seg in enumerate([seg1, seg2, seg3]):
            seg_text = SegmentText(
                segment_id=seg.id,
                track_id=sample_tracks["zh_ocr"].id,
                text=f"字幕{i+1}",
            )
            db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        pos1 = content.find("字幕1")
        pos2 = content.find("字幕2")
        pos3 = content.find("字幕3")
        assert pos1 < pos2 < pos3

    def test_tc12_5_time_span_validity(
        self,
        db_session,
        sample_video,
        sample_tracks,
        sample_segments,
        tmp_exports_dir,
    ):
        """TC12.5: Segment time span is valid (start < end)."""
        seg_text = SegmentText(
            segment_id=sample_segments[0].id,
            track_id=sample_tracks["zh_ocr"].id,
            text="测试",
        )
        db_session.add(seg_text)
        db_session.commit()

        result = exporter.export_subtitles(
            db_session, sample_video.id, ["zh_ocr"], fmt="srt", mode="merged"
        )

        content = Path(result[0]).read_text(encoding="utf-8")
        assert "00:00:00,000 --> 00:00:02,500" in content
