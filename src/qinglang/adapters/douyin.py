"""抖音网页版适配：识别当前播放视频并读取公开元数据。

借鉴 LingYu ``bot/douyin.py`` 的实测结论：

- 抖音 Web 接口有 ArgusSecurityPlugin 风控，需要 ``Uifid`` 与页面实时生成的
  ``a_bogus`` 签名；在页面内用 XHR 发请求可以由页面自己的 SDK 补签名。
- 前几次可能返回 403（Uifid 还没写入 Cookie），需要轮询重试。
- ``fetch`` 绕过 SDK hook，会被拒；必须用 ``XMLHttpRequest``。
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from typing import Any, Callable

from ..browser.cdp import BrowserSession
from ..models import VideoMetadata

DETAIL_API_PATH = "/aweme/v1/web/aweme/detail/"
_HASHTAG_RE = re.compile(r"#([^\s#@，。！？,.!?]+)")
_LOGGER = Callable[[str, str], None]


def _web_params(aweme_id: str) -> list[tuple[str, str]]:
    """与 LingYu 实测保持一致的 Web 参数顺序（顺序参与签名）。"""
    return [
        ("device_platform", "webapp"),
        ("aid", "6383"),
        ("channel", "channel_pc_web"),
        ("aweme_id", aweme_id),
        ("update_version_code", "170400"),
        ("pc_client_type", "1"),
        ("pc_libra_divert", "Windows"),
        ("support_h265", "1"),
        ("support_dash", "1"),
        ("version_code", "190500"),
        ("version_name", "19.5.0"),
        ("cookie_enabled", "true"),
        ("screen_width", "1920"),
        ("screen_height", "1080"),
        ("browser_language", "zh-CN"),
        ("browser_platform", "Win32"),
        ("browser_name", "Chrome"),
        ("browser_version", "131.0.0.0"),
        ("browser_online", "true"),
        ("engine_name", "Blink"),
        ("engine_version", "131.0.0.0"),
        ("os_name", "Windows"),
        ("os_version", "10"),
        ("cpu_core_num", "12"),
        ("device_memory", "8"),
        ("platform", "PC"),
        ("downlink", "10"),
        ("effective_type", "4g"),
        ("round_trip_time", "50"),
    ]


# 在页面里找「当前正在播放的视频」，并尽量从它所在的卡片/详情容器取公开信息。
EXTRACT_CURRENT_VIDEO_JS = r"""
(() => {
  const out = {
    found: false,
    url: location.href,
    playing: false,
    video_id: '',
    desc: '',
    author: '',
    hashtags: [],
    raw_text: '',
    current_time: 0,
    duration: 0,
    rect: null,
  };
  const isVisible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 50 && r.height > 50 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const videos = Array.from(document.querySelectorAll('video')).filter(isVisible);
  if (!videos.length) return out;

  let best = null;
  let bestScore = -1;
  for (const v of videos) {
    const r = v.getBoundingClientRect();
    const inView = r.bottom > 0 && r.top < innerHeight;
    const score = r.width * r.height + (inView ? 1e7 : 0) + (!v.paused ? 5e6 : 0);
    if (score > bestScore) { bestScore = score; best = v; }
  }
  out.found = true;
  out.playing = !best.paused && !best.ended;
  out.current_time = Number(best.currentTime || 0);
  out.duration = Number(best.duration || 0);
  const vr = best.getBoundingClientRect();
  out.rect = { x: Math.round(vr.x), y: Math.round(vr.y), w: Math.round(vr.width), h: Math.round(vr.height) };

  // 向上找到只包含这一个视频的卡片/详情容器。
  let item = best;
  let parent = best.parentElement;
  for (let i = 0; i < 10 && parent && parent !== document.body; i++) {
    const hasOther = Array.from(parent.querySelectorAll('video')).some((v) => v !== best);
    if (hasOther) break;
    item = parent;
    parent = parent.parentElement;
  }

  const idRe = /(?:video|note|slides)\/(\d{6,})|[?&](?:modal_id|aweme_id|vid)=(\d{6,})/;
  const pickId = (text) => {
    if (!text) return '';
    const m = idRe.exec(text);
    return m ? (m[1] || m[2] || '') : '';
  };

  out.video_id = pickId(location.href);
  if (!out.video_id) {
    for (const a of Array.from(item.querySelectorAll('a[href]'))) {
      const id = pickId(a.getAttribute('href') || '');
      if (id) { out.video_id = id; break; }
    }
  }
  if (!out.video_id) {
    for (const el of Array.from(item.querySelectorAll('[data-id],[data-aweme-id],[data-item-id],[data-e2e-id],[data-e2e-vid]'))) {
      for (const attr of ['data-id', 'data-aweme-id', 'data-item-id', 'data-e2e-id', 'data-e2e-vid']) {
        const val = el.getAttribute(attr) || '';
        if (/^\d{15,}$/.test(val)) { out.video_id = val; break; }
        const id = pickId(val);
        if (id) { out.video_id = id; break; }
      }
      if (out.video_id) break;
    }
  }
  if (!out.video_id) {
    const html = (item.outerHTML || '').slice(0, 200000);
    const m = /"(?:aweme_id|awemeId)"\s*:\s*"(\d{15,})"/.exec(html);
    if (m) out.video_id = m[1];
  }

  const textOf = (el) => ((el && el.innerText) ? el.innerText.trim() : '');
  const firstText = (selectors, root) => {
    for (const sel of selectors) {
      const el = root.querySelector(sel);
      const t = textOf(el);
      if (t) return t;
    }
    return '';
  };

  const descSelectors = [
    '[data-e2e="video-desc"]',
    '[data-e2e="feed-video-desc"]',
    '[data-e2e="video-desc-text"]',
    '[data-e2e="detail-video-desc"]',
    '[data-e2e="video-info-desc"]',
    '.video-info-detail',
  ];
  let desc = firstText(descSelectors, item);
  if (!desc) desc = firstText(descSelectors, document);

  const authorSelectors = [
    '[data-e2e="feed-video-nickname"]',
    '[data-e2e="video-author-name"]',
    '[data-e2e="feed-video-author"]',
    '[data-e2e="video-author"]',
    '[data-e2e="user-name"]',
    '[data-e2e="detail-video-author"]',
  ];
  let author = firstText(authorSelectors, item);
  if (!author) {
    const link = item.querySelector('a[href*="/user/"], a[href*="/share/user/"]');
    author = textOf(link).split('\n').map((s) => s.trim()).find(Boolean) || '';
  }

  const raw = textOf(item).slice(0, 1200);
  out.raw_text = raw;
  if (!author) {
    const line = raw.split('\n').map((s) => s.trim()).find((s) => s.startsWith('@'));
    if (line) author = line.split('·')[0].trim();
  }
  author = author.replace(/^@+/, '').split('·')[0].trim();
  if (!desc) {
    const lines = raw.split('\n').map((s) => s.trim()).filter(Boolean);
    const useful = lines.filter((s) => s.length >= 4 && s !== author && !/^\d+(\.\d+)?[万wW]?$/.test(s));
    desc = useful.slice(0, 2).join(' ');
  }
  out.desc = desc;
  out.author = author;

  const tags = new Set();
  const collect = (text) => {
    const re = /#([^\s#@，。！？,.!?]+)/g;
    let m;
    while ((m = re.exec(text || ''))) tags.add(m[1]);
  };
  collect(desc);
  for (const el of Array.from(item.querySelectorAll('[data-e2e*="tag"], a[href*="hashtag"], a[href*="search"]'))) {
    const t = textOf(el).replace(/^#/, '').trim();
    if (t && t.length <= 24) tags.add(t);
  }
  out.hashtags = Array.from(tags).slice(0, 20);
  return out;
})()
"""


def ensure_douyin_page(
    session: BrowserSession,
    *,
    url: str = "https://www.douyin.com/",
    wait_video: bool = True,
    timeout: float = 25.0,
) -> None:
    current = session.current_url()
    if not current or "douyin.com" not in current:
        session.navigate(url)
    session.wait_for(
        "location.host.indexOf('douyin.com') >= 0", timeout=min(timeout, 15.0)
    )
    if wait_video:
        visible_video = (
            "Array.from(document.querySelectorAll('video')).some((v) => {"
            "const r = v.getBoundingClientRect(); const s = getComputedStyle(v);"
            "return r.width > 100 && r.height > 100 && s.visibility !== 'hidden';})"
        )
        if not session.wait_for(visible_video, timeout=8.0):
            # 登录后首页可能被重定向到 /jingxuan（精选），其中没有可用的播放视频；
            # 点击导航里的「推荐」进入个性化推荐流。
            try:
                clicked = session.evaluate(
                    "(() => { for (const a of document.querySelectorAll('a')) {"
                    "if ((a.innerText || '').trim() === '推荐') { a.click(); return true; } }"
                    "return false; })()"
                )
            except Exception:
                clicked = False
            if clicked:
                session.wait_for(
                    "location.host.indexOf('douyin.com') >= 0", timeout=10.0
                )
                deadline = time.time() + timeout
                while time.time() < deadline:
                    try:
                        if session.evaluate(visible_video):
                            break
                        title = str(session.evaluate("document.title") or "")
                        if "验证码" in title:
                            break
                    except Exception:
                        pass
                    time.sleep(0.4)
        # 给 SPA 一点时间把描述/作者渲染进 DOM。
        time.sleep(0.8)


def page_diagnostics(session: BrowserSession) -> dict[str, Any]:
    """当前页面诊断信息，用于失败时提示是验证码、未登录还是没加载出推荐流。"""
    try:
        title = str(session.evaluate("document.title") or "")
    except Exception:
        title = ""
    try:
        videos = int(session.evaluate("document.querySelectorAll('video').length") or 0)
    except Exception:
        videos = 0
    return {"title": title, "url": session.current_url(), "video_count": videos}


def extract_dom_video(session: BrowserSession) -> dict[str, Any]:
    raw = session.evaluate(EXTRACT_CURRENT_VIDEO_JS)
    return raw if isinstance(raw, dict) else {}


def _merge_tags(*groups: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for group in groups:
        for item in group:
            text = str(item or "").strip().lstrip("#")
            if text and text not in seen:
                seen.add(text)
                result.append(text)
    return result


def parse_detail(detail: dict[str, Any]) -> VideoMetadata:
    video = detail.get("video") or {}
    author = detail.get("author") or {}
    desc = str(detail.get("desc") or "").strip()
    hashtags: list[str] = []
    for entry in detail.get("text_extra") or []:
        if isinstance(entry, dict):
            name = str(entry.get("hashtag_name") or "").strip()
            if name:
                hashtags.append(name)
    hashtags.extend(_HASHTAG_RE.findall(desc))

    duration_ms = video.get("duration") or detail.get("duration") or 0
    try:
        duration = int(int(duration_ms) / 1000) or None
    except (TypeError, ValueError):
        duration = None

    stats = detail.get("statistics") or {}
    extra: dict[str, Any] = {}
    for key in ("digg_count", "comment_count", "share_count", "collect_count"):
        if isinstance(stats, dict) and stats.get(key) is not None:
            extra[key] = stats.get(key)
    aweme_id = str(detail.get("aweme_id") or "")
    return VideoMetadata(
        video_id=aweme_id,
        title=desc,
        description=desc,
        author=str(author.get("nickname") or "").strip(),
        hashtags=_merge_tags(hashtags),
        duration=duration,
        url=f"https://www.douyin.com/video/{aweme_id}" if aweme_id else "",
        source="detail_api",
        extra=extra,
    )


def fetch_detail_via_page(
    session: BrowserSession,
    aweme_id: str,
    *,
    attempts: int = 15,
    interval: float = 0.4,
    logger: _LOGGER | None = None,
) -> tuple[VideoMetadata | None, str]:
    """在已加载的抖音页面里用 XHR 取作品详情；返回 (结果, 失败原因)。"""
    log = logger or (lambda level, message: None)
    if not aweme_id:
        return None, "缺少作品 ID"
    query = urllib.parse.urlencode(_web_params(aweme_id))
    path = f"{DETAIL_API_PATH}?{query}"
    reason = ""
    for _ in range(max(1, attempts)):
        try:
            status, body = session.xhr_get(path, timeout_ms=10000)
        except Exception as exc:
            reason = f"页面尚未就绪：{exc}"
            time.sleep(interval)
            continue
        if status == 200:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                reason = "详情接口返回的不是 JSON（页面签名环境可能尚未就绪）"
                time.sleep(interval)
                continue
            detail = payload.get("aweme_detail")
            if isinstance(detail, dict):
                return parse_detail(detail), ""
            reason = f"详情接口未返回作品数据（status_code={payload.get('status_code')}）"
            break
        if status == 200 and not (body or "").strip():
            reason = "详情接口返回空响应（页面签名环境或风控限制）"
        else:
            reason = (body or "").strip()[:140] or f"HTTP {status}"
        time.sleep(interval)
    log("info", f"详情接口未成功：{reason}")
    return None, reason


def probe_current_video(
    session: BrowserSession,
    *,
    fetch_detail: bool = True,
    logger: _LOGGER | None = None,
) -> tuple[VideoMetadata, list[str]]:
    """读取当前正在播放的视频；DOM 为主，详情接口为兜底增强。"""
    notes: list[str] = []
    dom = extract_dom_video(session)
    if not dom.get("found"):
        return VideoMetadata(url=str(dom.get("url") or "")), ["页面上没有找到可见的 video 元素"]

    dom_id = str(dom.get("video_id") or "")
    desc = str(dom.get("desc") or "").strip()
    hashtags = _merge_tags([str(t) for t in dom.get("hashtags") or []])
    metadata = VideoMetadata(
        video_id=dom_id,
        title=desc,
        description=desc,
        author=str(dom.get("author") or "").strip(),
        hashtags=hashtags,
        duration=int(dom.get("duration") or 0) or None,
        url=str(dom.get("url") or ""),
        source="dom",
        is_playing=bool(dom.get("playing")),
        extra={
            "current_time": dom.get("current_time"),
            "rect": dom.get("rect"),
        },
    )

    if fetch_detail and dom_id:
        detail, reason = fetch_detail_via_page(session, dom_id, logger=logger)
        if detail is not None:
            detail.is_playing = metadata.is_playing
            detail.title = detail.title or metadata.title
            detail.description = detail.description or metadata.description
            detail.author = detail.author or metadata.author
            detail.hashtags = _merge_tags(detail.hashtags, metadata.hashtags)
            detail.extra.update(
                {k: v for k, v in metadata.extra.items() if v is not None}
            )
            if not detail.url:
                detail.url = metadata.url
            notes.append("路线 A：DOM 定位 + 详情接口增强")
            return detail, notes
        if reason:
            notes.append(f"详情接口兜底失败，仅使用页面公开信息：{reason}")
    elif not dom_id:
        notes.append("未能从页面识别作品 ID，仅使用页面可见文字/话题")
    return metadata, notes
