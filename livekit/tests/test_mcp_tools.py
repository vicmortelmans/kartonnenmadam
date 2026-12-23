import unittest

from mcp.types import CallToolResult, TextContent

from livekit.agents.llm.mcp import MCPToolResultContext

from host.mcp_tools import _searxng_base, _short_web_result


class McpToolTests(unittest.TestCase):
    def test_searxng_base_strips_search_path(self) -> None:
        self.assertEqual(
            _searxng_base("http://127.0.0.1:8890/search/"),
            "http://127.0.0.1:8890",
        )
        self.assertEqual(_searxng_base(""), "http://127.0.0.1:8890")

    def test_web_result_is_bounded(self) -> None:
        context = MCPToolResultContext(
            tool_name="fetch",
            arguments={},
            result=CallToolResult(
                content=[TextContent(type="text", text="x" * 5000)]
            ),
        )
        result = _short_web_result(context)
        self.assertLessEqual(len(result), 4024)
        self.assertIn("afgekapt", result)


if __name__ == "__main__":
    unittest.main()
