import unittest

from mcp.types import Tool, ToolAnnotations

from smoke_mcp import parse_tool_arguments, select_read_only_tool


class TestMcpHarness(unittest.TestCase):
    def test_parse_nonempty_object_arguments(self):
        self.assertEqual(parse_tool_arguments('{"query":"active model"}'), {"query": "active model"})

    def test_parse_empty_object_arguments(self):
        self.assertEqual(parse_tool_arguments("{}"), {})

    def test_rejects_invalid_or_non_object_arguments(self):
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            parse_tool_arguments("{")
        with self.assertRaisesRegex(ValueError, "JSON object"):
            parse_tool_arguments("[]")

    def test_selects_tool_advertising_read_only_hint(self):
        tool = Tool(
            name="read_model",
            inputSchema={"type": "object"},
            annotations=ToolAnnotations(readOnlyHint=True),
        )
        self.assertIs(select_read_only_tool([tool], "read_model"), tool)

    def test_rejects_missing_or_not_read_only_tool(self):
        tool = Tool(name="edit_model", inputSchema={"type": "object"})
        with self.assertRaisesRegex(ValueError, "not listed"):
            select_read_only_tool([tool], "read_model")
        with self.assertRaisesRegex(ValueError, "readOnlyHint=true"):
            select_read_only_tool([tool], "edit_model")


if __name__ == "__main__":
    unittest.main()
