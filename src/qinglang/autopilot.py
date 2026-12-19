"""按用户偏好自动浏览推荐流，并在用户显式开启时执行反馈。

执行策略（与决策引擎输出一致）：

- ``like``：高度符合正向偏好，默认通过延长观看时间提升推荐，不自动点赞；
- ``watch``：正常播放观看；
- ``not_interested``：短暂停留后点击「不感兴趣」；
- ``skip``：低置信度，不播放、不互动，直接划过。

默认 ``execute=False`` 为演练模式：只识别、打分并输出建议，不操作账号。
如确需自动点赞，可显式传入 ``allow_like=True``（命令行 ``--allow-like``）。
"""

from __future__ import annotations

import random
import time
from typing import Any, Callable

from .adapters.douyin import probe_current_video
from .browser.cdp import BrowserSession
from .config import AppConfig
from .decision import decide
from .models import VideoMetadata
from .pipeline import analyze_video
from .store import (
    feedback_count_today,
    record_feedback,
    save_analysis,
    tag_ranking,
)
from .tags import tag_matches

_LOGGER = Callable[[str], None]

_ACTIVE_VIDEO_JS = r"""
(() => {
  const active = document.querySelector('[data-e2e="feed-active-video"]');
  let v = active ? active.querySelector('video') : null;
  if (!v) {
    const vids = Array.from(document.querySelectorAll('video')).filter((el) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 200 && r.height > 200 && s.visibility !== 'hidden'
        && r.top < innerHeight && r.bottom > 0;
    }).sort((a, b) => {
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      return rb.width * rb.height - ra.width * ra.height;
    });
    v = vids[0] || null;
  }
  if (!v) return null;
  const r = v.getBoundingClientRect();
  return {
    x: r.x + r.width / 2,
    y: r.y + r.height / 2,
    paused: v.paused,
    ended: v.ended,
    currentTime: Number(v.currentTime || 0),
    duration: Number(v.duration || 0),
  };
})()
"""

_LIKE_BUTTON_JS = r"""
(() => {
  const found = [];
  for (const el of document.querySelectorAll('[data-e2e="video-player-digg"]')) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.top < 0 || r.bottom > innerHeight) continue;
    const cy = r.y + r.height / 2;
    found.push({
      state: el.getAttribute('data-e2e-state') || '',
      x: r.x + r.width / 2,
      y: cy,
      dist: Math.abs(cy - innerHeight / 2),
    });
  }
  found.sort((a, b) => a.dist - b.dist);
  return found[0] || null;
})()
"""

_MORE_BUTTON_JS = r"""
(() => {
  const found = [];
  for (const el of document.querySelectorAll('[data-e2e="video-play-more"]')) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.top < 0 || r.bottom > innerHeight) continue;
    const cy = r.y + r.height / 2;
    found.push({
      x: r.x + r.width / 2,
      y: cy,
      dist: Math.abs(cy - innerHeight / 2),
    });
  }
  found.sort((a, b) => a.dist - b.dist);
  return found[0] || null;
})()
"""

_NOT_INTERESTED_OPTION_JS = r"""
(() => {
  const found = [];
  for (const el of document.querySelectorAll('div,span,button,li,a')) {
    const own = Array.from(el.childNodes)
      .filter((node) => node.nodeType === 3)
      .map((node) => (node.textContent || '').trim())
      .join('')
      .trim();
    if (own !== '不感兴趣') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    found.push({x: r.x + r.width / 2, y: r.y + r.height / 2, area: r.width * r.height});
  }
  found.sort((a, b) => a.area - b.area);
  return found[0] || null;
})()
"""


def _video_key(meta: VideoMetadata) -> str:
    return meta.video_id or (meta.title[:60] if meta.title else "")


def _page_block_reason(session: BrowserSession) -> str:
    """检测验证码/风控拦截页，避免自动化在异常页面上乱点。"""
    try:
        title = str(session.evaluate("document.title") or "")
    except Exception:
        return ""
    if "验证码" in title or "captcha" in title.lower():
        return f"检测到验证码中间页（{title}）"
    return ""


