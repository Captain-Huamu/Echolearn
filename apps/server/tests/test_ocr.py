"""OCR 启发式过滤与行合并逻辑的单测（合成数据，不依赖真实视频与 OCR 引擎）。"""

from app.services.subtitle.ocr import (
    BOTTOM_REGION_RATIO,
    Detection,
    SubtitleOCRExtractor,
    detect_language,
    filter_detections,
    merge_lines,
)


def _det(text: str, conf: float = 0.9, y: float = 0.9, ts: float = 0.0, x: float = 0.5) -> Detection:
    return Detection(text=text, confidence=conf, x_center=x, y_center=y, timestamp=ts)


class TestFilterDetections:
    def test_keeps_bottom_high_conf_long_text(self):
        dets = [_det("Hello world", conf=0.9, y=0.9)]
        assert len(filter_detections(dets)) == 1

    def test_drops_top_region(self):
        """画面上部 80% 的文字（标题、弹幕等）应被过滤。"""
        dets = [_det("Top title text", conf=0.95, y=BOTTOM_REGION_RATIO - 0.01)]
        assert filter_detections(dets) == []

    def test_drops_low_confidence(self):
        dets = [_det("blurry words", conf=0.69, y=0.9)]
        assert filter_detections(dets) == []

    def test_drops_short_text(self):
        """字符数 < 3（去空白）应被过滤。"""
        assert filter_detections([_det("ab", y=0.9)]) == []
        assert filter_detections([_det(" a b ", y=0.9)]) == []  # 空白不计入字符数

    def test_boundary_values(self):
        """边界值：置信度恰好 0.7、y 恰好 0.8、恰好 3 字符 → 保留。"""
        assert len(filter_detections([_det("abc", conf=0.7, y=BOTTOM_REGION_RATIO)])) == 1


class TestMergeLines:
    def test_same_text_across_frames_merges(self):
        """同一文本在连续 3 帧出现 → 合并为一行，start/end 覆盖首末帧。"""
        dets = [_det("Same sentence here", ts=t) for t in (1.0, 2.0, 3.0)]
        lines = merge_lines(dets)
        assert len(lines) == 1
        assert lines[0].text == "Same sentence here"
        assert lines[0].start == 1.0
        assert lines[0].end == 3.0

    def test_single_frame_occurrence_dropped(self):
        """只出现 1 帧的文本（噪点）应被丢弃。"""
        dets = [_det("noise text", ts=1.0)] + [_det("real subtitle", ts=t) for t in (2.0, 3.0)]
        lines = merge_lines(dets)
        assert len(lines) == 1
        assert lines[0].text == "real subtitle"

    def test_different_texts_separate_lines(self):
        dets = [_det("First line", ts=t) for t in (1.0, 2.0)] + [
            _det("Second line", ts=t) for t in (3.0, 4.0)
        ]
        lines = merge_lines(dets)
        assert len(lines) == 2
        assert [line.text for line in lines] == ["First line", "Second line"]

    def test_similar_text_merges(self):
        """相似度 >= 0.85 的文本（OCR 轻微抖动）应归为一行。"""
        dets = [_det("Hello worId", ts=1.0), _det("Hello world", ts=2.0)]
        lines = merge_lines(dets)
        assert len(lines) == 1

    def test_different_y_positions_separate(self):
        """垂直位置不同（如中英双行字幕）即使文本相似也应分行。"""
        dets = [_det("你好世界", y=0.85, ts=t) for t in (1.0, 2.0)] + [
            _det("你好世界", y=0.97, ts=t) for t in (1.0, 2.0)
        ]
        lines = merge_lines(dets)
        assert len(lines) == 2

    def test_output_sorted_by_start(self):
        dets = [_det("Later line", ts=t) for t in (5.0, 6.0)] + [
            _det("Earlier line", ts=t) for t in (1.0, 2.0)
        ]
        lines = merge_lines(dets)
        assert lines[0].start < lines[1].start

    def test_adjacent_same_text_merged(self):
        """同一文本在相邻采样点被分成两簇（y 轻微漂移）时，输出合并为一行。"""
        # y 差 0.08：超过聚类容差 0.05（两簇），但在相邻合并容差 0.1 内
        dets = [_det("同一句话", y=0.85, ts=t) for t in (1.0, 2.0)] + [
            _det("同一句话", y=0.93, ts=t) for t in (3.0, 4.0)
        ]
        lines = merge_lines(dets)
        assert len(lines) == 1
        assert lines[0].start == 1.0 and lines[0].end == 4.0

    def test_adjacent_different_text_kept(self):
        """相邻但文本不同的行不合并。"""
        dets = [_det("第一句", ts=t) for t in (1.0, 2.0)] + [
            _det("第二句", ts=t) for t in (2.5, 3.5)
        ]
        lines = merge_lines(dets)
        assert len(lines) == 2


class TestDetectLanguage:
    def test_chinese(self):
        assert detect_language("你好，世界") == "zh"

    def test_english(self):
        assert detect_language("Hello world") == "en"

    def test_mixed_counts_as_zh(self):
        assert detect_language("Hello 你好") == "zh"


class TestExtractorConfig:
    def test_sample_interval_clamped(self):
        """采样间隔被钳制在 0.5~1.0 秒。"""
        assert SubtitleOCRExtractor(sample_interval=0.1).sample_interval == 0.5
        assert SubtitleOCRExtractor(sample_interval=5.0).sample_interval == 1.0
