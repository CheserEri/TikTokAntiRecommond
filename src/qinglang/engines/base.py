"""识别引擎接口：两条路线与后续 OCR/ASR 扩展共用同一输入输出。"""

from __future__ import annotations

from typing import Protocol

from ..config import AppConfig
from ..models import AnalysisResult, VideoMetadata


class Analyzer(Protocol):
    name: str

    def analyze(self, video: VideoMetadata, config: AppConfig) -> AnalysisResult:
        """根据公开元数据/画面/语音生成统一标签与风险判断。"""
