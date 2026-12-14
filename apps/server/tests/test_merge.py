"""字幕合并去重逻辑的单测（内嵌为主，OCR 补充）。"""

from app.services.subtitle.merge import merge_ocr_with_embedded, split_by_language


def _line(text: str, start: float, end: float) -> dict:
    return {"start": start, "end": end, "text": text, "confidence": 0.9}


class TestMergeOcrWithEmbedded:
    def test_duplicate_dropped(self):
        """时间重叠 + 文本高度相似的 OCR 行视为重复，丢弃。"""
        embedded = [_line("Hello world", 1.0, 2.5)]
        ocr = [_line("Hello world", 1.1, 2.4)]
        assert merge_ocr_with_embedded(embedded, ocr) == []

    def test_near_duplicate_dropped(self):
        """OCR 识别略有出入但相似度 >= 0.8 仍去重。"""
        embedded = [_line("This is a subtitle line", 1.0, 2.5)]
        ocr = [_line("This is a subtitle 1ine", 1.0, 2.5)]
        assert merge_ocr_with_embedded(embedded, ocr) == []

    def test_non_overlapping_time_kept(self):
        """时间不重叠的 OCR 行保留（内嵌缺失的部分由 OCR 补充）。"""
        embedded = [_line("Hello world", 1.0, 2.0)]
        ocr = [_line("Hello world", 10.0, 11.0)]
        kept = merge_ocr_with_embedded(embedded, ocr)
        assert len(kept) == 1

    def test_different_text_same_time_kept(self):
        """时间重叠但文本完全不同 → 保留（可能是内嵌轨没有的第二语言字幕）。"""
        embedded = [_line("你好世界欢迎", 1.0, 2.0)]
        ocr = [_line("Completely different text", 1.0, 2.0)]
        kept = merge_ocr_with_embedded(embedded, ocr)
        assert len(kept) == 1

    def test_empty_embedded_keeps_all(self):
        ocr = [_line("Only ocr line", 0.0, 1.0), _line("Another one", 2.0, 3.0)]
        assert len(merge_ocr_with_embedded([], ocr)) == 2


class TestSplitByLanguage:
    def test_split(self):
        lines = [_line("你好世界", 0, 1), _line("Hello world", 1, 2), _line("中英 mixed", 2, 3)]
        zh, en = split_by_language(lines)
        assert len(zh) == 2  # 纯中文 + 混合（含 CJK 归中文）
        assert len(en) == 1
