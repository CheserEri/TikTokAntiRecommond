"""统一数据模型：两条识别路线最终都输出 AnalysisResult。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class VideoMetadata:
    """当前播放视频的公开元数据。"""

    video_id: str = ""
    title: str = ""
    description: str = ""
    author: str = ""
    hashtags: list[str] = field(default_factory=list)
    duration: int | None = None
    url: str = ""
    source: str = "dom"
    is_playing: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TagHit:
    name: str
    confidence: float
    source: str = "metadata"


@dataclass
class RiskAssessment:
    level: str = "low"  # low / medium / high
    reason: str = ""


@dataclass
class AnalysisResult:
    """内容分析的统一输出结构。"""

    video_id: str
    title: str
    author: str
    hashtags: list[str]
    tags: list[TagHit] = field(default_factory=list)
    risk: RiskAssessment = field(default_factory=RiskAssessment)
    engine_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "title": self.title,
            "author": self.author,
            "hashtags": list(self.hashtags),
            "tags": [asdict(tag) for tag in self.tags],
            "risk": asdict(self.risk),
            "engine_notes": list(self.engine_notes),
        }


@dataclass
class Decision:
    """偏好决策结果。action 取值：like / watch / not_interested / skip。"""

    action: str
    score: float
    matched_positive: list[str] = field(default_factory=list)
    matched_negative: list[str] = field(default_factory=list)
    matched_blocked: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
