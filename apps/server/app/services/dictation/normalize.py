"""听写文本标准化：大小写、标点、缩写展开、数字↔单词、英美拼写。

所有函数为纯函数，便于单测。映射表可按需扩充。
"""

import re

# ---------- 常见缩写展开（小写形式） ----------
CONTRACTIONS: dict[str, str] = {
    "aren't": "are not", "can't": "cannot", "couldn't": "could not",
    "didn't": "did not", "doesn't": "does not", "don't": "do not",
    "hadn't": "had not", "hasn't": "has not", "haven't": "have not",
    "he'd": "he would", "he'll": "he will", "he's": "he is",
    "i'd": "i would", "i'll": "i will", "i'm": "i am", "i've": "i have",
    "isn't": "is not", "it'll": "it will", "it's": "it is",
    "let's": "let us", "mustn't": "must not",
    "she'd": "she would", "she'll": "she will", "she's": "she is",
    "shouldn't": "should not", "that's": "that is", "there's": "there is",
    "they'd": "they would", "they'll": "they will", "they're": "they are",
    "they've": "they have", "wasn't": "was not", "we'd": "we would",
    "we'll": "we will", "we're": "we are", "we've": "we have",
    "weren't": "were not", "what's": "what is", "won't": "will not",
    "wouldn't": "would not", "you'd": "you would", "you'll": "you will",
    "you're": "you are", "you've": "you have",
}

# ---------- 数字 ↔ 单词（0-20 + 整十） ----------
NUMBER_WORDS: dict[str, str] = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
    "10": "ten", "11": "eleven", "12": "twelve", "13": "thirteen",
    "14": "fourteen", "15": "fifteen", "16": "sixteen", "17": "seventeen",
    "18": "eighteen", "19": "nineteen", "20": "twenty", "30": "thirty",
    "40": "forty", "50": "fifty", "60": "sixty", "70": "seventy",
    "80": "eighty", "90": "ninety",
}
# 反向：单词 → 数字
WORD_NUMBERS: dict[str, str] = {v: k for k, v in NUMBER_WORDS.items()}

# ---------- 英美拼写差异（统一为美式；可通过开关关闭） ----------
UK_TO_US: dict[str, str] = {
    "colour": "color", "colours": "colors", "favour": "favor", "favourite": "favorite",
    "honour": "honor", "neighbour": "neighbor", "behaviour": "behavior",
    "centre": "center", "theatre": "theater", "metre": "meter", "litre": "liter",
    "organise": "organize", "organised": "organized", "realise": "realize",
    "realised": "realized", "recognise": "recognize", "analyse": "analyze",
    "travelled": "traveled", "travelling": "traveling", "cancelled": "canceled",
    "grey": "gray", "programme": "program", "licence": "license",
    "defence": "defense", "offence": "offense",
}


def normalize_text(text: str, uk_us: bool = True) -> str:
    """标准化文本：小写 → 缩写展开 → 去标点 → 数字转单词 → 英美拼写统一 → 压缩空白。

    Args:
        text: 原始文本
        uk_us: 是否把英式拼写统一为美式（可配置开关）
    """
    text = text.lower().strip()
    # 缩写展开（先做，避免撇号被标点规则删掉）
    for contraction, expansion in CONTRACTIONS.items():
        text = re.sub(rf"\b{re.escape(contraction)}\b", expansion, text)
    # 连字符视为空格（well-known → well known）
    text = text.replace("-", " ")
    # 去掉标点（保留字母数字与空白）
    text = re.sub(r"[^\w\s]", "", text, flags=re.UNICODE)
    # 数字 → 单词（独立数字词才替换，避免 3rd 之类被破坏）
    words = text.split()
    words = [NUMBER_WORDS.get(w, w) for w in words]
    if uk_us:
        words = [UK_TO_US.get(w, w) for w in words]
    return " ".join(words)


def tokenize(text: str, uk_us: bool = True) -> list[str]:
    """标准化并分词。"""
    normalized = normalize_text(text, uk_us)
    return normalized.split() if normalized else []
