"""评测工具：用带人工标注的样本评估标签识别与动作一致率。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from .config import AppConfig
from .decision import decide
from .models import AnalysisResult, VideoMetadata
from .pipeline import analyze_video

AnalyzeFn = Callable[[VideoMetadata, AppConfig], AnalysisResult]


def load_samples(path: str | Path) -> list[dict[str, Any]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("评测样本文件必须是 JSON 数组")
    samples = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 条样本不是对象")
        if not str(item.get("title") or "").strip():
            raise ValueError(f"第 {index} 条样本缺少 title")
        samples.append(item)
    return samples


def evaluate_samples(
    samples: list[dict[str, Any]],
    config: AppConfig,
    *,
    analyzer: AnalyzeFn | None = None,
) -> dict[str, Any]:
    analyze_fn = analyzer or analyze_video
    rows: list[dict[str, Any]] = []
    total_hits = 0
    total_predicted = 0
    total_expected = 0
    tag_samples = 0
    exact_matches = 0
    action_total = 0
    action_correct = 0
    errors = 0
    skipped = 0
    latencies: list[float] = []

    for sample in samples:
        video = VideoMetadata(
            video_id=str(sample.get("id") or ""),
            title=str(sample.get("title") or ""),
            description=str(sample.get("description") or ""),
            author=str(sample.get("author") or ""),
            hashtags=[str(tag) for tag in sample.get("hashtags") or []],
        )
        expected_tags = [str(tag) for tag in sample.get("expected_tags") or []]
        expected_action = str(sample.get("expected_action") or "")
        start = time.perf_counter()
        error = ""
        predicted_tags: list[str] = []
        decision_action = ""
        process: list[str] = []
        try:
            analysis = analyze_fn(video, config)
            decision = decide(analysis, config)
            predicted_tags = [
                tag.name
                for tag in analysis.tags
                if tag.confidence >= config.min_confidence
            ]
            decision_action = decision.action
            process = list(analysis.engine_notes)
        except Exception as exc:  # 单条失败不影响整批评测
            errors += 1
            error = str(exc)
        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        latencies.append(latency_ms)

        if decision_action == "skip":
            skipped += 1
        predicted_set = set(predicted_tags)
        expected_set = set(expected_tags)
        hits = sorted(expected_set & predicted_set)
        extra = sorted(predicted_set - expected_set)
        if expected_tags:
            tag_samples += 1
            total_hits += len(hits)
            total_predicted += len(predicted_set)
            total_expected += len(expected_set)
            if expected_set == predicted_set:
                exact_matches += 1

        action_match: bool | None = None
        if expected_action and decision_action:
            action_total += 1
            action_match = expected_action == decision_action
            if action_match:
                action_correct += 1

        rows.append(
            {
                "id": video.video_id,
                "title": video.title,
                "expected_tags": expected_tags,
                "predicted_tags": predicted_tags,
                "hit_tags": hits,
                "extra_tags": extra,
                "decision_action": decision_action,
                "expected_action": expected_action,
                "action_match": action_match,
                "latency_ms": latency_ms,
                "error": error,
                "process": process,
            }
        )

    precision = total_hits / total_predicted if total_predicted else 0.0
    recall = total_hits / total_expected if total_expected else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "total": len(samples),
        "errors": errors,
        "skipped": skipped,
        "model": config.ai_model or "规则标签（未配置大模型）",
        "min_confidence": config.min_confidence,
        "tag_metrics": {
            "samples": tag_samples,
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "f1": round(f1, 3),
            "exact_match_rate": round(exact_matches / tag_samples, 3) if tag_samples else 0.0,
        },
        "action_metrics": {
            "samples": action_total,
            "accuracy": round(action_correct / action_total, 3) if action_total else 0.0,
        },
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "rows": rows,
    }
