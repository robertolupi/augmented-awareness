import asyncio
import sys

from fastmcp.client.transports import StdioTransport
from pydantic_ai import Agent, UsageLimits
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from aww.consult import Consultation, bound_result, excerpt, read_only


def test_failed_attempt_and_reset():
    async def respond(messages, info):
        if messages[-1].parts[0].content == "fail":
            raise ValueError("private details")
        yield str(len(messages))

    async def run():
        session = Consultation(Agent(FunctionModel(stream_function=respond)))
        assert (await session.ask("first"))["answer"] == "1"
        failure = await session.ask("fail")
        assert "ValueError" in failure["error"]
        assert await session.inspect_trace() == failure
        assert (await session.inspect_trace(1))["answer"] == "1"
        assert (await session.ask("continue"))["answer"] == "3"
        assert (await session.ask("new", fresh=True))["answer"] == "1"
        assert "error" in await session.inspect_trace(2)

    asyncio.run(run())


def test_validation_and_fixture_evidence():
    async def respond(messages, info):
        assert [tool.name for tool in info.function_tools] == ["read_tasks"]
        if len(messages) == 1:
            yield {0: DeltaToolCall("read_tasks", "{}")}
        elif len(messages) == 3:
            yield {0: DeltaToolCall("read_tasks", '{"day":"2026-01-05"}')}
        else:
            yield "done"

    async def run():
        transport = StdioTransport(sys.executable, ["tests/consult_fixture.py"])
        candidate = MCPToolset(transport, process_tool_call=bound_result)
        async with Agent(
            FunctionModel(stream_function=respond),
            toolsets=[candidate.filtered(read_only)],
        ) as agent:
            session = Consultation(agent)
            answer = await session.ask("reading")
            assert answer.get("answer") == "done", await session.inspect_trace()
            invalid, valid = (await session.inspect_trace())["calls"]
            assert "day" in invalid["error"]
            assert valid["result"].count("Read Atlas") == 2
            assert "Read Light" not in valid["result"]

    asyncio.run(run())


def test_excerpt():
    assert "private" not in excerpt({"token": "private", "env": {"A": "private"}})
    assert excerpt("hello", 2) == "he [truncated]"


def test_named_servers_from_toml(tmp_path, monkeypatch):
    from pathlib import Path
    from aww.config import Settings
    from aww.consult import consultation_toolsets

    config = tmp_path / "aww.toml"
    fixture = Path("tests/consult_fixture.py").resolve()
    config.write_text(
        f"""
[consult_servers.first]
command = "{sys.executable}"
args = ["{fixture}", "--omit"]

[consult_servers.second]
command = "{sys.executable}"
args = ["{fixture}"]
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(config))

    async def respond(messages, info):
        assert {tool.name for tool in info.function_tools} == {
            "first_read_tasks", "second_read_tasks"
        }
        yield "ok"

    async def run():
        agent = Agent(
            FunctionModel(stream_function=respond),
            toolsets=consultation_toolsets(Settings()),
        )
        async with agent:
            result = await Consultation(agent).ask("list tools")
            assert result.get("answer") == "ok", result

    asyncio.run(run())


def test_trace_identifies_usage_limit():
    async def respond(messages, info):
        yield {0: DeltaToolCall("lookup", "{}")}

    async def run():
        agent = Agent(FunctionModel(stream_function=respond))

        @agent.tool_plain
        def lookup() -> str:
            return "ok"

        for name in ("request_limit", "tool_calls_limit"):
            session = Consultation(agent, limits=UsageLimits(**{name: 1}))
            await session.ask("look up")
            trace = await session.inspect_trace()
            assert f"{name} of 1" in trace["error"]

    asyncio.run(run())
