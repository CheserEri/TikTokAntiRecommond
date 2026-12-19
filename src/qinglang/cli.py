"""命令行入口：login / probe / prefs / tags / history / stats。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from typing import Any

from . import config as config_mod
from .adapters.douyin import ensure_douyin_page, page_diagnostics, probe_current_video
from .autopilot import run_auto_cycle
from .browser.cdp import BrowserSession, browser_available, launch_detached
from .decision import decide
from .discovery import build_official_guide, build_search_suggestions
from .evaluation import evaluate_samples, load_samples
from .pipeline import analyze_video
from .reporting import build_report, format_report_text
from .store import (
    clear_history,
    dashboard_stats,
    recent_analyses,
    save_analysis,
    tag_ranking,
)
from .tags import NEGATIVE_LIBRARY, POSITIVE_LIBRARY, tag_matches

DEFAULT_DEBUG_PORT = 9222


def _split_tags(raw: str) -> list[str]:
    parts = []
    for chunk in raw.replace("，", ",").split(","):
        text = chunk.strip()
        if text:
            parts.append(text)
    return parts


def _write_utf8_line(text: str, stream: Any) -> None:
    """总是以 UTF-8 输出，避免 Windows 打包后子进程管道出现编码不一致。"""
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        buffer.write((text + "\n").encode("utf-8"))
        buffer.flush()
    else:
        print(text, file=stream, flush=True)


def _print_json(data: Any) -> None:
    _write_utf8_line(json.dumps(data, ensure_ascii=False, indent=2), sys.stdout)


def _cmd_login(args: argparse.Namespace) -> int:
    if not browser_available():
        print("未找到 Edge / Chrome，请先安装 Microsoft Edge。", file=sys.stderr)
        return 1
    result = launch_detached(
        config_mod.profile_dir(),
        "https://www.douyin.com/",
        port=args.port,
    )
    if result == "already_running":
        print(f"登录浏览器已在运行（调试端口 {args.port}）。")
    else:
        print(f"已打开用于登录的独立浏览器（profile：{config_mod.profile_dir()}）。")
    print("请在该窗口中扫码登录抖音网页版；登录完成后保持窗口打开，")
    print("另开终端运行：python -m qinglang probe")
    return 0


def _cmd_probe(args: argparse.Namespace) -> int:
    if not browser_available():
        print("未找到 Edge / Chrome，请先安装 Microsoft Edge。", file=sys.stderr)
        return 1
    config = config_mod.load_config()
    session = BrowserSession(
        config_mod.profile_dir(),
        headless=not args.show,
        port=args.port,
        timeout=35.0,
    )
    diag: dict[str, Any] = {}
    try:
        session.start()
        url = args.url or "https://www.douyin.com/"
        ensure_douyin_page(session, url=url, wait_video=True, timeout=30.0)
        metadata, notes = probe_current_video(
            session,
            fetch_detail=not args.no_detail,
            logger=lambda level, message: print(f"[{level}] {message}", file=sys.stderr),
        )
        diag = page_diagnostics(session)
    except Exception as exc:
        message = f"识别失败：{exc}"
        if args.json:
            print(message, file=sys.stderr)
            _print_json({"error": message})
        else:
            print(message, file=sys.stderr)
        return 1
    finally:
        try:
            session.close()
        except Exception:
            pass

    if not metadata.video_id and not metadata.title and not metadata.description:
        if args.json:
            if "验证码" in str(diag.get("title") or ""):
                print(
                    "抖音返回了验证码中间页：请先打开登录浏览器并完成登录/验证码，"
                    "保持窗口处于推荐流后再识别。",
                    file=sys.stderr,
                )
            else:
                print(
                    "未能识别当前播放的视频：请确认已登录抖音网页版，"
                    "且页面处于推荐流并加载出视频。",
                    file=sys.stderr,
                )
            _print_json({"metadata": metadata.to_dict(), "notes": notes, "page": diag})
            return 1
        print("未能识别当前播放的视频。")
        if "验证码" in str(diag.get("title") or ""):
            print("抖音返回了验证码中间页：请先运行 `python -m qinglang login`，")
            print("在弹出的有界面窗口里完成登录/验证码，保持窗口打开后再运行 probe。")
        else:
            print("请确认：")
            print("  1. 已运行 `python -m qinglang login` 并完成抖音网页版登录；")
            print("  2. 抖音页面处于推荐流/视频播放页，且视频正在加载。")
        _print_json({"metadata": metadata.to_dict(), "notes": notes, "page": diag})
        return 1

    analysis = analyze_video(metadata, config)
    analysis.engine_notes.extend(notes)
    decision = decide(analysis, config)

    record_id = None
    if not args.no_save:
        record_id = save_analysis(
            metadata, analysis, decision, min_confidence=config.min_confidence
        )

    if args.json:
        _print_json(
            {
                "record_id": record_id,
                "metadata": metadata.to_dict(),
                "analysis": analysis.to_dict(),
                "decision": decision.to_dict(),
                "notes": notes,
            }
        )
        return 0

    print(f"视频标题：{analysis.title or '（未获取到）'}")
    print(f"作者：{analysis.author or '（未获取到）'}")
    print(f"作品 ID：{analysis.video_id or '（未识别）'}")
    print(f"公开话题：{'、'.join('#' + t for t in analysis.hashtags) or '（无）'}")
    print(f"视频状态：{'播放中' if metadata.is_playing else '未播放/暂停'}")
    tags_text = "、".join(
        f"{tag.name}({tag.confidence:.2f},{tag.source})" for tag in analysis.tags
    )
    print(f"内容标签：{tags_text or '（无）'}")
    print(f"风险判断：{analysis.risk.level} - {analysis.risk.reason}")
    print(f"处理建议：{decision.action}（综合分 {decision.score}）- {decision.reason}")
    if analysis.engine_notes:
        print("分析过程：")
        for note in analysis.engine_notes:
            print(f"  - {note}")
    if record_id is not None:
        print(f"已保存到本地历史（记录 #{record_id}）")
    return 0


def _cmd_auto(args: argparse.Namespace) -> int:
    if not browser_available():
        print("未找到 Edge / Chrome，请先安装 Microsoft Edge。", file=sys.stderr)
        return 1
    config = config_mod.load_config()
    session = BrowserSession(
        config_mod.profile_dir(),
        headless=not args.show,
        port=args.port,
        timeout=35.0,
    )
    # JSON 模式下只把进度日志写到 stderr，stdout 保持纯 JSON 供桌面端解析。
    def log(message: str) -> None:
        if args.json:
            _write_utf8_line(message, sys.stderr)
        else:
            print(message, flush=True)

    def progress(event: dict) -> None:
        if args.json:
            _write_utf8_line(
                "@@PROGRESS@@ " + json.dumps(event, ensure_ascii=False),
                sys.stderr,
            )
    if not 1 <= int(args.max_videos) <= 20:
        message = "视频数量必须在 1~20 之间"
        print(message, file=sys.stderr)
        if args.json:
            _print_json({"error": message})
        return 1
    if not 0 <= float(args.dwell) <= 120:
        message = "每条观看秒数必须在 0~120 之间"
        print(message, file=sys.stderr)
        if args.json:
            _print_json({"error": message})
        return 1
    mode = (
        "真实执行（正向内容延长观看，命中屏蔽/反向点不感兴趣，默认不点赞）"
        if args.execute
        else "演练模式（只识别与建议，不操作账号）"
    )
    log(f"自动浏览：{mode}")
    log(
        f"视频数上限：{args.max_videos}，观看基准：{args.dwell:.1f}s（按标签偏好随机浮动），"
        f"每日互动上限：{args.daily_actions if args.daily_actions is not None else config.daily_action_limit}"
    )
    try:
        session.start()
        ensure_douyin_page(
            session, url="https://www.douyin.com/", wait_video=True, timeout=25.0
        )
        records = run_auto_cycle(
            session,
            config,
            max_videos=args.max_videos,
            dwell=args.dwell,
            execute=args.execute,
            allow_like=bool(args.allow_like),
            allow_dislike=not args.no_dislike,
            no_scroll=args.no_scroll,
            max_actions=args.max_actions,
            daily_action_limit=(
                args.daily_actions
                if args.daily_actions is not None
                else config.daily_action_limit
            ),
            dwell_jitter=args.jitter if args.jitter is not None else config.dwell_jitter,
            logger=log,
            progress=progress,
        )
    except Exception as exc:
        message = f"自动浏览失败：{exc}"
        print(message, file=sys.stderr)
        if args.json:
            _print_json({"error": message})
        return 1
    finally:
        try:
            session.close()
        except Exception:
            pass

    actions = Counter(str(item["decision"].get("action")) for item in records)
    executed = sum(1 for item in records if item["execution"].get("executed"))
    succeeded = sum(
        1
        for item in records
        if item["execution"].get("executed") and item["execution"].get("ok")
    )
    log(
        f"本轮完成：识别 {len(records)} 条，建议分布 {dict(actions)}，"
        f"实际执行 {executed} 次，确认成功 {succeeded} 次"
    )
    if records and not args.json:
        print("标签频率排行（累计）：")
        _print_ranking(config, limit=10)
        print('如需屏蔽某个标签：python -m qinglang block add "标签名"')
    if args.json:
        _print_json(records)
    return 0


def _cmd_ai(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    action = args.ai_action
    if action == "set":
        if args.base_url is not None:
            config.ai_base_url = args.base_url.strip()
        if args.model is not None:
            config.ai_model = args.model.strip()
        if args.api_key is not None:
            config.ai_api_key = args.api_key.strip()
        if args.timeout is not None:
            config.ai_timeout = float(args.timeout)
        if args.max_retries is not None:
            config.ai_max_retries = int(args.max_retries)
        if args.retry_delay is not None:
            config.ai_retry_delay = float(args.retry_delay)
        if args.min_confidence is not None:
            config.min_confidence = float(args.min_confidence)
        config_mod.save_config(config)
        if not args.json:
            print("大模型配置已更新。")
    elif action == "clear":
        config.ai_base_url = ""
        config.ai_model = ""
        config.ai_api_key = ""
        config_mod.save_config(config)
        if not args.json:
            print("已清空大模型配置，后续将回退到标签规则匹配。")

    if args.json:
        _print_json(
            {
                "ai_base_url": config.ai_base_url,
                "ai_model": config.ai_model,
                "ai_api_key_configured": bool(config.ai_api_key),
                "ai_timeout": config.ai_timeout,
                "ai_max_retries": config.ai_max_retries,
                "ai_retry_delay": config.ai_retry_delay,
                "min_confidence": config.min_confidence,
            }
        )
        return 0
    print(f"接口地址：{config.ai_base_url or '（未配置）'}")
    print(f"模型：{config.ai_model or '（未配置）'}")
    print(f"API Key：{'已配置' if config.ai_api_key else '未配置'}")
    print(f"超时：{config.ai_timeout}s，重试：{config.ai_max_retries} 次，间隔基数：{config.ai_retry_delay}s")
    print(f"低置信度阈值：{config.min_confidence}")
    return 0


def _print_ranking(config: config_mod.AppConfig, limit: int = 10, header: str = "") -> None:
    rows = tag_ranking(limit)
    if not rows:
        print("暂无标签频率记录。")
        return
    if header:
        print(header)
    blocked = set(config.blocked_tags)
    for index, row in enumerate(rows, 1):
        mark = " [已屏蔽]" if tag_matches(row["name"], blocked) else ""
        print(f"  {index:>2}. {row['name']}  {row['count']} 次{mark}")


def _cmd_eval(args: argparse.Namespace) -> int:
    try:
        samples = load_samples(args.file)
    except Exception as exc:
        print(f"读取评测样本失败：{exc}", file=sys.stderr)
        return 1
    if args.limit and args.limit > 0:
        samples = samples[: args.limit]
    config = config_mod.load_config()
    result = evaluate_samples(samples, config)
    if args.json:
        _print_json(result)
        return 0

    tags = result["tag_metrics"]
    actions = result["action_metrics"]
    print(
        f"评测模型：{result['model']}；样本 {result['total']} 条；"
        f"错误 {result['errors']} 条；低置信度跳过 {result['skipped']} 条"
    )
    print(
        f"标签指标：精确率 {tags['precision']:.2%}，召回率 {tags['recall']:.2%}，"
        f"F1 {tags['f1']:.2%}，集合完全匹配 {tags['exact_match_rate']:.2%}"
        f"（{tags['samples']} 条）"
    )
    if actions["samples"]:
        print(f"动作一致率：{actions['accuracy']:.2%}（{actions['samples']} 条有期望动作）")
    print(f"平均耗时：{result['avg_latency_ms']:.0f} ms")
    if args.verbose:
        for row in result["rows"]:
            print(f"- [{row['id']}] {row['title']}")
            print(
                f"    期望标签={row['expected_tags']} 预测标签={row['predicted_tags']} "
                f"动作={row['expected_action'] or '-'}->{row['decision_action']}"
            )
            if row["error"]:
                print(f"    错误：{row['error']}")
            for note in row["process"][:2]:
                print(f"    过程：{note}")
    return 0


def _cmd_rank(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    rows = tag_ranking(args.limit)
    blocked = set(config.blocked_tags)
    for row in rows:
        row["blocked"] = tag_matches(row["name"], blocked)
    if args.json:
        _print_json(rows)
        return 0
    _print_ranking(config, limit=args.limit, header="标签频率排行（遇到次数越多排名越高）：")
    if rows:
        candidates = [
            row["name"] for row in rows if not row["blocked"] and row["count"] >= 2
        ][:8]
        if candidates:
            print(
                "候选屏蔽标签（出现≥2次且未屏蔽）："
                + "、".join(candidates)
            )
        print('屏蔽某标签：python -m qinglang block add "标签名"')
        print('取消屏蔽：  python -m qinglang block remove "标签名"')
    return 0


def _cmd_block(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    action = args.block_action
    names: list[str] = []
    for raw in getattr(args, "tags", None) or []:
        names.extend(_split_tags(raw))
    if action == "add":
        if not names:
            print("请提供要屏蔽的标签名。", file=sys.stderr)
            return 1
        for name in names:
            if name not in config.blocked_tags:
                config.blocked_tags.append(name)
        config_mod.save_config(config)
        if not args.json:
            print(f"已屏蔽标签：{', '.join(names)}")
    elif action == "remove":
        if not names:
            print("请提供要取消屏蔽的标签名。", file=sys.stderr)
            return 1
        config.blocked_tags = [t for t in config.blocked_tags if t not in names]
        config_mod.save_config(config)
        if not args.json:
            print(f"已取消屏蔽：{', '.join(names)}")
    elif action == "clear":
        config.blocked_tags = []
        config_mod.save_config(config)
        if not args.json:
            print("已清空屏蔽标签。")
    if args.json:
        _print_json({"blocked_tags": config.blocked_tags})
        return 0
    print(f"当前已屏蔽标签：{', '.join(config.blocked_tags) or '（空）'}")
    return 0


def _cmd_prefs(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    if args.prefs_action == "set":
        if args.positive is not None:
            config.positive_tags = _split_tags(args.positive)
        if args.negative is not None:
            config.negative_tags = _split_tags(args.negative)
        config_mod.save_config(config)
        if not getattr(args, "json", False):
            print("偏好已更新。")
    elif args.prefs_action == "reset":
        config = config_mod.AppConfig()
        config_mod.save_config(config)
        if not getattr(args, "json", False):
            print("偏好已重置为默认值。")
    if getattr(args, "json", False):
        _print_json(
            {
                "positive_tags": config.positive_tags,
                "negative_tags": config.negative_tags,
                "blocked_tags": config.blocked_tags,
                "min_confidence": config.min_confidence,
            }
        )
        return 0
    print(f"正向标签：{', '.join(config.positive_tags) or '（空）'}")
    print(f"反向标签：{', '.join(config.negative_tags) or '（空）'}")
    print(f"已屏蔽标签：{', '.join(config.blocked_tags) or '（空）'}")
    print(f"低置信度阈值：{config.min_confidence}")
    return 0


def _cmd_tags(args: argparse.Namespace) -> int:
    if getattr(args, "json", False):
        _print_json(
            {
                "positive": POSITIVE_LIBRARY,
                "negative": NEGATIVE_LIBRARY,
            }
        )
        return 0
    print("正向倾向标签：")
    for category, children in POSITIVE_LIBRARY.items():
        print(f"  {category}：{'、'.join(children)}")
    print("反向倾向标签：")
    for category, children in NEGATIVE_LIBRARY.items():
        print(f"  {category}：{'、'.join(children)}")
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    if getattr(args, "clear", False):
        if not getattr(args, "yes", False):
            print("确认删除全部历史记录请加 --yes。", file=sys.stderr)
            return 1
        deleted = clear_history()
        if getattr(args, "json", False):
            _print_json({"deleted_analyses": deleted})
            return 0
        print(f"已删除全部历史记录（分析 {deleted} 条、反馈与标签频率同步清空）。")
        return 0
    rows = recent_analyses(args.limit)
    if args.json:
        _print_json(rows)
        return 0
    if not rows:
        print("暂无分析历史。")
        return 0
    for row in rows:
        tags = "、".join(tag.get("name", "") for tag in row["tags"][:6])
        action = row["decision"].get("action", "-")
        print(
            f"#{row['id']} {row['created_at']} [{action}] "
            f"{row['title'] or '（无标题）'} | {row['author']} | {tags}"
        )
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    days = getattr(args, "days", 7)
    data = dashboard_stats(days)
    if args.json:
        _print_json(data)
        return 0
    print(f"视频总分析数量：{data['total']}")
    print(f"正向标签命中次数：{data['positive_hit_analyses']}")
    print(f"反向标签命中次数：{data['negative_hit_analyses']}")
    print(f"高风险内容数量：{data['high_risk']}")
    print(f"已执行反馈次数：{data['feedback_count']}")
    print(f"处理建议分布：{json.dumps(data['actions'], ensure_ascii=False)}")
    if data["top_tags"]:
        top = "、".join(f"{name}×{count}" for name, count in data["top_tags"])
        print(f"高频标签：{top}")
    summary = data["preference_summary"]
    print(
        f"近{data['window_days']}天偏好匹配：分析 {summary['window_analyses']} 条，"
        f"正向命中率 {summary['positive_match_rate']:.0%}，"
        f"反向命中率 {summary['negative_match_rate']:.0%}，平均分 {summary['avg_score']:.2f}"
    )
    if data["category_distribution"]:
        share = "、".join(
            f"{item['category']} {item['share']:.0%}"
            for item in data["category_distribution"][:8]
        )
        print(f"分类占比：{share}")
    effect = data["blocked_effect"]
    print(
        f"近{effect['days']}天屏蔽命中：{effect['blocked_hits']} 次，"
        f"不感兴趣反馈：{effect['not_interested_feedback']} 次"
    )
    if effect["blocked_by_tag"]:
        detail = "、".join(
            f"{name}×{count}" for name, count in effect["blocked_by_tag"].items()
        )
        print(f"屏蔽标签命中分布：{detail}")
    print(f"近{data['window_days']}天趋势：")
    for day in data["daily_trend"]:
        print(
            f"  {day['date']}：分析 {day['analyses']}，正向 {day['positive_hits']}，"
            f"反向 {day['negative_hits']}，屏蔽 {day['blocked_hits']}，"
            f"反馈 {day['feedback_count']}，平均分 {day['avg_score']:.2f}"
        )
    return 0


def _cmd_suggest(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    suggestions = build_search_suggestions(config, limit=args.limit)
    if args.json:
        _print_json(suggestions)
        return 0
    if not suggestions:
        print("暂未设置正向标签，可先用 prefs set --positive 配置。")
        return 0
    print("优质内容搜索建议（来自正向标签）：")
    for index, item in enumerate(suggestions, 1):
        print(f"{index:>2}. {item['keyword']}  [{item['reason']}]")
        print(f"    {item['url']}")
    return 0


def _cmd_guide(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    guide = build_official_guide(config)
    if args.json:
        _print_json(guide)
        return 0
    print(f"说明：{guide['disclaimer']}")
    print("")
    for section in guide["sections"]:
        print(f"【{section['title']}】")
        print(f"入口：{section['entry']}")
        for step in section["steps"]:
            print(f"  - {step}")
        keywords = section.get("keywords") or []
        if keywords:
            print(f"关键词：{', '.join(keywords)}")
        print("")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    config = config_mod.load_config()
    report = build_report(config, days=args.days)
    if args.json:
        _print_json(report)
        return 0
    print(format_report_text(report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qinglang", description="清朗推荐 - 抖音推荐内容识别原型"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="打开独立登录浏览器，扫码登录抖音网页版")
    login.add_argument("--port", type=int, default=DEFAULT_DEBUG_PORT)
    login.set_defaults(func=_cmd_login)

    probe = sub.add_parser("probe", help="识别当前正在播放的抖音视频并输出建议")
    probe.add_argument("--url", default="", help="可选：指定视频/页面地址而不是打开推荐首页")
    probe.add_argument("--port", type=int, default=DEFAULT_DEBUG_PORT)
    probe.add_argument("--show", action="store_true", help="以有界面方式启动（无已登录窗口时）")
    probe.add_argument("--no-detail", action="store_true", help="不调用详情接口，仅用页面 DOM")
    probe.add_argument("--no-save", action="store_true", help="不写入本地历史")
    probe.add_argument("--json", action="store_true", help="以 JSON 输出")
    probe.set_defaults(func=_cmd_probe)

    auto = sub.add_parser("auto", help="按偏好自动刷视频并执行反馈")
    auto.add_argument("--max-videos", type=int, default=5, help="本轮最多处理多少条视频")
    auto.add_argument(
        "--dwell",
        type=float,
        default=5.0,
        help="观看基准秒数，实际按标签偏好随机浮动（喜爱更长、反感更短）",
    )
    auto.add_argument("--execute", action="store_true", help="真正执行观看时长/不感兴趣；默认只演练")
    auto.add_argument(
        "--allow-like",
        action="store_true",
        help="允许对强正向视频自动点赞（默认不点赞，只通过延长观看提升推荐）",
    )
    auto.add_argument("--no-dislike", action="store_true", help="不自动点不感兴趣")
    auto.add_argument("--no-scroll", action="store_true", help="只处理当前视频，不翻页")
    auto.add_argument("--max-actions", type=int, default=10, help="单轮最多实际执行多少次互动")
    auto.add_argument("--daily-actions", type=int, default=None, help="每日互动上限（默认读取配置）")
    auto.add_argument("--jitter", type=float, default=None, help="观看时长随机抖动比例（默认 0.25）")
    auto.add_argument("--show", action="store_true", help="无已登录窗口时以有界面方式启动")
    auto.add_argument("--port", type=int, default=DEFAULT_DEBUG_PORT)
    auto.add_argument("--json", action="store_true", help="输出 JSON 明细")
    auto.set_defaults(func=_cmd_auto)

    prefs = sub.add_parser("prefs", help="查看或设置内容偏好标签")
    prefs_sub = prefs.add_subparsers(dest="prefs_action", required=True)
    show = prefs_sub.add_parser("show", help="查看当前偏好")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=_cmd_prefs)
    set_cmd = prefs_sub.add_parser("set", help="设置正向/反向标签（逗号分隔）")
    set_cmd.add_argument("--positive", default=None)
    set_cmd.add_argument("--negative", default=None)
    set_cmd.add_argument("--json", action="store_true")
    set_cmd.set_defaults(func=_cmd_prefs)
    reset = prefs_sub.add_parser("reset", help="重置为默认偏好")
    reset.add_argument("--json", action="store_true")
    reset.set_defaults(func=_cmd_prefs)

    tags = sub.add_parser("tags", help="查看初始标签体系")
    tags.add_argument("--json", action="store_true")
    tags.set_defaults(func=_cmd_tags)

    ai = sub.add_parser("ai", help="配置大模型文本话题识别（OpenAI 兼容接口）")
    ai_sub = ai.add_subparsers(dest="ai_action", required=True)
    ai_show = ai_sub.add_parser("show", help="查看大模型配置")
    ai_show.add_argument("--json", action="store_true")
    ai_show.set_defaults(func=_cmd_ai)
    ai_set = ai_sub.add_parser("set", help="设置接口地址、模型与低置信度阈值")
    ai_set.add_argument("--base-url", default=None, help="如 http://127.0.0.1:11434/v1 或 https://api.openai.com/v1")
    ai_set.add_argument("--model", default=None)
    ai_set.add_argument("--api-key", default=None)
    ai_set.add_argument("--timeout", type=float, default=None)
    ai_set.add_argument("--max-retries", type=int, default=None, help="限流/超时/非 JSON 时最多重试次数")
    ai_set.add_argument("--retry-delay", type=float, default=None, help="重试间隔基数（秒）")
    ai_set.add_argument("--min-confidence", type=float, default=None)
    ai_set.add_argument("--json", action="store_true")
    ai_set.set_defaults(func=_cmd_ai)
    ai_clear = ai_sub.add_parser("clear", help="清空大模型配置")
    ai_clear.add_argument("--json", action="store_true")
    ai_clear.set_defaults(func=_cmd_ai)

    suggest = sub.add_parser("suggest", help="根据正向标签生成优质内容搜索关键词")
    suggest.add_argument("--limit", type=int, default=20)
    suggest.add_argument("--json", action="store_true")
    suggest.set_defaults(func=_cmd_suggest)

    guide = sub.add_parser("guide", help="查看抖音官方推荐偏好管理引导")
    guide.add_argument("--json", action="store_true")
    guide.set_defaults(func=_cmd_guide)

    report = sub.add_parser("report", help="生成效果周报")
    report.add_argument("--days", type=int, default=7)
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=_cmd_report)

    eval_cmd = sub.add_parser("eval", help="用带标注样本评估标签识别与动作一致率")
    eval_cmd.add_argument("--file", default="samples/eval_samples.json", help="评测样本 JSON 文件")
    eval_cmd.add_argument("--limit", type=int, default=0, help="只评测前 N 条（0 表示全部）")
    eval_cmd.add_argument("--json", action="store_true")
    eval_cmd.add_argument("--verbose", action="store_true")
    eval_cmd.set_defaults(func=_cmd_eval)

    rank = sub.add_parser("rank", help="查看刷视频过程中遇到的标签频率排行")
    rank.add_argument("--limit", type=int, default=20)
    rank.add_argument("--json", action="store_true")
    rank.set_defaults(func=_cmd_rank)

    block = sub.add_parser("block", help="屏蔽/取消屏蔽标签，命中后持续反馈不感兴趣")
    block_sub = block.add_subparsers(dest="block_action", required=True)
    for name, help_text in (
        ("add", "屏蔽标签（可多个，逗号或空格分隔）"),
        ("remove", "取消屏蔽标签"),
    ):
        item = block_sub.add_parser(name, help=help_text)
        item.add_argument("tags", nargs="+")
        item.add_argument("--json", action="store_true")
        item.set_defaults(func=_cmd_block)
    list_cmd = block_sub.add_parser("list", help="查看已屏蔽标签")
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.set_defaults(func=_cmd_block)
    clear_cmd = block_sub.add_parser("clear", help="清空所有屏蔽标签")
    clear_cmd.add_argument("--json", action="store_true")
    clear_cmd.set_defaults(func=_cmd_block)

    history = sub.add_parser("history", help="查看或清空最近的分析记录")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--json", action="store_true")
    history.add_argument("--clear", action="store_true", help="删除全部历史记录")
    history.add_argument("--yes", action="store_true", help="确认删除历史记录")
    history.set_defaults(func=_cmd_history)

    stats_cmd = sub.add_parser("stats", help="查看效果看板统计")
    stats_cmd.add_argument("--days", type=int, default=7, help="趋势统计天数")
    stats_cmd.add_argument("--json", action="store_true")
    stats_cmd.set_defaults(func=_cmd_stats)
    return parser


def _force_utf8_stdio() -> None:
    """桌面端拉起子进程时强制 UTF-8，避免打包后中文文本出现乱码。"""
    if os.environ.get("QINGLANG_FORCE_UTF8") != "1":
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)
