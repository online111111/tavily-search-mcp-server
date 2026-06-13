#!/usr/bin/env python3
"""
Tavily MCP Server — 多 API Key 自动轮换
========================================
当主 Key 遇到 429 (配额耗尽/频率限制) 时自动切换到备 Key。
三个 Key 都耗尽时返回明确的错误信息。

环境变量（按优先级）:
  TAVILY_API_KEY_1  — 主 Key（首选）
  TAVILY_API_KEY_2  — 备 Key 1
  TAVILY_API_KEY_3  — 备 Key 2
  ... 以此类推
  或单一 TAVILY_API_KEY（向后兼容）
"""

import json
import logging
import sys
import os
from typing import Any

from fastmcp import FastMCP
import tavily

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("tavily-fallback")

mcp = FastMCP("tavily-fallback")


# ── Key 管理器 ───────────────────────────────────────────────────────
class KeyManager:
    def __init__(self):
        self.keys: list[str] = []
        self._last_successful_index = 0
        numbered: list[tuple[int, str]] = []
        for name, value in os.environ.items():
            if not name.startswith("TAVILY_API_KEY_"):
                continue
            suffix = name.removeprefix("TAVILY_API_KEY_")
            if suffix.isdigit() and value and value.strip():
                numbered.append((int(suffix), value.strip()))
        if numbered:
            numbered.sort(key=lambda x: x[0])
            self.keys = [v for _, v in numbered]
        else:
            single = os.environ.get("TAVILY_API_KEY", "").strip()
            if single:
                self.keys.append(single)
        if self.keys:
            log.info(f"已加载 {len(self.keys)} 个 Tavily API Key")
        else:
            log.error("未配置任何 Tavily API Key！")

    def count(self) -> int:
        return len(self.keys)

    def _extract_status(self, exc: Exception) -> int | None:
        try:
            if hasattr(exc, "response") and hasattr(exc.response, "status_code"):
                return exc.response.status_code
            if hasattr(exc, "status_code"):
                return exc.status_code
            for part in str(exc).split():
                if part == "429":
                    return 429
        except Exception:
            pass
        return None

    def call_with_fallback(self, action: str, **kwargs) -> Any:
        if not self.keys:
            raise RuntimeError("未配置 Tavily API Key。请设置 TAVILY_API_KEY_1 环境变量。")

        start = self._last_successful_index
        last_error = None

        for offset in range(len(self.keys)):
            idx = (start + offset) % len(self.keys)
            key = self.keys[idx]
            try:
                client = tavily.TavilyClient(api_key=key)
                method = getattr(client, action)
                result = method(**kwargs)
                self._last_successful_index = idx
                log.info(f"Key#{idx+1} 调用成功 (action={action})")
                return result
            except Exception as e:
                status = self._extract_status(e)
                err_str = str(e).lower()
                is_quota = (
                    status == 429
                    or status == 432  # Tavily 配额耗尽专用状态码
                    or "rate limit" in err_str
                    or "too many requests" in err_str
                    or "quota" in err_str
                    or "limit" in err_str
                )
                if is_quota:
                    log.warning(f"Key#{idx+1} 配额耗尽，尝试下一个...")
                    last_error = e
                    continue
                else:
                    raise

        raise RuntimeError(
            f"所有 {len(self.keys)} 个 Tavily API Key 均已耗尽配额或触发频率限制。"
            f"请等待后重试，或更换新的 API Key。\n最后错误: {last_error}"
        )


key_mgr = KeyManager()


# ── 工具函数 ──────────────────────────────────────────────────────────
def err_result(msg: str) -> str:
    return json.dumps({"error": True, "message": msg}, ensure_ascii=False)


