# Model consultation over MCP for aww development
**Status** — MVP implemented. Later iterations are proposals.

### Running from Codex

Run `uv sync` from the repository root. Add one table per trusted stdio server
to your local `aww.toml`. Adjust the executable and policy paths for your machine.

```toml
[consult_servers.dayflow]
command = "/Applications/Dayflow.app/Contents/Helpers/dayflow"
args = ["mcp"]

[consult_servers.aww]
command = "/absolute/path/to/repo/.venv/bin/aww-mcp"
args = ["--config", "/absolute/path/to/repo/tests/fixtures/reflection/profile.toml", "--profile", "journal"]
```

Launch `.venv/bin/aww-consult-mcp` from the repository root. The project Codex
configuration selects `qwen`. Other clients default to `local` unless you set
`consult_model` at the top of `aww.toml`. Restart after configuration changes.
Only tools marked `readOnlyHint=true` are exposed. The table name prefixes
each tool, for example `dayflow_get_daily`. Trust the servers you configure
because they supply their own annotations. Answers and trace excerpts can
contain private information visible to the calling assistant.

For the synthetic acceptance test, set `AWW_CONSULT_COMMAND` to
`[".venv/bin/python", "tests/consult_fixture.py", "--omit"]`. This replaces
all configured servers for that process. Remove `--omit` and restart to
restore the Science entry. Unset the variable to resume normal use.

Each attempt gets a number, including failures. Inspect the latest attempt
with `inspect_trace()`. A failed attempt leaves the previous successful
history available unless the request cleared it with `fresh=true`.
Each run allows 120 seconds. Set `consult_request_limit` (default 10) and
`consult_tool_calls_limit` (default 8) at the top of `aww.toml` to change the
per-turn limits. Failed traces include the limit name and threshold.
Tool output is limited to 12,000 characters for the model and 2,000 for
trace excerpts. The server marks clipped text with `[truncated]`.


## MVP — Ask a model, inspect its calls, ask again

**Goal:** A coding assistant can diagnose one real tool-use failure without operating LM Studio's chat window. Start with one local model, one configured MCP server under test and one conversation in memory.

```text
Coding assistant
  └─ aww-consult-mcp  (one Python process)
       ├─ model calls → LM Studio local endpoint
       └─ MCP client → one read-only candidate server
```

The coding assistant owns the development conversation and edits the code. The Python process serves MCP over stdio, keeps the local model's message history and runs its tool loop. The candidate server can be a separate child process. No additional conversation worker is needed yet.

### Two tools

| Tool | Behavior |
| --- | --- |
| `ask(question, fresh=false)` | Continue the current conversation. Start one if none exists. With `fresh=true`, clear the current history and trace first. Return the answer, turn number and a short list of tool calls. |
| `inspect_trace(turn?)` | Show the selected turn or the latest one. Include tool names, arguments, validation errors and bounded result excerpts. Mark truncation. Never rerun a tool. |

Use the same tool names for every model. Capture calls and results in Python, independently of the model's explanation. Keep the trace and history only for the life of this conversation. Serialize requests. A server restart clears both.

### Implementation scope

