"""识别流水线：配置了大模型时优先用模型分析文本，否则回退标签规则。"""

from __future__ import annotations

from .config import AppConfig
from .engines.ai import LLMTextAnalyzer
from .engines.metadata import MetadataAnalyzer
from .models import AnalysisResult, VideoMetadata


def analyze_video(video: VideoMetadata, config: AppConfig) -> AnalysisResult:
    if config.ai_base_url and config.ai_model:
        try:
            return LLMTextAnalyzer(
                config.ai_base_url,
                config.ai_model,
                config.ai_api_key,
                config.ai_timeout,
                config.ai_max_retries,
                config.ai_retry_delay,
            ).analyze(video, config)
        except Exception as exc:
            fallback = MetadataAnalyzer().analyze(video, config)
            fallback.engine_notes.insert(
                0, f"大模型分析失败，已回退到标签规则：{exc}"
            )
            return fallback
    fallback = MetadataAnalyzer().analyze(video, config)
    fallback.engine_notes.insert(
        0, "未配置大模型，使用标签规则匹配（可通过 qinglang ai set 配置）"
    )
    return fallback
