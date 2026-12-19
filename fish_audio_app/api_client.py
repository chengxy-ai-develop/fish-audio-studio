"""Fish Audio REST API 客户端（纯标准库 urllib + 内置 MessagePack + 代理支持）。"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Optional
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from .constants import MODEL_LIST_ENDPOINT, TTS_ENDPOINT, USER_AGENT
from .msgpack_lite import packb


class FishAudioClient:
    """Fish Audio REST API 客户端（仅依赖标准库 urllib）。"""

    def __init__(self, timeout: int = 120, proxy_url: str = "") -> None:
        self.timeout = timeout
        self.proxy_url = proxy_url.strip()

    def _open(
        self,
        req: urllib_request.Request,
        timeout: int,
        proxy_url: Optional[str] = None,
    ) -> Any:
        proxy = (proxy_url if proxy_url is not None else self.proxy_url).strip()
        if proxy:
            opener = urllib_request.build_opener(
                urllib_request.ProxyHandler({"http": proxy, "https": proxy})
            )
            return opener.open(req, timeout=timeout)
        return urllib_request.urlopen(req, timeout=timeout)

    def synthesize_tts(
        self,
        api_key: str,
        model: str,
        payload: dict[str, Any],
        on_bytes_received: Optional[Callable[[int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        proxy_url: Optional[str] = None,
    ) -> tuple[bytes, dict[str, str], float]:
        """
        调用 POST /v1/tts 合成音频。
        - 当 payload 包含二进制 `references` 时，自动切换为 `application/msgpack`；
        - 否则使用 `application/json`。
        """
        use_msgpack = bool(payload.get("references"))
        if use_msgpack:
            body = packb(payload)
            content_type = "application/msgpack"
        else:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"

        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": content_type,
            "model": model,
            "User-Agent": USER_AGENT,
        }
        req = urllib_request.Request(
            TTS_ENDPOINT, data=body, headers=headers, method="POST"
        )
        start = time.perf_counter()
        try:
            with self._open(req, timeout=self.timeout, proxy_url=proxy_url) as resp:
                chunks: list[bytes] = []
                total = 0
                while True:
                    if is_cancelled and is_cancelled():
                        raise RuntimeError("已取消语音合成请求。")
                    block = resp.read(16384)
                    if not block:
                        break
                    chunks.append(block)
                    total += len(block)
                    if on_bytes_received:
                        on_bytes_received(total)
                audio_bytes = b"".join(chunks)
                resp_headers = dict(resp.headers.items())
                elapsed = time.perf_counter() - start
                return audio_bytes, resp_headers, elapsed
        except urllib_error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(self._format_http_error(exc.code, err_body)) from exc
        except urllib_error.URLError as exc:
            raise RuntimeError(f"网络连接失败: {exc.reason}") from exc

    def list_models(
        self,
        api_key: str,
        title: str = "",
        only_self: bool = False,
        page_number: int = 1,
        page_size: int = 20,
        sort_by: str = "score",
        language: str = "",
        proxy_url: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """查询音色模型列表，返回 (items, total)。"""
        params: list[tuple[str, str]] = [
            ("page_size", str(page_size)),
            ("page_number", str(max(1, page_number))),
            ("sort_by", sort_by),
        ]
        if title.strip():
            params.append(("title", title.strip()))
        if only_self:
            params.append(("self", "true"))
        if language.strip() and language.strip() != "全部":
            params.append(("language", language.strip()))

        query_str = urllib_parse.urlencode(params)
        url = f"{MODEL_LIST_ENDPOINT}?{query_str}"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "User-Agent": USER_AGENT,
        }
        req = urllib_request.Request(url, headers=headers, method="GET")
        try:
            with self._open(req, timeout=30, proxy_url=proxy_url) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                items = data.get("items", [])
                total = int(data.get("total", len(items)))
                return items, total
        except urllib_error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(self._format_http_error(exc.code, err_body)) from exc
        except urllib_error.URLError as exc:
            raise RuntimeError(f"网络连接失败: {exc.reason}") from exc

    def download_audio_url(
        self,
        url: str,
        api_key: str = "",
        proxy_url: Optional[str] = None,
    ) -> tuple[bytes, str]:
        """下载音色试听样例音频，返回 (audio_bytes, guessed_ext)。"""
        target_url = url.strip()
        if not target_url:
            raise ValueError("该音色没有可用的试听音频链接。")
        if not target_url.startswith(("http://", "https://")):
            target_url = f"https://public-platform.r2.fish.audio/{target_url.lstrip('/')}"

        headers = {"User-Agent": USER_AGENT}
        if api_key.strip() and "api.fish.audio" in target_url:
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        req = urllib_request.Request(target_url, headers=headers, method="GET")
        try:
            with self._open(req, timeout=30, proxy_url=proxy_url) as resp:
                data = resp.read()
                ctype = (resp.headers.get("Content-Type") or "").lower()
                ext = "mp3"
                if "wav" in ctype or target_url.lower().endswith(".wav"):
                    ext = "wav"
                elif "opus" in ctype or target_url.lower().endswith(".opus"):
                    ext = "opus"
                elif "ogg" in ctype or target_url.lower().endswith(".ogg"):
                    ext = "ogg"
                return data, ext
        except urllib_error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(self._format_http_error(exc.code, err_body)) from exc
        except urllib_error.URLError as exc:
            raise RuntimeError(f"下载试听音频失败: {exc.reason}") from exc

    @staticmethod
    def _format_http_error(status_code: int, raw_body: str) -> str:
        hints = {
            401: "API Key 无效或未授权，请检查 Authorization Token。",
            402: "账户余额不足，请充值或尝试切换至免费模型 s3-pro-free / s2.1-pro-free。",
            403: "无权限访问该模型或资源。",
            422: "请求参数校验失败，请检查参数范围或 reference_id。",
            429: "请求过于频繁，触发限流，请稍后再试。",
            503: "服务暂时不可用，请稍后重试。",
        }
        hint = hints.get(status_code, "API 返回错误。")
        detail = raw_body.strip()
        try:
            parsed = json.loads(raw_body)
            detail = parsed.get("message") or parsed.get("reason") or raw_body
        except Exception:
            pass
        return f"HTTP {status_code}: {hint}\n详情: {detail}"
