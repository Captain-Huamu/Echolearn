"""模块 B 增强：任意布局单词截图走 LLM 抽取（items → 阅读顺序文本 → LLM → 词条）。

模拟市面上多种单词本形态（两列/单列/词典卡/带音标/照片噪声），验证「本地 OCR 文本化
→ LLM 摘取」流水线：阅读顺序重建正确、分批正确、JSON 解析正确、上下文确实进了提示词。
"""

import json

import pytest

from app.services.llm.base import LLMResponse
from app.services.vocabulary_ocr_import import (
    extract_words_llm,
    items_to_reading_text,
    parse_extract_json,
)


class CapturingProvider:
    """依次吐出 canned JSON，并记录每次收到的 messages（断言上下文是否被投喂）。"""

    name = "mock"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[list] = []

    def chat(self, messages, temperature=0.3, json_mode=False):
        self.calls.append(messages)
        content = self.responses.pop(0) if self.responses else "[]"
        return LLMResponse(content=content)


# ---------- 各形态模拟（items = [(y_center, x_center, text, conf)]） ----------

def two_column_baicizhan():
    """百词斩式两列：左英文右中文，混页眉/日期分组/复习提醒噪音。"""
    return [
        (10.0, 300.0, "共557词", 0.9),
        (60.0, 100.0, "apple", 0.95), (60.0, 500.0, "苹果", 0.9),
        (120.0, 100.0, "run", 0.92), (120.0, 500.0, "跑；运行", 0.88),
        (180.0, 300.0, "2026.10.21 31词", 0.9),
        (240.0, 100.0, "effect", 0.7), (240.0, 500.0, "下次复习：17天后", 0.95),
        (300.0, 100.0, "affect", 0.93), (300.0, 500.0, "影响", 0.91),
    ]


def stacked_single_column():
    """单列上下排：词一行、义一行（照片/手抄本常见）。"""
    return [
        (10.0, 100.0, "apple", 0.95),
        (50.0, 100.0, "苹果", 0.9),
        (90.0, 100.0, "run", 0.92),
        (130.0, 100.0, "跑", 0.88),
    ]


def word_with_phonetic():
    """词典卡：词 + 音标 + 词性释义同行混排。"""
    return [
        (10.0, 100.0, "apple", 0.95), (10.0, 300.0, "/ˈæpl/", 0.8), (10.0, 500.0, "n. 苹果", 0.9),
        (80.0, 100.0, "banana", 0.94), (80.0, 500.0, "n. 香蕉", 0.9),
    ]


def photo_noisy():
    """照片：OCR 误读 + 抖动 + 噪声碎片。"""
    return [
        (10.0, 95.0, "app1e", 0.6), (10.0, 490.0, "苹呆", 0.55),
        (70.0, 100.0, "run", 0.9), (70.0, 500.0, "跑", 0.88),
        (130.0, 120.0, "I", 0.5),
    ]


# ---------- 阅读顺序重建 ----------

def test_reading_text_two_column():
    assert items_to_reading_text(two_column_baicizhan()) == (
        "共557词\napple 苹果\nrun 跑；运行\n2026.10.21 31词\neffect 下次复习：17天后\naffect 影响"
    )


def test_reading_text_stacked():
    assert items_to_reading_text(stacked_single_column()) == "apple\n苹果\nrun\n跑"


def test_reading_text_phonetic_card():
    assert items_to_reading_text(word_with_phonetic()) == (
        "apple /ˈæpl/ n. 苹果\nbanana n. 香蕉"
    )


def test_reading_text_photo_noise():
    assert items_to_reading_text(photo_noisy()) == "app1e 苹呆\nrun 跑\nI"


# ---------- LLM 摘取流水线 ----------

def test_extract_words_llm_feeds_context_and_parses():
    provider = CapturingProvider([
        json.dumps([
            {"word": "apple", "meaning": "苹果"},
            {"word": "run", "meaning": "跑；运行"},
            {"word": "affect", "meaning": "影响"},
        ])
    ])
    out = extract_words_llm(two_column_baicizhan(), provider)
    assert [r["word"] for r in out] == ["apple", "run", "affect"]
    assert out[0]["meaning"] == "苹果"
    assert out[0]["confidence"] == 1.0 and out[0]["low_confidence"] is False
    # 上下文确实进了提示词（含噪音行，交给 LLM 自己丢弃）
    prompt = provider.calls[0][0].content
    assert "apple 苹果" in prompt
    assert "共557词" in prompt and "下次复习：17天后" in prompt


def test_extract_words_llm_batches(monkeypatch):
    from app.services import vocabulary_ocr_import as v

    monkeypatch.setattr(v, "MAX_PROMPT_CHARS", 12)  # 强制两行一拆成两批
    provider = CapturingProvider([
        json.dumps([{"word": "apple", "meaning": "苹果"}]),
        json.dumps([{"word": "run", "meaning": "跑"}]),
    ])
    items = [
        (10.0, 100.0, "apple", 0.9), (10.0, 500.0, "苹果", 0.9),
        (70.0, 100.0, "run", 0.9), (70.0, 500.0, "跑", 0.9),
    ]
    out = extract_words_llm(items, provider)
    assert len(provider.calls) == 2
    assert [r["word"] for r in out] == ["apple", "run"]


def test_extract_words_llm_empty_raises():
    with pytest.raises(RuntimeError, match="未识别到文字"):
        extract_words_llm([], CapturingProvider([]))


# ---------- JSON 解析 ----------

def test_parse_extract_json_plain():
    out = parse_extract_json(json.dumps([
        {"word": "apple", "meaning": "苹果"},
        {"word": "get up", "meaning": "起床"},
    ]))
    assert [r["word"] for r in out] == ["apple", "get up"]
    assert out[0]["meaning"] == "苹果"


def test_parse_extract_json_markdown_fence_and_filters():
    out = parse_extract_json('```json\n[{"word": "apple", "meaning": "苹果"}, {"word": "X", "meaning": "跳过"}]\n```')
    assert [r["word"] for r in out] == ["apple"]  # 单字母 X 被过滤


def test_parse_extract_json_not_array_raises():
    with pytest.raises(RuntimeError, match="JSON 数组"):
        parse_extract_json(json.dumps({"word": "apple"}))
