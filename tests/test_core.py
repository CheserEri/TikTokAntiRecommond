import json
import os
import tempfile
import unittest
from pathlib import Path

from qinglang import config as config_mod
from qinglang.adapters.douyin import parse_detail
from qinglang.config import AppConfig
from qinglang.decision import decide
from qinglang.engines.ai import (
    LLMError,
    LLMTextAnalyzer,
    parse_llm_content,
    validate_tags_payload,
)
from qinglang.discovery import build_official_guide, build_search_suggestions
from qinglang.engines.metadata import MetadataAnalyzer
from qinglang.evaluation import evaluate_samples
from qinglang.reporting import build_report, format_report_text
from qinglang.models import AnalysisResult, RiskAssessment, TagHit, VideoMetadata
from qinglang.pipeline import analyze_video
from qinglang.store import (
    blocked_effect_stats,
    category_distribution,
    clear_history,
    daily_trend,
    dashboard_stats,
    feedback_count_today,
    recent_analyses,
    record_feedback,
    save_analysis,
    stats,
    tag_ranking,
)


class _TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("QINGLANG_HOME")
        os.environ["QINGLANG_HOME"] = self._tmp.name

    def tearDown(self):
        if self._old is None:
            os.environ.pop("QINGLANG_HOME", None)
        else:
            os.environ["QINGLANG_HOME"] = self._old
        self._tmp.cleanup()


class ParseDetailTests(unittest.TestCase):
    def test_parse_detail_extracts_public_fields(self):
        detail = {
            "aweme_id": "7123456789012345678",
            "desc": "家常控糖食谱分享 #健康饮食 #合理膳食",
            "author": {"nickname": "王阿姨"},
            "video": {"duration": 45000},
            "text_extra": [{"hashtag_name": "合理膳食"}],
            "statistics": {"digg_count": 123, "comment_count": 4},
        }
        video = parse_detail(detail)
        self.assertEqual(video.video_id, "7123456789012345678")
        self.assertEqual(video.author, "王阿姨")
        self.assertEqual(video.duration, 45)
        self.assertIn("合理膳食", video.hashtags)
        self.assertIn("健康饮食", video.hashtags)
        self.assertEqual(video.source, "detail_api")
        self.assertEqual(video.extra["digg_count"], 123)

    def test_parse_detail_without_tags(self):
        video = parse_detail({"aweme_id": "1", "desc": "普通内容", "author": {}})
        self.assertEqual(video.hashtags, [])
        self.assertIsNone(video.duration)


class MetadataAnalyzerTests(unittest.TestCase):
    def test_detects_positive_tags_and_category(self):
        video = VideoMetadata(
            video_id="1",
            title="高血压日常管理",
            description="科学运动和控制血压的方法 #慢性病知识",
            hashtags=["慢性病知识"],
        )
        result = MetadataAnalyzer().analyze(video, AppConfig())
        names = {tag.name: tag.confidence for tag in result.tags}
        self.assertIn("慢性病知识", names)
        self.assertIn("健康科普", names)
        self.assertEqual(result.risk.level, "low")

    def test_detects_high_risk(self):
        video = VideoMetadata(
            video_id="2",
            title="祖传偏方根治糖尿病",
            description="包治百病 药到病除 #偏方治病",
            hashtags=["偏方治病"],
        )
        result = MetadataAnalyzer().analyze(video, AppConfig())
        self.assertEqual(result.risk.level, "high")
        self.assertIn("偏方治病", {tag.name for tag in result.tags})

    def test_medical_content_has_no_special_review(self):
        video = VideoMetadata(video_id="3", title="降压药怎么吃", description="医生讲解用药剂量")
        result = MetadataAnalyzer().analyze(video, AppConfig())
        self.assertEqual(result.risk.level, "low")
        self.assertFalse(any("核验" in note for note in result.engine_notes))
        self.assertTrue(any("输入文本" in note for note in result.engine_notes))


