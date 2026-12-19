"""本地 SQLite 持久化：保存每次分析的视频、标签、风险与决策。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import config as config_mod
from .models import AnalysisResult, Decision, VideoMetadata
from .tags import parent_category

_SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    video_id TEXT,
    title TEXT,
    author TEXT,
    tags_json TEXT,
    risk_level TEXT,
    risk_reason TEXT,
    decision_json TEXT,
    metadata_json TEXT
);
CREATE TABLE IF NOT EXISTS feedbacks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    analysis_id INTEGER,
    video_id TEXT,
    action TEXT,
    ok INTEGER,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS tag_frequency (
    name TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
"""


def _bump_tag_frequency(conn: sqlite3.Connection, names: list[str], now: str) -> None:
    for name in dict.fromkeys(item for item in names if item):
        conn.execute(
            "INSERT INTO tag_frequency (name, count, first_seen, last_seen)"
            " VALUES (?, 1, ?, ?)"
            " ON CONFLICT(name) DO UPDATE SET"
            " count = count + 1, last_seen = excluded.last_seen",
            (name, now, now),
        )


def _backfill_tag_frequency(conn: sqlite3.Connection) -> None:
    """旧数据库首次升级时，用历史分析记录补建标签频率。"""
    if conn.execute("SELECT COUNT(*) FROM tag_frequency").fetchone()[0]:
        return
    rows = conn.execute("SELECT tags_json FROM analyses").fetchall()
    if not rows:
        return
    counter: Counter[str] = Counter()
    for (tags_json,) in rows:
        names = {
            str(tag.get("name"))
            for tag in json.loads(tags_json or "[]")
            if isinstance(tag, dict) and tag.get("name")
        }
        counter.update(names)
    now = datetime.now().isoformat(timespec="seconds")
    for name, count in counter.items():
        conn.execute(
            "INSERT INTO tag_frequency (name, count, first_seen, last_seen)"
            " VALUES (?, ?, ?, ?)",
            (name, count, now, now),
        )
    conn.commit()


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db = path or config_mod.db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA)
    _backfill_tag_frequency(conn)
    return conn


def save_analysis(
    metadata: VideoMetadata,
    analysis: AnalysisResult,
    decision: Decision,
    min_confidence: float = 0.0,
    path: Path | None = None,
) -> int:
    conn = _connect(path)
    try:
        now = datetime.now().isoformat(timespec="seconds")
        cursor = conn.execute(
            "INSERT INTO analyses (created_at, video_id, title, author, tags_json,"
            " risk_level, risk_reason, decision_json, metadata_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                now,
                analysis.video_id,
                analysis.title,
                analysis.author,
                json.dumps(
                    [{"name": t.name, "confidence": t.confidence, "source": t.source} for t in analysis.tags],
                    ensure_ascii=False,
                ),
                analysis.risk.level,
                analysis.risk.reason,
                json.dumps(decision.to_dict(), ensure_ascii=False),
                json.dumps(metadata.to_dict(), ensure_ascii=False),
            ),
        )
        # 低置信度标签不进入频率排行，避免误导用户决定屏蔽
        counted = [tag.name for tag in analysis.tags if tag.confidence >= min_confidence]
        _bump_tag_frequency(conn, counted, now)
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def record_feedback(
    analysis_id: int | None,
    video_id: str,
    action: str,
    ok: bool,
    detail: str = "",
    path: Path | None = None,
) -> int:
    conn = _connect(path)
    try:
        cursor = conn.execute(
            "INSERT INTO feedbacks (created_at, analysis_id, video_id, action, ok, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                datetime.now().isoformat(timespec="seconds"),
                analysis_id,
                video_id,
                action,
                1 if ok else 0,
                detail,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def tag_ranking(limit: int = 20, path: Path | None = None) -> list[dict[str, Any]]:
    """按刷视频过程中遇到的次数倒序返回标签排行。"""
    conn = _connect(path)
    try:
        rows = conn.execute(
            "SELECT name, count, first_seen, last_seen FROM tag_frequency"
            " ORDER BY count DESC, name ASC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "name": row[0],
            "count": int(row[1]),
            "first_seen": row[2],
            "last_seen": row[3],
        }
        for row in rows
    ]


def feedback_count_today(path: Path | None = None) -> int:
    today = datetime.now().date().isoformat()
    conn = _connect(path)
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM feedbacks WHERE substr(created_at, 1, 10) = ?",
                (today,),
            ).fetchone()[0]
        )
    finally:
        conn.close()


