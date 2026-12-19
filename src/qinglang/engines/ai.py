"""大模型文本话题识别：把标题/描述/话题发给 OpenAI 兼容接口。

严格约束模型返回值，保证与程序标签体系一致：

- 只允许返回固定标签库中的标签名，禁止自由创造新标签；
- 返回结构固定为 ``{"tags":[{"name":"...","confidence":0.0}]}``；
- 置信度必须是 0~1 的数字；
- 非法标签、非法置信度会被丢弃，并在分析过程里向用户展示；
- 网络错误、限流、5xx、非 JSON 返回会自动重试，并给出清晰原因。
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.request
from typing import Any

from ..config import AppConfig
from ..models import AnalysisResult, TagHit, VideoMetadata
from ..tags import all_tag_names
from .metadata import assess_risk, input_text_preview

ALLOWED_TAG_NAMES: tuple[str, ...] = tuple(all_tag_names())
_ALLOWED_TAG_SET = frozenset(ALLOWED_TAG_NAMES)
MAX_TAGS = 6


class LLMError(RuntimeError):
    """带状态码与是否可重试标记的大模型调用错误。"""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def _clip(text: str, limit: int) -> str:
    value = " ".join(str(text or "").split())
    return value[:limit] + ("…" if len(value) > limit else "")


def parse_llm_content(content: str) -> dict[str, Any]:
    """从模型输出中取出 JSON 对象；容忍 ```json 包裹。"""
    cleaned = str(content or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("模型输出中没有 JSON 对象")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型输出不是 JSON 对象")
    return data


def validate_tags_payload(payload: object) -> tuple[list[TagHit], list[str]]:
    """严格校验模型返回的标签；返回 (合法标签, 丢弃原因列表)。"""
    if not isinstance(payload, dict):
        raise ValueError("模型输出必须是 JSON 对象")
    raw_tags = payload.get("tags")
    if not isinstance(raw_tags, list):
        raise ValueError("模型输出缺少 tags 数组")

    discarded: list[str] = []
    accepted: dict[str, float] = {}
    for index, item in enumerate(raw_tags, 1):
        if not isinstance(item, dict):
            discarded.append(f"第{index}项不是对象")
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            discarded.append(f"第{index}项缺少 name")
            continue
        name = raw_name.strip().lstrip("#").strip()
        if name not in _ALLOWED_TAG_SET:
            discarded.append(f"非法标签「{raw_name}」")
            continue
        raw_conf = item.get("confidence")
        if isinstance(raw_conf, bool) or not isinstance(raw_conf, (int, float)):
            discarded.append(f"标签「{name}」confidence 不是数字")
            continue
        confidence = float(raw_conf)
        if not 0.0 <= confidence <= 1.0:
            discarded.append(f"标签「{name}」confidence 超出 0~1")
            continue
        accepted[name] = max(accepted.get(name, 0.0), confidence)

    hits = [
        TagHit(name=name, confidence=round(confidence, 3), source="llm")
        for name, confidence in sorted(
            accepted.items(), key=lambda item: (-item[1], item[0])
        )[:MAX_TAGS]
    ]
    return hits, discarded


class LLMTextAnalyzer:
    name = "llm"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: float = 60.0,
        max_retries: int = 2,
        retry_delay: float = 1.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))

    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _system_prompt(self) -> str:
        allowed = "、".join(ALLOWED_TAG_NAMES)
        return (
            "你是短视频话题分类器。只输出 JSON，不要输出解释或 Markdown。\n"
            f"只能从以下固定标签中选择，禁止创造新标签：{allowed}\n"
            '输出格式严格为：{"tags":[{"name":"固定标签名","confidence":0.0}]}\n'
            "规则：\n"
            "1. 只返回最核心、最具体的标签，优先选择二级标签，最多返回 3 个，严禁堆砌泛化标签；\n"
            "2. 如果同时命中某个一级分类和它下面的二级标签，只保留更具体的二级标签，不要重复返回上级分类；\n"
            "3. 只有内容确实涉及多个独立主题时才返回多个标签；\n"
            f"4. confidence 必须是 0~1 的数字；无法判断时返回 {{\"tags\":[]}}。"
        )

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            self._endpoint(),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:
                detail = ""
            code = int(exc.code)
            if code in (401, 403):
                message = f"大模型鉴权失败（HTTP {code}），请检查 API Key 与权限"
            elif code == 429:
                message = "大模型请求被限流（HTTP 429）"
            elif 500 <= code < 600:
                message = f"大模型服务暂时不可用（HTTP {code}）"
            else:
                message = f"大模型请求失败（HTTP {code}）{detail}".strip()
            retryable = code == 429 or 500 <= code < 600
            raise LLMError(message, status=code, retryable=retryable) from exc
        except (socket.timeout, TimeoutError) as exc:
            raise LLMError("大模型请求超时", retryable=True) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise LLMError("大模型请求超时", retryable=True) from exc
            raise LLMError(f"大模型网络连接失败：{reason}", retryable=True) from exc
        except json.JSONDecodeError as exc:
            raise LLMError("大模型接口返回的不是 JSON 响应", retryable=True) from exc

    def _request_content(self, payload: dict[str, Any]) -> str:
        try:
            response = self._post({**payload, "response_format": {"type": "json_object"}})
        except LLMError as exc:
            # 部分本地模型/兼容服务不支持 response_format，自动退回纯提示词约束。
            if exc.status in (400, 422):
                response = self._post(payload)
            else:
                raise
        content = (
            ((response.get("choices") or [{}])[0].get("message") or {}).get("content")
            or ""
        )
        return str(content)

    def analyze(self, video: VideoMetadata, config: AppConfig) -> AnalysisResult:
        user_content = json.dumps(
            {
                "title": video.title,
                "description": video.description,
                "hashtags": video.hashtags,
            },
            ensure_ascii=False,
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": self._system_prompt()},
                {"role": "user", "content": user_content},
            ],
        }

        attempts = self.max_retries + 1
        last_error: Exception | None = None
        content = ""
        data: dict[str, Any] = {}
        used_attempt = 1
        for attempt in range(1, attempts + 1):
            used_attempt = attempt
            try:
                content = self._request_content(payload)
                data = parse_llm_content(content)
                break
            except LLMError as exc:
                last_error = exc
                retryable = exc.retryable
            except (ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                retryable = True
            if attempt >= attempts or not retryable:
                raise RuntimeError(str(last_error)) from last_error
            time.sleep(self.retry_delay * attempt)
        else:  # pragma: no cover - 循环内已抛出
            raise RuntimeError(str(last_error or "大模型分析失败"))

        tags, discarded = validate_tags_payload(data)
        risk = assess_risk(tags)

        tag_summary = "、".join(f"{tag.name}({tag.confidence:.2f})" for tag in tags) or "无"
        notes = [
            f"输入文本：{input_text_preview(video)}",
            f"大模型：{self.model}",
            f"模型原始返回：{_clip(content, 180)}",
            f"校验后标签：{tag_summary}",
        ]
        if used_attempt > 1:
            notes.append(f"调用重试：第 {used_attempt} 次尝试成功")
        if discarded:
            notes.append("已丢弃不合规返回：" + "；".join(discarded[:5]))

        return AnalysisResult(
            video_id=video.video_id,
            title=video.title,
            author=video.author,
            hashtags=list(video.hashtags),
            tags=tags,
            risk=risk,
            engine_notes=notes,
        )
