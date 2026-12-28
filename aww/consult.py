"""Single-conversation MCP harness for testing a trusted read-only candidate."""

import asyncio
import json
import re
from contextlib import asynccontextmanager

from fastmcp.client.transports import StdioTransport
from mcp.server.mcpserver import MCPServer
from pydantic_ai import Agent, UsageLimitExceeded, UsageLimits
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import FunctionToolCallEvent, FunctionToolResultEvent

from aww.config import Settings, create_model


def excerpt(value, limit=2000):
    data = value if isinstance(value, str) else json.dumps(value, default=str)
    data = re.sub(
        r'(?i)("(?:[^"]*(?:token|password|secret|api_key|authorization)|env|environment)"\s*:\s*)("(?:\\.|[^"\\])*"|\{.*?\})',
        r'\1"[redacted]"',
        data,
        flags=re.S,
    )
    data = re.sub(r"(?i)Bearer\s+\S+", "Bearer [redacted]", data)
    return data[:limit] + (" [truncated]" if len(data) > limit else "")


async def bound_result(ctx, call, name, args):
    return excerpt(await call(name, args), 12000)


def read_only(ctx, tool):
    annotations = (tool.metadata or {}).get("annotations") or {}
    return annotations.get("readOnlyHint") is True


class Consultation:
    def __init__(self, agent, timeout=120, *, limits=None):
        self.agent = agent
        self.timeout = timeout
        self.limits = limits or UsageLimits(request_limit=10, tool_calls_limit=8)
        self.history = []
        self.turns = []
        self.lock = asyncio.Lock()

    async def ask(self, question: str, fresh: bool = False) -> dict:
        """Ask the candidate model. Set fresh to discard history and traces."""
        async with self.lock:
            if fresh:
                self.history.clear()
                self.turns.clear()
            calls = []
            turn = {"turn": len(self.turns) + 1, "calls": calls}
            self.turns.append(turn)
            pending = {}

            async def capture(ctx, events):
                async for event in events:
                    if isinstance(event, FunctionToolCallEvent):
                        part = event.part
                        record = {
                            "name": part.tool_name,
                            "arguments": excerpt(part.args),
                        }
                        calls.append(record)
                        pending[part.tool_call_id] = record
                    elif isinstance(event, FunctionToolResultEvent):
                        part = event.part
                        key = "result" if part.outcome == "success" else "error"
                        pending[part.tool_call_id][key] = excerpt(part.content)

            try:
                async with asyncio.timeout(self.timeout):
                    result = await self.agent.run(
                        question,
                        message_history=self.history.copy(),
                        event_stream_handler=capture,
                        usage_limits=self.limits,
                    )
                self.history = result.all_messages()
                turn["answer"] = excerpt(result.output, 12000)
            except UsageLimitExceeded as exc:
                turn["error"] = f"UsageLimitExceeded: {exc}"
            except Exception as exc:
                turn["error"] = type(exc).__name__ + " during consultation"
            return {**turn, "calls": [call["name"] for call in calls]}

    async def inspect_trace(self, turn: int | None = None) -> dict:
        """Inspect a numbered attempt or the latest attempt, including failures."""
        async with self.lock:
            if turn is None:
                turn = len(self.turns)
            if not 1 <= turn <= len(self.turns):
                return {"error": "No such turn"}
            return self.turns[turn - 1]


def consultation_toolsets(settings: Settings):
    # A one-off command overrides the configured servers for fixture runs.
    if settings.consult_command:
        command, *args = settings.consult_command
        return [candidate_tools(command, args)]
    if not settings.consult_servers:
        raise ValueError("Configure [consult_servers.NAME] in aww.toml")
    return [
        candidate_tools(server.command, server.args).prefixed(name)
        for name, server in settings.consult_servers.items()
    ]


def candidate_tools(command, args):
    candidate = MCPToolset(StdioTransport(command, args), process_tool_call=bound_result)
    return candidate.filtered(read_only)


def main():
    settings = Settings()
    agent = Agent(
        create_model(settings.consult_model),
        instructions="Use the available tools for factual questions. Preserve distinct items and report missing evidence.",
        toolsets=consultation_toolsets(settings),
    )
    session = Consultation(
        agent,
        limits=UsageLimits(
            request_limit=settings.consult_request_limit,
            tool_calls_limit=settings.consult_tool_calls_limit,
        ),
    )

    @asynccontextmanager
    async def lifespan(server):
        async with agent:
            yield {}

    server = MCPServer("aww-consult", lifespan=lifespan)

    @server.tool()
    async def ask(question: str, fresh: bool = False) -> dict:
        """Continue the consultation or clear the conversation with fresh=true."""
        return await session.ask(question, fresh)

    @server.tool()
    async def inspect_trace(turn: int | None = None) -> dict:
        """Inspect a numbered attempt or the latest attempt, including failures."""
        return await session.inspect_trace(turn)

    server.run()


if __name__ == "__main__":
    main()
