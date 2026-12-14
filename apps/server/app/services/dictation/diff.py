"""词级 diff：基于编辑距离（Needleman-Wunsch）对齐参考句与用户输入。

标记类型：
- correct：完全一致的词
- spelling：拼写接近（rapidfuzz 相似度 >= SPELLING_THRESHOLD，黄色提示）
- wrong：对齐但不相似的词（错词）
- missing：参考句有而用户没写（漏词）
- extra：用户多写的词（多词）
"""

from typing import Any

from rapidfuzz import fuzz

from app.services.dictation.normalize import tokenize

# 拼写接近判定阈值（0~100）：>= 视为 spelling 而非 wrong
SPELLING_THRESHOLD = 75

# 标记类型常量
CORRECT = "correct"
SPELLING = "spelling"
WRONG = "wrong"
MISSING = "missing"
EXTRA = "extra"


def _align(ref: list[str], inp: list[str]) -> list[tuple[str | None, str | None]]:
    """编辑距离对齐：返回 [(ref_word|None, input_word|None), ...]。

    None 表示 gap：ref=None → 多词（extra）；inp=None → 漏词（missing）。
    替换/删除/插入代价均为 1，匹配为 0。
    """
    n, m = len(ref), len(inp)
    # dp[i][j] = ref[:i] 与 inp[:j] 的最小编辑距离
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
    for j in range(1, m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if ref[i - 1] == inp[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j - 1] + cost,  # 匹配或替换
                dp[i - 1][j] + 1,         # 删除（漏词）
                dp[i][j - 1] + 1,         # 插入（多词）
            )
    # 回溯对齐路径
    alignment: list[tuple[str | None, str | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + (0 if ref[i - 1] == inp[j - 1] else 1):
            alignment.append((ref[i - 1], inp[j - 1]))
            i, j = i - 1, j - 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            alignment.append((ref[i - 1], None))
            i -= 1
        else:
            alignment.append((None, inp[j - 1]))
            j -= 1
    alignment.reverse()
    return alignment


def diff_words(reference: str, user_input: str, uk_us: bool = True) -> list[dict[str, Any]]:
    """词级 diff：返回按句子顺序排列的标记列表。

    每个元素：{"type": 标记, "ref": 参考词（可空）, "input": 用户词（可空）, "similarity": 相似度（仅 spelling）}
    """
    ref_words = tokenize(reference, uk_us)
    inp_words = tokenize(user_input, uk_us)
    result: list[dict[str, Any]] = []
    for ref_w, inp_w in _align(ref_words, inp_words):
        if ref_w is None:
            result.append({"type": EXTRA, "ref": None, "input": inp_w})
        elif inp_w is None:
            result.append({"type": MISSING, "ref": ref_w, "input": None})
        elif ref_w == inp_w:
            result.append({"type": CORRECT, "ref": ref_w, "input": inp_w})
        else:
            sim = fuzz.ratio(ref_w, inp_w)
            if sim >= SPELLING_THRESHOLD:
                result.append({"type": SPELLING, "ref": ref_w, "input": inp_w, "similarity": sim})
            else:
                result.append({"type": WRONG, "ref": ref_w, "input": inp_w})
    return result
