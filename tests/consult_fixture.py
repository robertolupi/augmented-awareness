import sys
from datetime import date
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

server = MCPServer("reading")


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def read_tasks(day: date, include_completed: bool = False) -> list[str]:
    """List reading ideas on a date, optionally including completed items."""
    if day != date(2026, 1, 5):
        return []
    items = [
        "History: [ ] Read Atlas",
        "Science: [ ] Read Atlas",
        "Art: [ ] Read Color",
    ]
    if "--omit" in sys.argv:
        items.pop(1)
    if include_completed:
        items.append("Art: [x] Read Light")
    return items


if __name__ == "__main__":
    server.run()