def ok_result(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


# ── 搜索工具 ──────────────────────────────────────────────────────────
@mcp.tool(
    name="tavily_search",
    description="搜索互联网获取最新信息。多 API Key 自动轮换，配额耗尽时自动切换。",
)
def tavily_search(
    query: str,
    search_depth: str = "basic",
    topic: str = "general",
    time_range: str = None,
    start_date: str = None,
    end_date: str = None,
    days: int = None,
    max_results: int = 5,
    include_answer: bool | str = False,
    include_images: bool = False,
    include_raw_content: bool | str = False,
    include_favicon: bool = False,
    include_usage: bool = False,
    auto_parameters: bool = False,
    exact_match: bool = False,
    country: str = None,
    include_domains: list[str] = None,
    exclude_domains: list[str] = None,
    timeout: float = 60,
) -> str:
    kwargs = dict(
        query=query,
        search_depth=search_depth,
        topic=topic,
        max_results=max_results,
        include_answer=include_answer,
        include_images=include_images,
        include_raw_content=include_raw_content,
        include_favicon=include_favicon,
        include_usage=include_usage,
        auto_parameters=auto_parameters,
        exact_match=exact_match,
        timeout=timeout,
    )
    if time_range:
        kwargs["time_range"] = time_range
    if start_date:
        kwargs["start_date"] = start_date
    if end_date:
        kwargs["end_date"] = end_date
    if days is not None:
        kwargs["days"] = days
    if country:
        kwargs["country"] = country
    if include_domains:
        kwargs["include_domains"] = include_domains
    if exclude_domains:
        kwargs["exclude_domains"] = exclude_domains
    try:
        result = key_mgr.call_with_fallback("search", **kwargs)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_extract",
    description="从 URL 提取内容。多 API Key 自动轮换。",
)
def tavily_extract(
    urls: list[str],
    extract_depth: str = "basic",
    include_images: bool = False,
    format: str = None,
    include_favicon: bool = False,
    include_usage: bool = False,
    query: str = None,
    chunks_per_source: int = None,
    timeout: float = 30,
) -> str:
    kwargs = dict(
        urls=urls,
        extract_depth=extract_depth,
        include_images=include_images,
        include_favicon=include_favicon,
        include_usage=include_usage,
        timeout=timeout,
    )
    if format:
        kwargs["format"] = format
    if query:
        kwargs["query"] = query
    if chunks_per_source is not None:
        kwargs["chunks_per_source"] = chunks_per_source
    try:
        result = key_mgr.call_with_fallback(
            "extract",
            **kwargs,
        )
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_crawl",
    description="爬取网站。多 API Key 自动轮换。",
)
def tavily_crawl(
    url: str,
    max_depth: int = 1,
    max_breadth: int = 20,
    limit: int = 50,
    instructions: str = None,
    extract_depth: str = "basic",
    format: str = None,
    include_images: bool = False,
    include_favicon: bool = False,
    include_usage: bool = False,
    chunks_per_source: int = None,
    select_paths: list[str] = None,
    select_domains: list[str] = None,
    exclude_paths: list[str] = None,
    exclude_domains: list[str] = None,
    allow_external: bool = False,
    timeout: float = 150,
) -> str:
    kwargs = dict(
        url=url,
        max_depth=max_depth,
        max_breadth=max_breadth,
        limit=limit,
        extract_depth=extract_depth,
        include_images=include_images,
        include_favicon=include_favicon,
        include_usage=include_usage,
        allow_external=allow_external,
        timeout=timeout,
    )
    if instructions:
        kwargs["instructions"] = instructions
    if format:
        kwargs["format"] = format
    if chunks_per_source is not None:
        kwargs["chunks_per_source"] = chunks_per_source
    if select_paths:
        kwargs["select_paths"] = select_paths
    if select_domains:
        kwargs["select_domains"] = select_domains
    if exclude_paths:
        kwargs["exclude_paths"] = exclude_paths
    if exclude_domains:
        kwargs["exclude_domains"] = exclude_domains
    try:
        result = key_mgr.call_with_fallback("crawl", **kwargs)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_search_context",
    description="搜索并返回带原始内容的上下文结果。多 API Key 自动轮换。",
)
def tavily_search_context(
    query: str,
    search_depth: str = "basic",
    topic: str = "general",
    days: int = 7,
    max_results: int = 5,
    max_tokens: int = 4000,
    country: str = None,
    include_favicon: bool = False,
    include_domains: list[str] = None,
    exclude_domains: list[str] = None,
    timeout: float = 60,
) -> str:
    kwargs = dict(
        query=query,
        search_depth=search_depth,
        topic=topic,
        days=days,
        max_results=max_results,
        max_tokens=max_tokens,
        include_favicon=include_favicon,
        timeout=timeout,
    )
    if country:
        kwargs["country"] = country
    if include_domains:
        kwargs["include_domains"] = include_domains
    if exclude_domains:
        kwargs["exclude_domains"] = exclude_domains
    try:
        result = key_mgr.call_with_fallback("get_search_context", **kwargs)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_map",
    description="绘制网站结构地图。多 API Key 自动轮换。",
)
def tavily_map(
    url: str,
    max_depth: int = 1,
    max_breadth: int = 20,
    limit: int = 50,
    instructions: str = None,
    select_paths: list[str] = None,
    select_domains: list[str] = None,
    exclude_paths: list[str] = None,
    exclude_domains: list[str] = None,
    allow_external: bool = False,
    include_images: bool = False,
    include_usage: bool = False,
    timeout: float = 150,
) -> str:
    kwargs = dict(
        url=url,
        max_depth=max_depth,
        max_breadth=max_breadth,
        limit=limit,
        allow_external=allow_external,
        include_images=include_images,
        include_usage=include_usage,
        timeout=timeout,
    )
    if instructions:
        kwargs["instructions"] = instructions
    if select_paths:
        kwargs["select_paths"] = select_paths
    if select_domains:
        kwargs["select_domains"] = select_domains
    if exclude_paths:
        kwargs["exclude_paths"] = exclude_paths
    if exclude_domains:
        kwargs["exclude_domains"] = exclude_domains
    try:
        result = key_mgr.call_with_fallback("map", **kwargs)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_research_create",
    description="创建 Tavily 深度研究任务。多 API Key 自动轮换。",
)
def tavily_research_create(
    input: str,
    model: str = None,
    output_schema: dict = None,
    stream: bool = False,
    citation_format: str = "numbered",
    timeout: float = None,
) -> str:
    kwargs = dict(
        input=input,
        stream=stream,
        citation_format=citation_format,
    )
    if model:
        kwargs["model"] = model
    if output_schema:
        kwargs["output_schema"] = output_schema
    if timeout is not None:
        kwargs["timeout"] = timeout
    try:
        result = key_mgr.call_with_fallback("research", **kwargs)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_research_get",
    description="查询 Tavily 深度研究任务状态/结果。多 API Key 自动轮换。",
)
def tavily_research_get(request_id: str) -> str:
    try:
        result = key_mgr.call_with_fallback("get_research", request_id=request_id)
        return ok_result(result)
    except Exception as e:
        return err_result(str(e))