def _preference_dwell(
    base: float, action: str, score: float, jitter: float
) -> float:
    """按标签决策随机生成观看秒数：喜爱更长、普通中等、反感更短。"""
    if base <= 0:
        return 0.0
    if action == "like":
        factor = random.uniform(1.6, 2.4)
    elif action == "not_interested":
        factor = random.uniform(0.15, 0.35)
    elif action == "skip":
        return round(random.uniform(0.3, 0.7), 1)
    else:  # watch
        if score >= 3.0:
            factor = random.uniform(1.1, 1.7)
        elif score < 0:
            factor = random.uniform(0.4, 0.8)
        else:
            factor = random.uniform(0.8, 1.3)
    seconds = base * factor
    ratio = max(0.0, min(0.9, float(jitter)))
    seconds *= random.uniform(1.0 - ratio, 1.0 + ratio)
    if action == "not_interested":
        seconds = min(seconds, 2.0)
    return round(max(0.3, seconds), 1)


def _ensure_playing(session: BrowserSession) -> bool:
    try:
        state = session.evaluate(_ACTIVE_VIDEO_JS)
        if not isinstance(state, dict):
            return False
        if state.get("paused"):
            session.click_at(state.get("x", 600), state.get("y", 400))
            time.sleep(0.7)
            state = session.evaluate(_ACTIVE_VIDEO_JS)
        return bool(isinstance(state, dict) and not state.get("paused"))
    except Exception:
        return False


def click_like(session: BrowserSession) -> dict[str, Any]:
    """点击当前视频的点赞按钮；已经点过则跳过。"""
    try:
        button = session.evaluate(_LIKE_BUTTON_JS)
        if not isinstance(button, dict):
            return {"executed": False, "ok": False, "detail": "未找到点赞按钮"}
        state = str(button.get("state") or "")
        if "digged" in state and "no-digged" not in state:
            return {"executed": False, "ok": True, "detail": "已经点过赞，跳过"}
        session.click_at(button["x"], button["y"])
        time.sleep(0.9)
        after = session.evaluate(_LIKE_BUTTON_JS)
        after_state = str((after or {}).get("state") or "") if isinstance(after, dict) else ""
        liked = "digged" in after_state and "no-digged" not in after_state
        return {
            "executed": True,
            "ok": liked,
            "detail": f"点赞成功（state={after_state}）" if liked else f"点击后未确认点赞（state={after_state}）",
        }
    except Exception as exc:
        return {"executed": False, "ok": False, "detail": f"点赞操作失败：{exc}"}


def click_not_interested(session: BrowserSession) -> dict[str, Any]:
    """打开「更多」菜单并点击「不感兴趣」。"""
    try:
        more = session.evaluate(_MORE_BUTTON_JS)
        if not isinstance(more, dict):
            return {"executed": False, "ok": False, "detail": "未找到更多按钮"}
        session.click_at(more["x"], more["y"])
        time.sleep(0.9)
        option = session.evaluate(_NOT_INTERESTED_OPTION_JS)
        if not isinstance(option, dict):
            session.press_key("Escape", "Escape", 27)
            return {"executed": False, "ok": False, "detail": "更多菜单中没有出现「不感兴趣」"}
        session.click_at(option["x"], option["y"])
        time.sleep(1.2)
        return {"executed": True, "ok": True, "detail": "已点击「不感兴趣」"}
    except Exception as exc:
        return {"executed": False, "ok": False, "detail": f"不感兴趣操作失败：{exc}"}


def _wait_for_new_video(
    session: BrowserSession, old_key: str, timeout: float = 5.0
) -> VideoMetadata | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.35)
        try:
            meta, _ = probe_current_video(session, fetch_detail=False)
        except Exception:
            return None
        key = _video_key(meta)
        if key and key != old_key:
            return meta
    return None


def scroll_next(session: BrowserSession, old_key: str) -> VideoMetadata | None:
    """切换下一条视频，返回切换后的元数据；失败返回 None。

    推荐流使用内部轮播容器，窗口失焦或后台时滚轮事件可能不生效甚至超时，
    因此先置前页面，再依次尝试方向键、合成滚动手势和鼠标滚轮。
    """
    try:
        session.bring_to_front()
        time.sleep(0.25)
    except Exception:
        pass

    try:
        session.press_key("ArrowDown", "ArrowDown", 40)
        meta = _wait_for_new_video(session, old_key, timeout=3.0)
        if meta is not None:
            return meta
    except Exception:
        pass

    try:
        session.scroll_gesture(600)
        meta = _wait_for_new_video(session, old_key, timeout=3.0)
        if meta is not None:
            return meta
    except Exception:
        pass

    try:
        session.wheel(900, timeout=4.0)
        meta = _wait_for_new_video(session, old_key, timeout=3.0)
        if meta is not None:
            return meta
        session.wheel(1200, timeout=4.0)
        return _wait_for_new_video(session, old_key, timeout=2.5)
    except Exception:
        return None


