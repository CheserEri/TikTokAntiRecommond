"""本地配置与目录管理。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def home_dir() -> Path:
    override = os.environ.get("QINGLANG_HOME", "").strip()
    base = Path(override) if override else Path.home() / ".qinglang"
    base.mkdir(parents=True, exist_ok=True)
    return base


def profile_dir() -> Path:
    path = home_dir() / "douyin-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return home_dir() / "config.json"


def db_path() -> Path:
    return home_dir() / "history.db"


@dataclass
class AppConfig:
    positive_tags: list[str] = field(
        default_factory=lambda: ["健康科普", "生活技巧", "文化艺术", "社会知识"]
    )
    negative_tags: list[str] = field(
        default_factory=lambda: [
            "虚假健康信息", "焦虑营销", "商业诱导", "金融风险", "低质内容", "情绪操纵"
        ]
    )
    # 用户根据标签频率排行决定屏蔽的标签；命中后持续执行不感兴趣反馈
    blocked_tags: list[str] = field(default_factory=list)
    # 低于该置信度的标签不参与决策，直接不处理
    min_confidence: float = 0.6
    # 决策权重（仅代表本软件自身评分）
    positive_weight: float = 10.0
    negative_weight: float = -15.0
    like_threshold: float = 5.0
    dislike_threshold: float = -5.0
    # 大模型文本话题识别（OpenAI 兼容接口，Ollama 也可用 /v1 端点）
    ai_base_url: str = ""
    ai_model: str = ""
    ai_api_key: str = ""
    ai_timeout: float = 60.0
    ai_max_retries: int = 2
    ai_retry_delay: float = 1.0
    # 自动执行安全：每日互动上限与观看时长随机抖动比例
    daily_action_limit: int = 30
    dwell_jitter: float = 0.25

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppConfig":
        known = {key: raw[key] for key in raw if key in cls.__dataclass_fields__}
        return cls(**known)


def load_config() -> AppConfig:
    path = config_path()
    if not path.is_file():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppConfig()
    if not isinstance(raw, dict):
        return AppConfig()
    return AppConfig.from_dict(raw)


def save_config(config: AppConfig) -> None:
    config_path().write_text(
        json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