def blocked_effect_stats(days: int = 7, path: Path | None = None) -> dict[str, Any]:
    """统计近期命中屏蔽标签的次数与不感兴趣反馈，用于观察屏蔽效果。"""
    since = (datetime.now() - timedelta(days=max(1, int(days)) - 1)).date().isoformat()
    conn = _connect(path)
    try:
        analyses = conn.execute(
            "SELECT created_at, decision_json FROM analyses"
            " WHERE substr(created_at, 1, 10) >= ?",
            (since,),
        ).fetchall()
        feedbacks = conn.execute(
            "SELECT created_at, action, ok FROM feedbacks"
            " WHERE substr(created_at, 1, 10) >= ?",
            (since,),
        ).fetchall()
    finally:
        conn.close()

    by_tag: Counter[str] = Counter()
    by_day: dict[str, dict[str, int]] = {}
    total_hits = 0
    for created_at, decision_json in analyses:
        decision = json.loads(decision_json or "{}")
        matched = decision.get("matched_blocked") or []
        day = str(created_at)[:10]
        bucket = by_day.setdefault(day, {"blocked_hits": 0, "not_interested_feedback": 0})
        if matched:
            total_hits += 1
            bucket["blocked_hits"] += 1
            for name in matched:
                by_tag[str(name)] += 1
    not_interested_feedback = 0
    for created_at, action, ok in feedbacks:
        if action == "not_interested":
            day = str(created_at)[:10]
            bucket = by_day.setdefault(day, {"blocked_hits": 0, "not_interested_feedback": 0})
            if ok:
                not_interested_feedback += 1
                bucket["not_interested_feedback"] += 1
    return {
        "days": max(1, int(days)),
        "blocked_hits": total_hits,
        "blocked_by_tag": dict(by_tag.most_common()),
        "not_interested_feedback": not_interested_feedback,
        "daily": [{"date": day, **counts} for day, counts in sorted(by_day.items())],
    }


def clear_history(path: Path | None = None) -> int:
    """删除所有历史分析、反馈与标签频率记录。"""
    conn = _connect(path)
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0])
        conn.execute("DELETE FROM analyses")
        conn.execute("DELETE FROM feedbacks")
        conn.execute("DELETE FROM tag_frequency")
        conn.commit()
        return total
    finally:
        conn.close()


