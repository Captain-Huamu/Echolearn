"""SM-2 间隔重复算法（SuperMemo 2 标准实现）。

review(quality, ease_factor, interval, repetitions) → 新状态 + due_at。
听写得分映射：≥95→5、80~94→4、60~79→3、<60→0（重来）。
"""

from datetime import datetime, timedelta
from typing import Any

# SM-2 参数
MIN_EASE_FACTOR = 1.3    # EF 下限
DEFAULT_EASE_FACTOR = 2.5
INITIAL_INTERVAL = 1     # 首次答对后间隔 1 天
SECOND_INTERVAL = 6      # 第二次答对后间隔 6 天

# 低分自动建卡阈值（与 dictation/score.py 的错题阈值一致）
AUTO_CARD_THRESHOLD = 80.0


def score_to_quality(score: float) -> int:
    """听写得分（0~100）→ SM-2 quality（0~5）。"""
    if score >= 95:
        return 5
    if score >= 80:
        return 4
    if score >= 60:
        return 3
    return 0  # 重来


def review(
    quality: int,
    ease_factor: float = DEFAULT_EASE_FACTOR,
    interval: int = 0,
    repetitions: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行一次 SM-2 复习。

    Args:
        quality: 评分 0~5（<3 视为未记住，重置 repetitions 与 interval）
        ease_factor: 当前难度系数
        interval: 当前间隔（天）
        repetitions: 连续答对次数
        now: 当前时间（可注入便于测试）

    Returns:
        {ease_factor, interval, repetitions, due_at}
    """
    if not 0 <= quality <= 5:
        raise ValueError(f"quality 必须在 0~5 之间：{quality}")
    now = now or datetime.now()

    # 更新 EF：EF' = EF + (0.1 - (5-q) × (0.08 + (5-q) × 0.02))，下限 1.3
    ef = ease_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    ef = max(MIN_EASE_FACTOR, ef)

    if quality < 3:
        # 未记住：重置
        repetitions = 0
        interval = INITIAL_INTERVAL
    else:
        repetitions += 1
        if repetitions == 1:
            interval = INITIAL_INTERVAL
        elif repetitions == 2:
            interval = SECOND_INTERVAL
        else:
            interval = round(interval * ef)

    return {
        "ease_factor": round(ef, 2),
        "interval": interval,
        "repetitions": repetitions,
        "due_at": now + timedelta(days=interval),
    }