class DecisionTests(unittest.TestCase):
    def _analysis(self, tags, risk="low"):
        return AnalysisResult(
            video_id="1",
            title="t",
            author="a",
            hashtags=[],
            tags=[TagHit(name=name, confidence=conf) for name, conf in tags],
            risk=RiskAssessment(level=risk, reason="r"),
        )

    def test_positive_match_gives_like(self):
        decision = decide(
            self._analysis([("健康科普", 0.9), ("慢性病知识", 0.8)]), AppConfig()
        )
        self.assertEqual(decision.action, "like")
        self.assertIn("健康科普", decision.matched_positive)
        self.assertGreater(decision.score, 0)

    def test_negative_match_gives_not_interested(self):
        decision = decide(
            self._analysis([("偏方治病", 0.95)]), AppConfig()
        )
        self.assertEqual(decision.action, "not_interested")
        self.assertIn("偏方治病", decision.matched_negative)

    def test_high_risk_tag_treated_like_others(self):
        decision = decide(
            self._analysis([("偏方治病", 0.95)], risk="high"), AppConfig()
        )
        self.assertEqual(decision.action, "not_interested")
        self.assertNotEqual(decision.action, "confirm_risk")

    def test_low_confidence_skips_before_matching(self):
        decision = decide(self._analysis([("健康科普", 0.4)]), AppConfig())
        self.assertEqual(decision.action, "skip")
        self.assertIn("低置信度", decision.reason)

    def test_low_confidence_takes_priority_over_blocked(self):
        config = AppConfig(blocked_tags=["园艺"])
        decision = decide(self._analysis([("园艺", 0.5)]), config)
        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.matched_blocked, [])

    def test_neutral_content_watches(self):
        decision = decide(self._analysis([("无关话题", 0.7)]), AppConfig())
        self.assertEqual(decision.action, "watch")

    def test_blocked_tag_forces_not_interested(self):
        config = AppConfig(blocked_tags=["园艺"])
        decision = decide(self._analysis([("园艺", 0.9)]), config)
        self.assertEqual(decision.action, "not_interested")
        self.assertIn("园艺", decision.matched_blocked)

    def test_blocked_category_matches_child_tag(self):
        config = AppConfig(blocked_tags=["健康科普"])
        decision = decide(self._analysis([("慢性病知识", 0.9)]), config)
        self.assertEqual(decision.action, "not_interested")
        self.assertIn("慢性病知识", decision.matched_blocked)


class LLMAnalyzerTests(unittest.TestCase):
    def test_parse_llm_content_strips_code_fence(self):
        data = parse_llm_content('```json\n{"tags":[{"name":"园艺","confidence":0.8}]}\n```')
        self.assertEqual(data["tags"][0]["name"], "园艺")

    def test_validate_rejects_illegal_tags_and_bad_confidence(self):
        tags, discarded = validate_tags_payload(
            {
                "tags": [
                    {"name": "健康科普", "confidence": 0.9},
                    {"name": "玄学", "confidence": 0.8},
                    {"name": "园艺", "confidence": 1.5},
                    {"name": "生活技巧", "confidence": "high"},
                    {"name": "#慢性病知识", "confidence": 0.7},
                ]
            }
        )
        names = {tag.name for tag in tags}
        self.assertEqual(names, {"健康科普", "慢性病知识"})
        self.assertEqual(len(discarded), 3)
        self.assertTrue(all(tag.source == "llm" for tag in tags))

    def test_llm_analyzer_shows_process_and_filters(self):
        analyzer = LLMTextAnalyzer("http://localhost:1/v1", "test-model", timeout=1)
        analyzer._post = lambda payload: {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "tags": [
                                    {"name": "园艺", "confidence": 0.88},
                                    {"name": "未知标签", "confidence": 0.9},
                                ]
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }
        video = VideoMetadata(
            video_id="1", title="阳台上种月季", description="园艺新手教程", hashtags=["园艺"]
        )
        result = analyzer.analyze(video, AppConfig())
        self.assertEqual([tag.name for tag in result.tags], ["园艺"])
        self.assertEqual(result.tags[0].confidence, 0.88)
        joined = "；".join(result.engine_notes)
        self.assertIn("输入文本", joined)
        self.assertIn("模型原始返回", joined)
        self.assertIn("未知标签", joined)

    def test_pipeline_prefers_llm_when_configured(self):
        config = AppConfig(ai_base_url="http://localhost:1/v1", ai_model="test-model")
        video = VideoMetadata(video_id="1", title="测试", description="测试", hashtags=[])
        original = LLMTextAnalyzer._post
        LLMTextAnalyzer._post = lambda self, payload: {
            "choices": [
                {
                    "message": {
                        "content": '{"tags":[{"name":"健康科普","confidence":0.91}]}'
                    }
                }
            ]
        }
        try:
            result = analyze_video(video, config)
        finally:
            LLMTextAnalyzer._post = original
        self.assertEqual([tag.name for tag in result.tags], ["健康科普"])
        self.assertEqual(result.tags[0].source, "llm")