1. Add a dedicated stdio entry point, `aww-consult-mcp`. Read one model name and one candidate launch command from local configuration. Reserve stdout for MCP messages. Start with one coding host for the smoke test.
2. Reuse [model configuration](../aww/config.py) and the [Pydantic AI MCP client](https://ai.pydantic.dev/mcp/client/). Create a dedicated agent with only the candidate's read-only tools. The existing [chat factory](../aww/chat.py) adds scratchpad context and built-in tools that could mask defects in the candidate.
3. Pass the previous messages into each run and retain the complete returned history, as in [Streamlit chat](../pages/chat.py). Bound the turn duration, call count and result size. Report failures clearly and keep the last complete turn usable.
4. Return evidence directly to the calling assistant during development. A hosted assistant can receive those excerpts. Exclude credentials and process environment from traces. Keep this server separate from the [private reflection](private-reflection.md) profile.

Use [the Python stdio server](python-mcp-design.md) with the synthetic journal profile above for vault experiments. For the controlled omission test, use the fixture override described above. Omit Dayflow when testing only synthetic records.

### Acceptance test and stopping point

Seed a fixture with three open checkboxes and one completed item. Put two identical descriptions under different headings. Use fixed dates.

```text
ask(question="Which reading ideas were open on 2026-01-05?", fresh=true)
ask(question="Include completed items for the same date.")
inspect_trace(turn=2)
```

Verify that the follow-up retains the date and that the trace identifies what the model requested and what the server actually returned. Introduce a predictable omission in the fixture server, diagnose it from the trace, fix it, **restart the consultation server manually** and repeat. Confirm that a fresh question has no access to the prior conversation.

Stop here if this loop is useful and manual restarts are cheap. No database, worker pool, file watcher, source snapshots, replay engine or new chat UI belongs in the MVP.

## Iteration 1 — Compare models in separate conversations

**Build when** switching models or resetting the conversation destroys context worth keeping.

Keep one Python process. Replace the single history with an in-memory dictionary keyed by opaque conversation ID. A profile selects a model, its settings and the allowed tools. Keep the model fixed for the life of a conversation. Run turns sequentially at first, even when several conversations are open.

- Extend `ask` with `profile?` and `conversation_id?`. Omit the ID to start a new conversation and supply it to continue. This replaces the MVP's `fresh` flag.
- Require the ID on `inspect_trace`. Add `list_conversations()` and `close_conversation(conversation_id)`. Closing discards the in-memory state.
- Compare two profiles using the same questions, fixture, clock and tool definitions. Record the actual served model and settings.

**Done when** alternating questions between A and B preserves each model's history and trace, and closing A leaves B usable. Concurrent inference can wait.

## Iteration 2 — Reload the candidate tools

**Build when** restarting the coding host connection after every Python edit slows development. This can move ahead of iteration 1 if reload friction matters more than model comparisons.

Add `reload_tools()` for the shared candidate server. Finish the current turn, then launch a new process from the working tree. Fetch the complete tool list and rebuild the model-facing tool registrations. Swap in the replacement only after initialization succeeds. If startup fails, report the error and keep the previous process alive. For external servers, reconnect and report that the underlying Python code reload is unverified.

Preserve conversation histories. Mark the reload in each affected trace and label older results with their original revision. Always restart on an explicit request, even if the schema is unchanged. This first version updates **all conversations using that server**. Restart the consultation process manually for edits to its own code.

**Done when** an implementation-only edit changes the next result, added and removed tools appear correctly, and a syntax error leaves the previous server usable.

## Iteration 3 — Save and replay experiments

**Build when** a useful failure needs to survive a restart or become a repeatable comparison.

Reuse [SessionManager](../aww/session_manager.py) serialization and SQLite storage. Keep consultation sessions separate from ordinary chat. Save complete turns, trace events, model settings, prompt, fixture version, tool schemas and source fingerprints including uncommitted changes. Closing releases resources while preserving saved history. Make retention and deletion explicit.

Replay only the original questions in fresh conversations. Compare expected source lines, missed records, invalid calls, unsupported claims and elapsed time. First run the same model against two tool revisions, then two models against the same revision. Keep service-level tests for confirmed parser or provider bugs.

**Done when** an experiment survives a restart and the same two prompts can be replayed against a changed candidate without copying previous answers or tool results.

## Iteration 4 — Isolate workers and pin revisions

**Build when** a conversation must stay on the old code while another adopts an edit, or changes to the consultation agent itself need hot reload.

Keep a stable manager connected to the coding host. Spawn one replaceable worker per active conversation. Each worker owns its agent and candidate processes. Pin local code to a versioned source snapshot so later imports cannot accidentally read edits from the working tree. Store snapshots separately from vaults and credentials.

Extend `reload_tools` with a conversation ID and a target of `tools` or `worker`. Prepare a new generation, restore committed history and swap at a turn boundary. Keep the old generation on failure. Changes to the manager itself still require a restart. Park idle workers and cap simultaneous requests per endpoint.

**Done when** A runs the edited helper while B still runs the original, a worker crash leaves the other conversation intact, and no turn mixes two revisions.

## Optional refinements

Add a file watcher only if explicit reloads become tedious. Add Dayflow as a second server when testing cross-source questions. Add a [CLI](../aww/cli/chat.py) or Streamlit trace viewer only if inspecting calls from the coding assistant proves awkward. Smoke-test additional coding hosts as needed.