def recent_analyses(limit: int = 10, path: Path | None = None) -> list[dict[str, Any]]:
    conn = _connect(path)
    try:
        rows = conn.execute(
            "SELECT id, created_at, video_id, title, author, tags_json, risk_level,"
            " risk_reason, decision_json FROM analyses ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    finally:
        conn.close()
    result = []
    for row in rows:
        result.append(
            {
                "id": row[0],
                "created_at": row[1],
                "video_id": row[2],
                "title": row[3],
                "author": row[4],
                "tags": json.loads(row[5] or "[]"),
                "risk_level": row[6],
                "risk_reason": row[7],
                "decision": json.loads(row[8] or "{}"),
            }
        )
    return result


def stats(path: Path | None = None) -> dict[str, Any]:
    conn = _connect(path)
    try:
        rows = conn.execute(
            "SELECT tags_json, risk_level, decision_json FROM analyses"
        ).fetchall()
        feedback_count = conn.execute(
            "SELECT COUNT(*) FROM feedbacks WHERE ok = 1"
        ).fetchone()[0]
        action_feedback = conn.execute(
            "SELECT action, COUNT(*) FROM feedbacks GROUP BY action"
        ).fetchall()
    finally:
        conn.close()
    total = len(rows)
    positive_hits = 0
    negative_hits = 0
    high_risk = 0
    tag_counter: Counter[str] = Counter()
    action_counter: Counter[str] = Counter()
    for tags_json, risk_level, decision_json in rows:
        decision = json.loads(decision_json or "{}")
        if decision.get("matched_positive"):
            positive_hits += 1
        if decision.get("matched_negative"):
            negative_hits += 1
        if risk_level == "high":
            high_risk += 1
        action_counter[str(decision.get("action") or "unknown")] += 1
        for tag in json.loads(tags_json or "[]"):
            if isinstance(tag, dict) and tag.get("name"):
                tag_counter[str(tag["name"])] += 1
    return {
        "total": total,
        "positive_hit_analyses": positive_hits,
        "negative_hit_analyses": negative_hits,
        "high_risk": high_risk,
        "actions": dict(action_counter),
        "feedback_count": int(feedback_count or 0),
        "feedback_actions": dict(action_feedback),
        "top_tags": tag_counter.most_common(10),
    }


def category_distribution(days: int = 0, path: Path | None = None) -> list[dict[str, Any]]:
    """各类内容占比：按一级分类统计出现过的分析条数（同一条分析内去重）。"""
    conn = _connect(path)
    try:
        if days > 0:
            since = (datetime.now() - timedelta(days=int(days) - 1)).date().isoformat()
            rows = conn.execute(
                "SELECT tags_json FROM analyses WHERE substr(created_at, 1, 10) >= ?",
                (since,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT tags_json FROM analyses").fetchall()
    finally:
        conn.close()

    total = len(rows)
    counts: Counter[str] = Counter()
    for (tags_json,) in rows:
        categories = {
            parent_category(str(tag["name"]))
            for tag in json.loads(tags_json or "[]")
            if isinstance(tag, dict) and tag.get("name")
        }
        counts.update(categories)
    return [
        {
            "category": category,
            "count": count,
            "share": round(count / total, 3) if total else 0.0,
        }
        for category, count in counts.most_common()
    ]


def daily_trend(days: int = 7, path: Path | None = None) -> list[dict[str, Any]]:
    """近 N 天按日聚合的分析、命中、风险、动作与反馈趋势。"""
    days = max(1, int(days))
    end = datetime.now().date()
    start = end - timedelta(days=days - 1)
    buckets: dict[str, dict[str, Any]] = {}
    for offset in range(days):
        date_text = (start + timedelta(days=offset)).isoformat()
        buckets[date_text] = {
            "date": date_text,
            "analyses": 0,
            "positive_hits": 0,
            "negative_hits": 0,
            "blocked_hits": 0,
            "high_risk": 0,
            "feedback_count": 0,
            "like": 0,
            "not_interested": 0,
            "watch": 0,
            "skip": 0,
            "score_sum": 0.0,
        }

    conn = _connect(path)
    try:
        analyses = conn.execute(
            "SELECT created_at, risk_level, decision_json FROM analyses"
            " WHERE substr(created_at, 1, 10) >= ?",
            (start.isoformat(),),
        ).fetchall()
        feedbacks = conn.execute(
            "SELECT created_at, ok FROM feedbacks WHERE substr(created_at, 1, 10) >= ?",
            (start.isoformat(),),
        ).fetchall()
    finally:
        conn.close()

    for created_at, risk_level, decision_json in analyses:
        day = str(created_at)[:10]
        bucket = buckets.get(day)
        if bucket is None:
            continue
        decision = json.loads(decision_json or "{}")
        bucket["analyses"] += 1
        if decision.get("matched_positive"):
            bucket["positive_hits"] += 1
        if decision.get("matched_negative"):
            bucket["negative_hits"] += 1
        if decision.get("matched_blocked"):
            bucket["blocked_hits"] += 1
        if risk_level == "high":
            bucket["high_risk"] += 1
        action = str(decision.get("action") or "")
        if action in ("like", "not_interested", "watch", "skip"):
            bucket[action] += 1
        try:
            bucket["score_sum"] += float(decision.get("score") or 0.0)
        except (TypeError, ValueError):
            pass

    for created_at, ok in feedbacks:
        day = str(created_at)[:10]
        bucket = buckets.get(day)
        if bucket is not None and ok:
            bucket["feedback_count"] += 1

    result = []
    for date_text in sorted(buckets):
        bucket = buckets[date_text]
        count = bucket["analyses"]
        bucket["avg_score"] = round(bucket.pop("score_sum") / count, 2) if count else 0.0
        result.append(bucket)
    return result


def dashboard_stats(days: int = 7, path: Path | None = None) -> dict[str, Any]:
    """效果看板数据：累计统计 + 时间窗口内分类占比、趋势、屏蔽效果。"""
    days = max(1, int(days))
    data = stats(path)
    trend = daily_trend(days, path)
    categories = category_distribution(days, path)
    effect = blocked_effect_stats(days, path)
    window_analyses = sum(item["analyses"] for item in trend)
    positive_hits = sum(item["positive_hits"] for item in trend)
    negative_hits = sum(item["negative_hits"] for item in trend)
    weighted_score = sum(item["avg_score"] * item["analyses"] for item in trend)
    data.update(
        {
            "window_days": days,
            "category_distribution": categories,
            "daily_trend": trend,
            "blocked_effect": effect,
            "preference_summary": {
                "window_analyses": window_analyses,
                "positive_match_rate": round(positive_hits / window_analyses, 3) if window_analyses else 0.0,
                "negative_match_rate": round(negative_hits / window_analyses, 3) if window_analyses else 0.0,
                "avg_score": round(weighted_score / window_analyses, 2) if window_analyses else 0.0,
            },
        }
    )
    return data