@mcp.tool(
    name="tavily_usage",
    description="查询 Tavily 使用量/额度。多 API Key 自动轮换。",
)
def tavily_usage() -> str:
    try:
        # Tavily Python SDK 当前未暴露显式 usage 方法；这里回退为直接调用 REST 接口。
        if not key_mgr.keys:
            raise RuntimeError("未配置 Tavily API Key。请设置 TAVILY_API_KEY_1 环境变量。")

        import urllib.request

        start = key_mgr._last_successful_index
        last_error = None
        for offset in range(len(key_mgr.keys)):
            idx = (start + offset) % len(key_mgr.keys)
            key = key_mgr.keys[idx]
            try:
                req = urllib.request.Request(
                    "https://api.tavily.com/usage",
                    headers={"Authorization": f"Bearer {key}"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8", "ignore"))
                key_mgr._last_successful_index = idx
                return ok_result(data)
            except Exception as e:
                last_error = e
                status = key_mgr._extract_status(e)
                err_str = str(e).lower()
                if status == 429 or status == 432 or "rate limit" in err_str or "quota" in err_str:
                    continue
                continue
        raise RuntimeError(f"所有 Tavily Key 查询 usage 失败：{last_error}")
    except Exception as e:
        return err_result(str(e))


if __name__ == "__main__":
    mcp.run(transport="stdio")