class LLMRetryTests(unittest.TestCase):
    def _analyzer(self):
        return LLMTextAnalyzer(
            "http://localhost:1/v1", "test-model", timeout=1, max_retries=2, retry_delay=0
        )

    def test_retryable_error_then_success(self):
        analyzer = self._analyzer()
        calls = {"n": 0}

        def fake_post(payload):
            calls["n"] += 1
            if calls["n"] == 1:
                raise LLMError("大模型请求被限流（HTTP 429）", status=429, retryable=True)
            return {
                "choices": [
                    {"message": {"content": '{"tags":[{"name":"历史","confidence":0.9}]}'}}
                ]
            }

        analyzer._post = fake_post
        video = VideoMetadata(video_id="1", title="唐朝历史", description="", hashtags=[])
        result = analyzer.analyze(video, AppConfig())
        self.assertEqual([tag.name for tag in result.tags], ["历史"])
        self.assertEqual(calls["n"], 2)
        self.assertTrue(any("重试" in note for note in result.engine_notes))

    def test_non_json_output_retried(self):
        analyzer = self._analyzer()
        outputs = ["不是 JSON", '{"tags":[{"name":"园艺","confidence":0.85}]}']
        calls = {"n": 0}

        def fake_post(payload):
            content = outputs[calls["n"]]
            calls["n"] += 1
            return {"choices": [{"message": {"content": content}}]}

        analyzer._post = fake_post
        video = VideoMetadata(video_id="2", title="养花", description="", hashtags=[])
        result = analyzer.analyze(video, AppConfig())
        self.assertEqual([tag.name for tag in result.tags], ["园艺"])
        self.assertEqual(calls["n"], 2)

    def test_auth_error_not_retried(self):
        analyzer = self._analyzer()
        calls = {"n": 0}

        def fake_post(payload):
            calls["n"] += 1
            raise LLMError("大模型鉴权失败（HTTP 401）", status=401, retryable=False)

        analyzer._post = fake_post
        video = VideoMetadata(video_id="3", title="测试", description="", hashtags=[])
        with self.assertRaises(RuntimeError):
            analyzer.analyze(video, AppConfig())
        self.assertEqual(calls["n"], 1)


class EvaluationTests(unittest.TestCase):
    def test_metrics_with_fake_analyzer(self):
        samples = [
            {
                "id": "1",
                "title": "养花",
                "expected_tags": ["园艺"],
                "expected_action": "watch",
            },
            {
                "id": "2",
                "title": "历史",
                "expected_tags": ["历史"],
                "expected_action": "like",
            },
        ]

        def fake_analyzer(video, config):
            if video.video_id == "1":
                tags = [TagHit("园艺", 0.9), TagHit("健康科普", 0.4)]
            else:
                tags = [TagHit("无关话题", 0.8)]
            return AnalysisResult(
                video_id=video.video_id,
                title=video.title,
                author="",
                hashtags=[],
                tags=tags,
            )

        result = evaluate_samples(samples, AppConfig(), analyzer=fake_analyzer)
        metrics = result["tag_metrics"]
        self.assertEqual(metrics["samples"], 2)
        self.assertAlmostEqual(metrics["precision"], 0.5, places=3)
        self.assertAlmostEqual(metrics["recall"], 0.5, places=3)
        self.assertAlmostEqual(metrics["f1"], 0.5, places=3)
        self.assertAlmostEqual(metrics["exact_match_rate"], 0.5, places=3)
        self.assertEqual(result["action_metrics"]["samples"], 2)
        self.assertAlmostEqual(result["action_metrics"]["accuracy"], 0.5, places=3)
        self.assertEqual(result["rows"][0]["predicted_tags"], ["园艺"])


