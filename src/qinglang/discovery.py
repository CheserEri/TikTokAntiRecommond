"""优质内容发现：根据正向标签生成搜索关键词与官方偏好管理引导。"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from .config import AppConfig
from .tags import POSITIVE_LIBRARY, TAG_KEYWORDS, find_tag

_SEARCH_URL = "https://www.douyin.com/search/{keyword}?type=video"


def _pick_disjoint_keyword(tag: str, keywords: list[str]) -> str:
    for keyword in keywords:
        if keyword and keyword not in tag:
            return keyword
    return ""


def build_search_suggestions(
    config: AppConfig, limit: int = 20
) -> list[dict[str, Any]]:
    """把用户的正向标签展开成可搜索的关键词，并附带抖音搜索地址。"""
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(keyword: str, source_tags: list[str], reason: str) -> None:
        text = " ".join(str(keyword or "").split())
        if not text or text in seen:
            return
        seen.add(text)
        results.append(
            {
                "keyword": text,
                "source_tags": source_tags,
                "reason": reason,
                "url": _SEARCH_URL.format(keyword=quote(text, safe="")),
            }
        )

    for pref in config.positive_tags:
        tag_def = find_tag(pref)
        if pref in POSITIVE_LIBRARY:
            add(pref, [pref], f"正向分类「{pref}」")
            for child in POSITIVE_LIBRARY[pref]:
                add(child, [pref], f"正向分类「{pref}」下的二级标签")
                extra = _pick_disjoint_keyword(child, TAG_KEYWORDS.get(child, []))
                if extra:
                    add(f"{child} {extra}", [pref], f"正向标签「{child}」延伸搜索词")
        elif tag_def and tag_def.polarity == "positive":
            add(pref, [pref], "正向标签")
            extra = _pick_disjoint_keyword(pref, TAG_KEYWORDS.get(pref, []))
            if extra:
                add(f"{pref} {extra}", [pref], f"正向标签「{pref}」延伸搜索词")
        else:
            add(pref, [pref], "自定义正向标签")

    return results[: max(1, int(limit))]


def build_official_guide(config: AppConfig) -> dict[str, Any]:
    """生成使用抖音官方推荐偏好功能的管理引导，不直接修改平台算法。"""
    search_keywords = [item["keyword"] for item in build_search_suggestions(config, 8)]
    blocked = list(config.blocked_tags)
    return {
        "disclaimer": (
            "抖音不同版本、不同端的设置入口名称可能略有差异；"
            "本引导只帮助用户使用抖音官方提供的偏好功能，不直接修改平台内部算法。"
        ),
        "blocked_keywords": blocked,
        "sections": [
            {
                "key": "assistant",
                "title": "使用管理助手 / 内容偏好",
                "entry": "抖音 App → 我 → 右上角菜单 → 设置 → 内容管理 / 内容偏好",
                "steps": [
                    "找到「使用管理助手」或「内容偏好」相关入口",
                    "查看系统给出的兴趣标签与推荐说明",
                    "把不希望继续看到的方向调低，把希望多看的正向方向调高",
                ],
            },
            {
                "key": "block_keywords",
                "title": "设置屏蔽关键词",
                "entry": "抖音 App → 我 → 右上角菜单 → 设置 → 内容管理 / 屏蔽设置",
                "steps": [
                    "打开屏蔽关键词功能",
                    "把本软件中已经决定屏蔽的标签复制进去",
                    "后续根据标签频率排行继续增删关键词",
                ],
                "keywords": blocked,
            },
            {
                "key": "not_interested",
                "title": "使用不感兴趣",
                "entry": "推荐流视频 → 长按视频或点击「…」→ 不感兴趣",
                "steps": [
                    "遇到命中屏蔽标签或反向偏好的视频时手动点不感兴趣",
                    "对本软件自动反馈的结果做抽查，确认方向符合预期",
                ],
            },
            {
                "key": "style",
                "title": "调整推荐强度与风格",
                "entry": "抖音 App → 我 → 右上角菜单 → 设置 → 内容偏好 / 推荐设置",
                "steps": [
                    "按自己需要调整内容推荐强度、推荐风格等官方选项",
                    "调整后观察一段时间推荐内容变化，再决定是否继续微调",
                ],
            },
            {
                "key": "search",
                "title": "主动搜索正向内容",
                "entry": "抖音搜索栏",
                "steps": [
                    "搜索下列关键词并完整观看、点赞或关注优质创作者",
                    "用主动搜索和正向互动带动推荐内容向期望方向变化",
                ],
                "keywords": search_keywords,
            },
        ],
    }