def run_auto_cycle(
    session: BrowserSession,
    config: AppConfig,
    *,
    max_videos: int = 5,
    dwell: float = 5.0,
    execute: bool = False,
    allow_like: bool = False,
    allow_dislike: bool = True,
    no_scroll: bool = False,
    max_actions: int = 10,
    daily_action_limit: int = 30,
    dwell_jitter: float = 0.25,
    logger: _LOGGER | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """跑一轮自动浏览与反馈，返回每条视频的处理记录。"""
    log = logger or (lambda message: print(message))
    emit_progress = progress or (lambda event: None)
    today_feedback = feedback_count_today() if execute else 0
    if execute and today_feedback >= daily_action_limit:
        log(f"今日互动已达每日上限 {daily_action_limit}，结束本轮")
        return []

    meta, notes = probe_current_video(session, fetch_detail=False)
    if not _video_key(meta):
        log(f"未能识别当前视频：{'；'.join(notes) or '页面没有可见视频'}")
        return []

    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    actions_done = 0
    index = 0
    stop_after_current = False
    emit_progress(
        {
            "stage": "starting",
            "index": 0,
            "total": max_videos,
            "title": "",
            "action": "",
            "score": 0,
            "dwell": 0,
            "execution": "",
        }
    )
    while index < max_videos:
        block_reason = _page_block_reason(session)
        if block_reason:
            log(f"页面异常，停止本轮：{block_reason}")
            break
        key = _video_key(meta)
        if not key:
            break
        if key in seen:
            if no_scroll:
                break
            next_meta = scroll_next(session, key)
            if next_meta is None:
                log("未能切换到下一条视频，结束本轮")
                break
            meta = next_meta
            continue
        seen.add(key)
        index += 1
        title_line = meta.title.replace("\n", " ").strip()[:44] or "（无标题）"
        emit_progress(
            {
                "stage": "analyzing",
                "index": index,
                "total": max_videos,
                "title": title_line,
                "action": "",
                "score": 0,
                "dwell": 0,
                "execution": "",
            }
        )
        analysis = analyze_video(meta, config)
        decision = decide(analysis, config)
        record_id = save_analysis(
            meta, analysis, decision, min_confidence=config.min_confidence
        )
        log(
            f"[{index}/{max_videos}] {title_line} | 作者：{meta.author or '未知'} | "
            f"建议：{decision.action}（{decision.score}）"
        )
        for note in analysis.engine_notes:
            log(f"      过程：{note}")
        tag_names = [tag.name for tag in analysis.tags]
        log(f"      遇到标签：{'、'.join(tag_names[:6]) or '无'}")
        top_rows = tag_ranking(3)
        if top_rows:
            blocked_set = set(config.blocked_tags)
            parts = []
            for row in top_rows:
                mark = "[已屏蔽]" if tag_matches(row["name"], blocked_set) else ""
                parts.append(f"{row['name']}×{row['count']}{mark}")
            log(f"      标签频率 Top{len(top_rows)}：{'、'.join(parts)}")
        if decision.matched_blocked:
            log(f"      命中已屏蔽标签：{'、'.join(decision.matched_blocked)}")

        exec_info: dict[str, Any] = {"executed": False, "ok": True, "detail": "未执行操作"}
        action = decision.action
        wait_seconds = _preference_dwell(dwell, action, decision.score, dwell_jitter)
        emit_progress(
            {
                "stage": "watching",
                "index": index,
                "total": max_videos,
                "title": title_line,
                "action": action,
                "score": decision.score,
                "dwell": wait_seconds,
                "execution": "",
            }
        )
        limit_reason = None
        if actions_done >= max_actions:
            limit_reason = f"已达单轮操作上限 {max_actions}"
        elif execute and today_feedback + actions_done >= daily_action_limit:
            limit_reason = f"已达每日互动上限 {daily_action_limit}"

        if execute:
            if action == "like":
                playing = _ensure_playing(session)
                if playing and wait_seconds > 0:
                    time.sleep(wait_seconds)
                if allow_like:
                    if limit_reason is None:
                        exec_info = click_like(session)
                        if exec_info.get("executed"):
                            actions_done += 1
                        if playing and wait_seconds > 0:
                            exec_info["detail"] = (
                                f"{exec_info.get('detail')}（观看 {wait_seconds:.1f}s）"
                            )
                    else:
                        exec_info = {"executed": False, "ok": True, "detail": limit_reason}
                        if limit_reason and "每日" in limit_reason:
                            stop_after_current = True
                else:
                    exec_info = {
                        "executed": False,
                        "ok": True,
                        "detail": (
                            f"正向内容，延长观看 {wait_seconds:.1f} 秒（不点赞）"
                            if playing
                            else "正向内容，播放未启动，仅停留"
                        ),
                    }
            elif action == "watch":
                playing = _ensure_playing(session)
                if playing and wait_seconds > 0:
                    time.sleep(wait_seconds)
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": f"正常观看 {wait_seconds:.1f} 秒" if playing else "播放未启动，仅停留",
                }
            elif action == "not_interested":
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
                if allow_dislike and limit_reason is None:
                    exec_info = click_not_interested(session)
                    if exec_info.get("executed"):
                        actions_done += 1
                elif allow_dislike:
                    exec_info = {"executed": False, "ok": True, "detail": limit_reason}
                    if limit_reason and "每日" in limit_reason:
                        stop_after_current = True
                else:
                    exec_info = {"executed": False, "ok": True, "detail": "已关闭不感兴趣"}
            elif action == "skip":
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": "低置信度，不处理",
                }

            detail_text = str(exec_info.get("detail") or "")
            if action in ("like", "not_interested") and exec_info.get("executed"):
                record_feedback(
                    record_id,
                    meta.video_id,
                    action,
                    bool(exec_info.get("ok")),
                    detail_text,
                )
        else:
            if action == "like":
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": f"演练：正向内容，预计延长观看 {wait_seconds:.1f} 秒（不点赞）",
                }
            elif action == "watch":
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": f"演练：预计正常观看 {wait_seconds:.1f} 秒",
                }
            elif action == "not_interested":
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": f"演练：预计短暂停留 {wait_seconds:.1f} 秒后点不感兴趣",
                }
            elif action == "skip":
                exec_info = {
                    "executed": False,
                    "ok": True,
                    "detail": "演练：低置信度，不处理",
                }

        log(
            f"      判定：{decision.reason} | 风险：{analysis.risk.level} | "
            f"观看时长：{wait_seconds:.1f}s | 执行：{exec_info.get('detail')}"
        )
        emit_progress(
            {
                "stage": "done_video",
                "index": index,
                "total": max_videos,
                "title": title_line,
                "action": action,
                "score": decision.score,
                "dwell": wait_seconds,
                "execution": str(exec_info.get("detail") or ""),
            }
        )
        records.append(
            {
                "record_id": record_id,
                "metadata": meta.to_dict(),
                "analysis": analysis.to_dict(),
                "decision": decision.to_dict(),
                "execution": exec_info,
            }
        )

        if stop_after_current:
            log(f"已达每日互动上限 {daily_action_limit}，结束本轮")
            break
        if no_scroll or index >= max_videos:
            break

        emit_progress(
            {
                "stage": "scrolling",
                "index": index,
                "total": max_videos,
                "title": "",
                "action": action,
                "score": decision.score,
                "dwell": wait_seconds,
                "execution": "",
            }
        )
        # 「不感兴趣」通常会由抖音自动移除当前视频，先看是否已经切走。
        if execute and action == "not_interested" and exec_info.get("executed"):
            if exec_info.get("ok"):
                new_meta = _wait_for_new_video(session, key, timeout=2.5)
                if new_meta is not None:
                    meta = new_meta
                    continue

        next_meta = scroll_next(session, key)
        if next_meta is None:
            log(
                "未能切换到下一条视频（已尝试方向键、滚动手势和滚轮；"
                "请确认登录浏览器窗口未被最小化并停留在推荐流），结束本轮"
            )
            break
        meta = next_meta
    emit_progress(
        {
            "stage": "finished",
            "index": len(records),
            "total": max_videos,
            "title": "",
            "action": "",
            "score": 0,
            "dwell": 0,
            "execution": f"本轮完成 {len(records)} 条",
        }
    )
    return records
