"""推荐偏好决策引擎。"""

from __future__ import annotations

from .config import AppConfig
from .models import AnalysisResult, Decision
from .tags import tag_matches


def decide(analysis: AnalysisResult, config: AppConfig) -> Decision:
    positive = set(config.positive_tags)
    negative = set(config.negative_tags)
    blocked = set(config.blocked_tags)
    threshold = float(config.min_confidence)

    # 低置信度标签优先不处理：低于阈值的一律不参与匹配与自动反馈。
    eligible = [tag for tag in analysis.tags if tag.confidence >= threshold]
    best_confidence = max((tag.confidence for tag in analysis.tags), default=0.0)
    if not eligible:
        return Decision(
            action="skip",
            score=0.0,
            reason=(
                f"低置信度，不处理（最高置信度 {best_confidence:.2f} < 阈值 {threshold:.2f}）"
            ),
        )

    positive_hits: list[tuple[str, float]] = []
    negative_hits: list[tuple[str, float]] = []
    blocked_hits: list[tuple[str, float]] = []
    neutral_exists = False

    for tag in eligible:
        in_blocked = tag_matches(tag.name, blocked)
        in_pos = tag_matches(tag.name, positive)
        in_neg = tag_matches(tag.name, negative)
        if in_blocked:
            blocked_hits.append((tag.name, tag.confidence))
        elif in_pos and not in_neg:
            positive_hits.append((tag.name, tag.confidence))
        elif in_neg and not in_pos:
            negative_hits.append((tag.name, tag.confidence))
        elif not in_pos and not in_neg:
            neutral_exists = True

    pos_confidence = max((conf for _, conf in positive_hits), default=0.0)
    neg_confidence = max((conf for _, conf in negative_hits), default=0.0)

    score = 0.0
    if pos_confidence:
        score += config.positive_weight * pos_confidence
    if neg_confidence:
        score += config.negative_weight * neg_confidence
    if neutral_exists and not pos_confidence and not neg_confidence:
        # 普通内容的小幅基础分，让「正常浏览」与「命中反向」区分开。
        score += 3.0
    score = round(score, 2)

    blocked_names = [name for name, _ in blocked_hits]
    if blocked_names:
        action = "not_interested"
        reason = f"命中已屏蔽标签：{'、'.join(blocked_names[:3])}，持续反馈降低推荐概率"
    elif score >= config.like_threshold:
        action = "like"
        reason = f"高度符合正向偏好（综合分 {score}）"
    elif score <= config.dislike_threshold:
        action = "not_interested"
        reason = f"命中反向偏好（综合分 {score}）"
    else:
        action = "watch"
        reason = f"普通内容，正常浏览（综合分 {score}）"

    return Decision(
        action=action,
        score=score,
        matched_positive=[name for name, _ in positive_hits],
        matched_negative=[name for name, _ in negative_hits],
        matched_blocked=blocked_names,
        reason=reason,
    )
