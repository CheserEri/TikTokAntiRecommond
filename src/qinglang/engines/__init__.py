"""可插拔识别引擎。"""

from .base import Analyzer
from .metadata import MetadataAnalyzer

__all__ = ["Analyzer", "MetadataAnalyzer"]
