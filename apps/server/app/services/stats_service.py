"""学习统计聚合（阶段 8）：时长/句数/平均分趋势/打卡/易错词排行。

数据来源：DictationAttempt（duration_ms、score、diff_json、created_at）。
"""

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSetting, DictationAttempt

logger = logging.getLogger(__name__)


def _date_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d")


def get_daily_goal(db: Session) -> dict[str, int]:
    """读取每日目标（句数/分钟），存于 AppSetting。"""
    def _get(key: str, default: int) -> int:
        row = db.get(AppSetting, key)
        return int(row.value) if row and row.value.isdigit() else default

    return {"sentences": _get("goal.daily_sentences", 20), "minutes": _get("goal.daily_minutes", 15)}


def compute_overview(db: Session, days: int = 90, now: datetime | None = None) -> dict[str, Any]:
    """统计总览。

    Args:
        days: 趋势/热力图回看天数（默认 90 天 ≈ 12 周）
        now: 当前时间（可注入便于测试）
    """
    now = now or datetime.now()
    today = _date_key(now)
    since = now - timedelta(days=days)

    attempts = db.scalars(
        select(DictationAttempt).where(DictationAttempt.created_at >= since)
    ).all()

    # 按天聚合
    daily: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"sentences": 0, "minutes": 0.0, "scores": []}
    )
    word_counter: dict[str, int] = defaultdict(int)
    for a in attempts:
        key = _date_key(a.created_at)
        d = daily[key]
        d["sentences"] += 1
        d["minutes"] += (a.duration_ms or 0) / 60000.0
        d["scores"].append(a.score)
        # 易错词聚合（wrong/spelling/missing 的参考词）
        if a.diff_json:
            try:
                for item in json.loads(a.diff_json):
                    if item.get("type") in ("wrong", "spelling", "missing") and item.get("ref"):
                        word_counter[item["ref"]] += 1
            except json.JSONDecodeError:
                continue

    # 趋势序列（补零）
    trend: list[dict[str, Any]] = []
    for i in range(days):
        day = now - timedelta(days=days - 1 - i)
        key = _date_key(day)
        d = daily.get(key)
        trend.append({
            "date": key,
            "sentences": d["sentences"] if d else 0,
            "minutes": round(d["minutes"], 1) if d else 0,
            "avg_score": round(sum(d["scores"]) / len(d["scores"]), 1) if d and d["scores"] else None,
        })

    # 连续打卡：从今天（或昨天，若今天还没练）往前数连续有天数 >0 的天
    streak = 0
    cursor = now
    if daily.get(today, {}).get("sentences", 0) == 0:
        cursor = now - timedelta(days=1)  # 今天还没练，从昨天起算
    while True:
        key = _date_key(cursor)
        if daily.get(key, {}).get("sentences", 0) > 0:
            streak += 1
            cursor -= timedelta(days=1)
        else:
            break

    # 今日进度与目标
    goal = get_daily_goal(db)
    today_data = daily.get(today, {"sentences": 0, "minutes": 0.0})
    today_progress = {
        "sentences": today_data["sentences"],
        "minutes": round(today_data["minutes"], 1),
        "goal_sentences": goal["sentences"],
        "goal_minutes": goal["minutes"],
        "sentences_done": today_data["sentences"] >= goal["sentences"],
        "minutes_done": today_data["minutes"] >= goal["minutes"],
    }

    top_wrong = [
        {"word": w, "count": c}
        for w, c in sorted(word_counter.items(), key=lambda x: x[1], reverse=True)[:10]
    ]

    return {
        "days": days,
        "trend": trend,
        "streak_days": streak,
        "today": today_progress,
        "top_wrong_words": top_wrong,
        "total_sentences": sum(d["sentences"] for d in daily.values()),
        "total_minutes": round(sum(d["minutes"] for d in daily.values()), 1),
    }