class DiscoveryTests(unittest.TestCase):
    def test_search_suggestions_from_positive_tags(self):
        config = AppConfig(positive_tags=["健康科普", "园艺"])
        suggestions = build_search_suggestions(config, limit=20)
        keywords = [item["keyword"] for item in suggestions]
        self.assertIn("健康科普", keywords)
        self.assertIn("慢性病知识", keywords)
        self.assertIn("园艺", keywords)
        self.assertEqual(len(keywords), len(set(keywords)))
        self.assertTrue(all(item["url"].startswith("https://www.douyin.com/search/") for item in suggestions))
        self.assertEqual(len(build_search_suggestions(config, limit=2)), 2)

    def test_official_guide_contains_blocked_keywords(self):
        config = AppConfig(positive_tags=["健康科普"], blocked_tags=["AI"])
        guide = build_official_guide(config)
        keys = [section["key"] for section in guide["sections"]]
        self.assertIn("assistant", keys)
        self.assertIn("block_keywords", keys)
        block_section = next(s for s in guide["sections"] if s["key"] == "block_keywords")
        self.assertIn("AI", block_section["keywords"])
        search_section = next(s for s in guide["sections"] if s["key"] == "search")
        self.assertTrue(search_section["keywords"])


class DashboardTests(_TempHome):
    def test_category_trend_dashboard_and_report(self):
        config = AppConfig(positive_tags=["园艺"], blocked_tags=["园艺"])
        a1 = AnalysisResult(
            video_id="1", title="健康", author="a", hashtags=[],
            tags=[TagHit("慢性病知识", 0.9)],
        )
        a2 = AnalysisResult(
            video_id="2", title="养花", author="b", hashtags=[],
            tags=[TagHit("园艺", 0.9), TagHit("健康科普", 0.8)],
        )
        save_analysis(VideoMetadata(video_id="1", title="健康"), a1, decide(a1, config))
        d2 = decide(a2, config)
        self.assertEqual(d2.action, "not_interested")
        save_analysis(VideoMetadata(video_id="2", title="养花"), a2, d2, min_confidence=0.6)

        categories = {item["category"]: item for item in category_distribution(7)}
        self.assertEqual(categories["健康科普"]["count"], 2)
        self.assertEqual(categories["兴趣娱乐"]["count"], 1)
        self.assertEqual(categories["健康科普"]["share"], 1.0)

        trend = daily_trend(3)
        self.assertEqual(len(trend), 3)
        self.assertEqual(trend[-1]["analyses"], 2)
        self.assertEqual(trend[-1]["blocked_hits"], 1)
        self.assertIn("avg_score", trend[-1])

        dashboard = dashboard_stats(7)
        self.assertIn("category_distribution", dashboard)
        self.assertEqual(dashboard["preference_summary"]["window_analyses"], 2)
        self.assertEqual(dashboard["blocked_effect"]["blocked_hits"], 1)

        report = build_report(config, days=7)
        self.assertEqual(report["period"]["days"], 7)
        self.assertTrue(report["highlights"])
        text = format_report_text(report)
        self.assertIn("清朗推荐周报", text)
        self.assertIn("下一步建议", text)


class PipelineTests(_TempHome):
    def test_pipeline_tags_only(self):
        video = VideoMetadata(
            video_id="1",
            title="养花小技巧",
            description="教你给多肉换盆 #园艺",
            hashtags=["园艺"],
        )
        result = analyze_video(video, AppConfig())
        self.assertIn("园艺", {tag.name for tag in result.tags})
        self.assertEqual(result.video_id, "1")

    def test_config_round_trip(self):
        config = AppConfig(positive_tags=["园艺"], negative_tags=["金融风险"])
        config_mod.save_config(config)
        loaded = config_mod.load_config()
        self.assertEqual(loaded.positive_tags, ["园艺"])
        self.assertEqual(loaded.negative_tags, ["金融风险"])


