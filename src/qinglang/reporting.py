"""周报生成：把看板数据与标签建议整理成可读报告。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .config import AppConfig
from .discovery import build_search_suggestions
from .store import dashboard_stats


def build_report(config: AppConfig, days: int = 7) -> dict[str, Any]:
    days = max(1, int(days))
    end = datetime.now().date()
    start = end - timedelta(days=days - 1)
    data = dashboard_stats(days)
    summary = data["preference_summary"]
    effect = data["blocked_effect"]
    highlights: list[str] = []

    highlights.append(
        f"近 {days} 天共分析 {summary['window_analyses']} 条视频，"
        f"正向偏好命中率 {summary['positive_match_rate']:.0%}，"
        f"反向偏好命中率 {summary['negative_match_rate']:.0%}，"
        f"平均综合分 {summary['avg_score']:.2f}。"
    )
    if data["category_distribution"]:
        top_cat = "、".join(
            f"{item['category']} {item['share']:.0%}"
            for item in data["category_distribution"][:5]
        )
        highlights.append(f"内容分类占比前五：{top_cat}。")
    if effect["blocked_hits"] or effect["not_interested_feedback"]:
        highlights.append(
            f"屏蔽标签命中 {effect['blocked_hits']} 次，"
            f"成功执行不感兴趣反馈 {effect['not_interested_feedback']} 次。"
        )
    else:
        highlights.append("近期没有命中已屏蔽标签的记录。")
    if data["feedback_count"]:
        highlights.append(f"累计已执行反馈 {data['feedback_count']} 次。")
    else:
        highlights.append("近期还没有执行真实反馈。")

    return {
        "period": {
            "days": days,
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
        "overview": {
            "total_analyses": data["total"],
            "window_analyses": summary["window_analyses"],
            "positive_hit_analyses": data["positive_hit_analyses"],
            "negative_hit_analyses": data["negative_hit_analyses"],
            "high_risk": data["high_risk"],
            "feedback_count": data["feedback_count"],
            "actions": data["actions"],
            "preference_summary": summary,
        },
        "top_tags": data["top_tags"],
        "category_distribution": data["category_distribution"],
        "daily_trend": data["daily_trend"],
        "blocked_effect": effect,
        "suggestions": build_search_suggestions(config, limit=5),
        "highlights": highlights,
    }


def format_report_text(report: dict[str, Any]) -> str:
    period = report["period"]
    lines = [
        f"清朗推荐周报（{period['start']} ~ {period['end']}，共 {period['days']} 天）",
        "",
        "【核心结论】",
    ]
    lines.extend(f"- {item}" for item in report["highlights"])

    lines.append("")
    lines.append("【内容分类占比】")
    categories = report["category_distribution"]
    if categories:
        for item in categories[:8]:
            lines.append(f"- {item['category']}：{item['count']} 条（{item['share']:.0%}）")
    else:
        lines.append("- 暂无数据")

    lines.append("")
    lines.append("【高频标签】")
    if report["top_tags"]:
        text = "、".join(f"{name}×{count}" for name, count in report["top_tags"][:10])
        lines.append(f"- {text}")
    else:
        lines.append("- 暂无数据")

    lines.append("")
    lines.append("【按日趋势】")
    for day in report["daily_trend"]:
        lines.append(
            f"- {day['date']}：分析 {day['analyses']} 条，"
            f"正向命中 {day['positive_hits']}，反向命中 {day['negative_hits']}，"
            f"屏蔽命中 {day['blocked_hits']}，反馈 {day['feedback_count']}"
        )

    lines.append("")
    lines.append("【下一步建议】")
    if report["suggestions"]:
        for item in report["suggestions"]:
            lines.append(f"- 搜索「{item['keyword']}」：{item['url']}")
    else:
        lines.append("- 暂未设置正向标签，可先用 prefs set --positive 配置")
    return "\n".join(lines)
