"""规则标签分析：基于公开元数据（标题/描述/话题）的关键词匹配。

当未配置大模型或大模型调用失败时作为兜底路线使用。
"""

from __future__ import annotations

from ..config import AppConfig
from ..models import AnalysisResult, RiskAssessment, TagHit, VideoMetadata
from ..tags import TAG_DEFS, TAG_KEYWORDS, find_tag, parent_category

_HIGH_RISK_CATEGORIES = {"虚假健康信息", "金融风险"}
_HIGH_RISK_TAGS = {
    "偏方治病", "虚假疗效", "伪科学", "虚假理财", "投资骗局", "快速致富",
}
_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def _merge_confidence(current: float, incoming: float) -> float:
    return max(current, incoming)


def input_text_preview(video: VideoMetadata, limit: int = 160) -> str:
    """展示给用户和发送给大模型的公开文本摘要。"""
    title = " ".join(str(video.title or "").split())
    description = " ".join(str(video.description or "").split())
    parts = []
    if title:
        parts.append(f"标题：{title}")
    if description and description != title:
        parts.append(f"描述：{description}")
    if video.hashtags:
        parts.append("话题：" + " ".join(f"#{tag}" for tag in video.hashtags))
    text = "；".join(parts) or "（无可用文字信息）"
    return text[:limit] + ("…" if len(text) > limit else "")


def assess_risk(hits: list[TagHit]) -> RiskAssessment:
    """风险仅作为展示信息，不再用于阻塞决策或触发人工核验。"""
    negative_hits = [
        hit
        for hit in hits
        if (tag := find_tag(hit.name)) and tag.polarity == "negative" and hit.confidence >= 0.6
    ]
    if negative_hits:
        top = negative_hits[0]
        category = parent_category(top.name)
        high = (
            top.name in _HIGH_RISK_TAGS
            or (category in _HIGH_RISK_CATEGORIES and top.confidence >= 0.75)
        )
        names = "、".join(hit.name for hit in negative_hits[:3])
        if high:
            return RiskAssessment(level="high", reason=f"命中高风险标签：{names}")
        return RiskAssessment(level="medium", reason=f"命中反向标签：{names}")
    return RiskAssessment(level="low", reason="未发现明显风险信号")


class MetadataAnalyzer:
    name = "metadata"

    def analyze(self, video: VideoMetadata, config: AppConfig) -> AnalysisResult:
        text = " ".join(
            part for part in (video.title, video.description, " ".join(video.hashtags)) if part
        )
        lowered = text.lower()
        scores: dict[str, float] = {}

        # 1) 话题标签：与标签名或关键词直接命中时置信度更高。
        for raw in video.hashtags:
            tag_name = raw.strip().lstrip("#")
            if not tag_name:
                continue
            if tag_name in TAG_DEFS:
                scores[tag_name] = _merge_confidence(scores.get(tag_name, 0.0), 0.95)
                continue
            for name, keywords in TAG_KEYWORDS.items():
                if tag_name == name or (len(tag_name) >= 2 and (tag_name in name or name in tag_name)):
                    scores[name] = _merge_confidence(scores.get(name, 0.0), 0.86)
                elif any(kw and kw.lower() in tag_name.lower() for kw in keywords):
                    scores[name] = _merge_confidence(scores.get(name, 0.0), 0.82)

        # 2) 标题与描述关键词匹配。
        for name, keywords in TAG_KEYWORDS.items():
            hits = sum(1 for kw in keywords if kw and kw.lower() in lowered)
            if hits:
                confidence = min(0.9, 0.6 + 0.08 * min(hits, 4))
                scores[name] = _merge_confidence(scores.get(name, 0.0), confidence)

        # 3) 命中二级标签时补上一级分类，方便用户按大类设置偏好。
        for name in list(scores):
            category = parent_category(name)
            if category != name and category in TAG_DEFS:
                scores[category] = _merge_confidence(
                    scores.get(category, 0.0), round(scores[name] * 0.92, 3)
                )

        # 4) 未被规则库识别的话题仍作为普通内容标签输出。
        for raw in video.hashtags:
            name = raw.strip().lstrip("#")
            if name and name not in scores:
                scores[name] = 0.62

        hits = [
            TagHit(name=name, confidence=round(confidence, 3), source=self.name)
            for name, confidence in sorted(
                scores.items(), key=lambda item: (-item[1], item[0])
            )[:16]
        ]

        risk = assess_risk(hits)
        tag_summary = "、".join(f"{hit.name}({hit.confidence:.2f})" for hit in hits[:6]) or "无"
        notes = [
            f"输入文本：{input_text_preview(video)}",
            "识别方式：标签规则匹配（未使用大模型）",
            f"命中标签：{tag_summary}",
        ]
        return AnalysisResult(
            video_id=video.video_id,
            title=video.title,
            author=video.author,
            hashtags=list(video.hashtags),
            tags=hits,
            risk=risk,
            engine_notes=notes,
        )


def risk_rank(level: str) -> int:
    return _RISK_ORDER.get(level, 0)