class StoreTests(_TempHome):
    def test_save_history_and_stats(self):
        video = VideoMetadata(video_id="1", title="养花", author="张叔")
        analysis = AnalysisResult(
            video_id="1",
            title="养花",
            author="张叔",
            hashtags=["园艺"],
            tags=[TagHit("园艺", 0.9), TagHit("健康科普", 0.8)],
        )
        decision = decide(analysis, AppConfig())
        record_id = save_analysis(video, analysis, decision)
        self.assertGreater(record_id, 0)
        rows = recent_analyses(5)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "养花")
        fb_id = record_feedback(record_id, "1", "like", True, "点赞成功")
        self.assertGreater(fb_id, 0)
        data = stats()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["feedback_count"], 1)
        self.assertEqual(data["feedback_actions"], {"like": 1})
        self.assertGreaterEqual(data["positive_hit_analyses"], 1)

        # 再次遇到同一标签，频率应累加并排在前面
        analysis2 = AnalysisResult(
            video_id="2",
            title="养花2",
            author="张叔",
            hashtags=["园艺"],
            tags=[TagHit("园艺", 0.9), TagHit("生活技巧", 0.8)],
        )
        save_analysis(
            VideoMetadata(video_id="2", title="养花2", author="张叔"),
            analysis2,
            decide(analysis2, AppConfig()),
        )
        ranking = tag_ranking(10)
        self.assertEqual(ranking[0]["name"], "园艺")
        self.assertEqual(ranking[0]["count"], 2)
        self.assertEqual({row["name"] for row in ranking}, {"园艺", "健康科普", "生活技巧"})

    def test_low_confidence_filtered_and_blocked_effect(self):
        video = VideoMetadata(video_id="9", title="测试", author="作者")
        analysis = AnalysisResult(
            video_id="9",
            title="测试",
            author="作者",
            hashtags=[],
            tags=[TagHit("园艺", 0.9), TagHit("健康科普", 0.4)],
        )
        decision = decide(analysis, AppConfig(blocked_tags=["园艺"]))
        self.assertEqual(decision.action, "not_interested")
        saved_id = save_analysis(video, analysis, decision, min_confidence=0.6)
        ranking = tag_ranking(10)
        self.assertEqual([row["name"] for row in ranking], ["园艺"])

        self.assertEqual(feedback_count_today(), 0)
        record_feedback(saved_id, "9", "not_interested", True, "已点击「不感兴趣」")
        self.assertEqual(feedback_count_today(), 1)

        effect = blocked_effect_stats(7)
        self.assertEqual(effect["blocked_hits"], 1)
        self.assertEqual(effect["blocked_by_tag"], {"园艺": 1})
        self.assertEqual(effect["not_interested_feedback"], 1)

        self.assertEqual(clear_history(), 1)
        self.assertEqual(recent_analyses(5), [])
        self.assertEqual(tag_ranking(10), [])
        self.assertEqual(feedback_count_today(), 0)


class PreferenceDwellTests(unittest.TestCase):
    def test_dwell_varies_by_tag_preference(self):
        from qinglang.autopilot import _preference_dwell

        like_values = [_preference_dwell(5.0, "like", 10.0, 0.2) for _ in range(30)]
        watch_values = [_preference_dwell(5.0, "watch", 0.0, 0.2) for _ in range(30)]
        dislike_values = [
            _preference_dwell(5.0, "not_interested", -15.0, 0.2) for _ in range(30)
        ]
        self.assertGreater(min(like_values), max(dislike_values))
        self.assertGreater(min(watch_values), max(dislike_values))
        self.assertLessEqual(max(dislike_values), 2.0)
        self.assertGreater(len(set(like_values)), 1)
        self.assertGreater(len(set(watch_values)), 1)
        self.assertEqual(_preference_dwell(0.0, "like", 10.0, 0.2), 0.0)


if __name__ == "__main__":
    unittest.main()
