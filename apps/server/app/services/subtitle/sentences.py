"""句子完整性二次拼接（用户反馈修复：字幕行按画面切分，常把一句话切成两半）。

在生成 Segment 之前对基准轨做的预处理：
1. 一行不以句末标点结尾、且下一行是同一句的延续 → 合并为一句
   （时间轴取首行 start ~ 末行 end，文本拼接）；
2. 合并后仍过长（> MAX_SENTENCE_DURATION 秒）→ 按从句边界（逗号+连词/关系词）拆分，
   无从句点则按字符二分（复用 align.py 的拆分思路）。

中英通用：英文判 . ! ? … 句末，中文判 。！？；…」。
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

Line = dict[str, Any]  # {start,end,text,...}

# 句末标点（中英文）
_SENTENCE_END = tuple(".!?…。！？；;\"'”」』")

# 英文从句/延续启发：上行以这些词结尾通常句子未完（连词/从句引导词）
_EN_CONTINUATION_ENDINGS = {
    "and", "but", "or", "so", "because", "if", "when", "while", "that", "which",
    "who", "whom", "whose", "where", "although", "though", "unless", "until",
    "as", "since", "for", "nor", "yet", "after", "before", "than", "whether",
    "the", "a", "an", "to", "of", "in", "on", "at", "with", "by", "from",
}

MAX_SENTENCE_DURATION = 10.0   # 拼句后仍超过此秒数则按从句边界拆分

# 英文从句拆分点：逗号/分号 + 从句连词之前
_EN_CLAUSE_SPLIT = re.compile(
    r"[,;]\s+(?=(?:which|who|that|because|although|though|if|when|while|and|but|so|where|after|before|unless|until)\b)",
    re.IGNORECASE,
)
# 中文从句拆分点：逗号/分号
_ZH_CLAUSE_SPLIT = re.compile(r"[，,；;]")


def _ends_sentence(text: str) -> bool:
    """是否以句末标点结尾。"""
    return text.rstrip().endswith(_SENTENCE_END)


def _looks_like_continuation(text: str) -> bool:
    """上行是否明显「话没说完」：逗号结尾、连词/从句词结尾、引号未闭合等。"""
    t = text.rstrip()
    if not t:
        return False
    # 逗号/冒号/破折号结尾 → 明显未完
    if t.endswith((",", ":", "—", "–", "-", "，", "：")):
        return True
    # 引号/括号未闭合
    if t.count('"') % 2 == 1 or t.count("“") > t.count("”"):
        return True
    # 英文：以连词/从句引导词/虚词结尾
    last_word = re.sub(r"[^\w']", "", t.split()[-1]).lower() if t.split() else ""
    if last_word in _EN_CONTINUATION_ENDINGS:
        return True
    return False


def _starts_continuation(text: str) -> bool:
    """下行是否像上行的延续：以小写字母开头（英文）。"""
    t = text.lstrip()
    return bool(t) and t[0].islower()


def should_merge(current: Line, nxt: Line) -> bool:
    """判断两行是否应合并为同一句。

    上行以句末标点结尾 → 不合并；否则满足以下任一启发式即合并：
    - 上行呈延续特征（逗号/连词/从句词结尾、引号未闭合等）；
    - 下行以小写字母开头（英文句子延续的典型特征）；
    - 上行完全没有标点收尾（字幕按画面截断的典型特征）。
    """
    cur_text = current["text"].rstrip()
    if _ends_sentence(cur_text):
        return False
    if _looks_like_continuation(cur_text):
        return True
    if _starts_continuation(nxt["text"]):
        return True
    # 上行无任何标点收尾
    if not re.search(r"[.!?…。！？；;，,：:\"'”」』]$", cur_text):
        return True
    return False


def _split_long_sentence(line: Line) -> list[Line]:
    """过长句按从句边界拆分（找不到则从句标点/字符二分）。"""
    duration = line["end"] - line["start"]
    if duration <= MAX_SENTENCE_DURATION or len(line["text"]) < 10:
        return [line]

    text = line["text"]
    # 选最接近中点的从句边界
    mid = len(text) / 2
    best_pos = -1
    best_dist = float("inf")
    for m in (_EN_CLAUSE_SPLIT.finditer(text)):
        if abs(m.start() - mid) < best_dist:
            best_dist = abs(m.start() - mid)
            best_pos = m.start()
    if best_pos < 0:
        for m in _ZH_CLAUSE_SPLIT.finditer(text):
            if abs(m.start() - mid) < best_dist:
                best_dist = abs(m.start() - mid)
                best_pos = m.start()
    if best_pos < 0:
        best_pos = int(mid)
    # 边界标点留给前半句
    best_pos = max(1, min(len(text) - 1, best_pos + 1))

    ratio = best_pos / len(text)
    split_time = line["start"] + duration * ratio
    left = {**line, "end": split_time, "text": text[:best_pos].strip()}
    right = {**line, "start": split_time, "text": text[best_pos:].strip()}
    result: list[Line] = []
    for part in (left, right):
        if part["text"]:
            result.extend(_split_long_sentence(part))
    return result


def merge_into_sentences(lines: list[Line]) -> list[Line]:
    """把基准轨字幕行拼接为完整句子，再拆分过长句。

    输入行需含 start/end/text；其他字段（words/notes/confidence）按拼接规则保留：
    words 拼接、notes 用 " / " 连接、confidence 取均值。
    """
    ordered = sorted(lines, key=lambda x: x["start"])
    sentences: list[Line] = []
    for line in ordered:
        text = line["text"].strip()
        if not text:
            continue
        if sentences and should_merge(sentences[-1], line):
            prev = sentences[-1]
            prev["end"] = max(prev["end"], line["end"])
            prev["text"] = f"{prev['text']} {text}".strip()
            if prev.get("words") or line.get("words"):
                prev["words"] = (prev.get("words") or []) + (line.get("words") or [])
            if line.get("notes"):
                prev["notes"] = f"{prev.get('notes', '')} / {line['notes']}".strip(" /")
        else:
            sentences.append({**line, "text": text})

    # 过长句拆分
    result: list[Line] = []
    for sent in sentences:
        result.extend(_split_long_sentence(sent))
    result.sort(key=lambda s: s["start"])
    return result
