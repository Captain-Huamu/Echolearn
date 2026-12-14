"""听写评分：词准确率为主，按重播/提示次数少量扣分。

公式（参数见 SCORING_CONFIG，可按需调整）：
  基础分 = (correct + spelling * 拼写得分系数 - extra * 多词惩罚系数) / 参考词数 * 100，截断到 [0, 100]
  扣分   = max(0, replay_count - 免费重播次数) * 每次重播扣分 + hint_count * 每次提示扣分
  最终分 = max(0, 基础分 - 扣分)
"""

from typing import Any

# 评分公式参数（可配置；改这里即可调整评分严格程度）
SCORING_CONFIG: dict[str, float] = {
    "spelling_credit": 0.5,   # 拼写接近的词按 0.5 词计入正确数
    "extra_penalty": 0.5,     # 每个多写的词扣 0.5 个正确词
    "free_replays": 1,        # 免费重播次数（超出才扣分）
    "replay_penalty": 2,      # 每次超额重播扣 2 分
    "hint_penalty": 5,        # 每次提示扣 5 分
}

# 错词阈值：低于此分数的句子计入「错题」（供只练错题）
WRONG_SEGMENT_THRESHOLD = 80.0


def compute_score(
    diff: list[dict[str, Any]],
    replay_count: int = 0,
    hint_count: int = 0,
    config: dict[str, float] | None = None,
) -> float:
    """按评分公式计算 0~100 分。"""
    cfg = config or SCORING_CONFIG
    ref_total = sum(1 for d in diff if d["type"] != "extra")
    if ref_total == 0:
        return 0.0

    correct = sum(1 for d in diff if d["type"] == "correct")
    spelling = sum(1 for d in diff if d["type"] == "spelling")
    extra = sum(1 for d in diff if d["type"] == "extra")

    base = (correct + spelling * cfg["spelling_credit"] - extra * cfg["extra_penalty"]) / ref_total * 100
    base = max(0.0, min(100.0, base))

    deduction = (
        max(0.0, replay_count - cfg["free_replays"]) * cfg["replay_penalty"]
        + hint_count * cfg["hint_penalty"]
    )
    return round(max(0.0, base - deduction), 1)
