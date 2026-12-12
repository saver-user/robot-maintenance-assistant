"""Model Context Protocol (MCP) server for robot-maintenance-assistant."""

from src.mcp.server import MCPServer, serve_stdio

__all__ = ["MCPServer", "serve_stdio"]
