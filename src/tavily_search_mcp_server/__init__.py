"""Tavily MCP Server — 多 API Key 自动轮换搜索"""

from .server import mcp


def main():
    """启动 MCP server（stdio 模式）"""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
