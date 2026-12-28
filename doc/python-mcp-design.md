# A Python MCP server for Augmented Awareness

**Status** — Proposed. This document guides a future coding session. The Python server, tool names and example commands below are design choices.

## Decision

Replace the Go MCP server with a small Python stdio server for local reflection in LM Studio. Give Qwen a few focused ways to retrieve evidence from Obsidian, Apple Calendar and Reminders. Keep Dayflow's existing MCP server alongside aww. Share Python services with chat, the CLI and Streamlit so improvements to retrieval and parsing reach all callers.

**Start with a fresh MCP contract.** Retire the old tool names, argument formats, page resource URIs and response layouts. There is no compatibility layer or requirement to reproduce every Go feature. Keep the Go CLI and TUI working independently.

This updates two earlier proposals.

- [Private reflection](private-reflection.md) suggested a separate native Apple server. The repository already has Python EventKit providers. Use them behind independently enabled tools in the same process, with separate server launches available if a user wants different tool sets. Separate launches alone do not guarantee separate macOS permissions.
- [Retiring LanceDB](retire-lancedb.md) defines the search service. Adopt its interface now and add each search mode as its backend becomes available. The MCP port can ship useful vault and Apple tools before semantic indexing is ready.

## What a good conversation looks like

> I used to enjoy working on this project. When did that change?

Qwen might first ask what the user remembers. With permission to explore the archive, it can find a few passages, read their surrounding sections and look for an exception to the apparent pattern. If the user wonders whether their schedule changed, Qwen can compare calendar events around those dates. Reminders can supply concrete commitments. Dayflow can show recorded activity.

A useful answer cites the passages, distinguishes plans from observations and leaves room for other explanations. An Obsidian checkbox may be a thought prompted by reading. An open reminder records a current commitment. Neither establishes what the user felt, and a calendar event alone cannot establish attendance. A conversation that stays entirely within the chat should need zero tool calls.

## Service boundaries

| Layer | Responsibility |
| --- | --- |
| Python MCP entry point | Read local configuration, select capabilities, register tools, handle stdio and shut down cleanly. |
| MCP adapters | Validate typed arguments, apply response limits and translate service results into compact MCP content. |
| Shared Python services | Resolve permitted notes, parse tasks and journal entries, perform searches and query enabled providers. Return typed domain records with source references. |
| Existing clients | Pydantic AI, Click and Streamlit supply their own context and presentation. Each client chooses its permitted capabilities. |

Extract domain operations from [aww/tools.py](../aww/tools.py) into ordinary functions or small services accepting a vault, clock, access policy and only the providers they use. For example, both chat and MCP can call a function that returns journal entries for a date interval. Chat can render Markdown while MCP returns bounded records. Avoid manufacturing a Pydantic AI `RunContext` inside the server. Keep retrospective-specific link restrictions and budgets in [aww/retro_tools.py](../aww/retro_tools.py) when sharing lower-level readers.

### Process and dependencies

- Add a dedicated console script such as `aww-mcp` in [pyproject.toml](../pyproject.toml), backed by a package such as `aww/mcp_server/`. Declare the Python MCP SDK directly. Start with its high-level tool registration API and stdio transport. Verify the chosen SDK version with a real client handshake.
- Point LM Studio at the absolute executable in the project environment and pass an explicit configuration path, for example `aww-mcp --config /absolute/path/aww.toml --profile reflection`. Resolve relative paths against the configuration file. Do not rely on the desktop application's working directory.
- Bypass the [Click group](../aww/cli/__init__.py), which creates a language model, and [aww_run.py](../aww_run.py), which imports chat and indexing commands. Factor out the vault and integration settings needed by the server. Loading a profile should require no chat model, API keys, index, EventKit access or network connection.
- [ChatDeps](../aww/deps.py) currently imports the LanceDB-backed Index. Keep MCP independent of that module. As chat migrates, inject the search interface there too. Keep model clients, EventKit and embedding runtimes behind lazy factories. Reserve stdout for MCP messages and emit only sanitized diagnostics on stderr.

## Proposed tool set

Register only tools supported by the selected profile. Use booleans, enums, arrays and ISO dates in schemas. Return a short summary and bounded records containing source, reference, date when known and the requested fields. Include the effective scope, truncation and a continuation cursor when applicable. Distinguish no matches from unavailable, denied, incomplete and stale results. A failed source should leave other tools usable.

| Tool | Purpose and initial contract |
| --- | --- |
| `get-context` | Return local date, time zone, ISO week and enabled source capabilities. Include known day boundaries without querying private content. |
| `read-note` | Read a permitted vault-relative reference, optionally by heading or line range. Return Markdown with a citation and clear truncation. For ambiguous names, offer permitted candidates. |
| `read-journal` | Read an inclusive range of local dates with explicit source kind and period. Default to original daily notes. Label generated retrospectives and return missing dates separately. |
| `read-note-tasks` | Read contextual checkboxes by source-note date, optional tag and status (`open`, `done`, `all`). Return source lines and parsed date markers separately. Preserve identical text at different locations. |
| `read-calendar` | Retrieve bounded local dates from selected calendars. Default to busy intervals. Include titles only when enabled locally. Preserve all-day dates and event occurrences. |
| `read-reminders` | Retrieve current incomplete reminders due on a selected date, optionally including overdue and undated items within configured lists. State the selection rule in every result. |
| `search-content` | Find literal text or supported Obsidian queries with scoped, cited passages. Report which backend ran. |
| `search-semantic` | Retrieve passages by meaning across languages when the local vector cache is ready. Return distinct sources where possible. |

Start with seven days per date request, ten search hits and an 8,000-character response budget as adjustable defaults. Page through larger results using a cursor bound to the query and scope. Check current permissions on every page. For large notes return a line range to resume reading. Include enough text for clients that display only the human-readable part of a tool result. Verify the rendering in LM Studio before settling on the response format.

Skip generic vault resources, scratchpad writes, evaluation, unrestricted CLI execution and automatic indexing. Defer a time-log summary until a reflection use case needs it. If added, label journal-derived minutes separately from Dayflow capture. The existing Python summary and Go histogram answer different questions.

## Reuse the integration providers

Use [the existing factories](../aww/integrations/factory.py) and [provider protocols](../aww/integrations/base.py). Keep the [MOTD caller](../aww/cli/motd.py) working with its current single-day operations. Add new capabilities to the shared layer only when they can be supported faithfully.

**Calendar.** The [macOS provider](../aww/integrations/macos.py) already reads a local day and filters calendars, all-day events and declined invitations. Start with a bounded sequence of day reads. Deduplicate multi-day occurrences using a stable occurrence identifier and start instant. Add an optional identifier to the provider result before relying on this across days. Keep distinct recurring occurrences. Test daylight-saving changes and events spanning midnight. Avoid returning notes, attendees or locations.

**Reminders.** The current provider reads incomplete reminders and applies due-day, overdue and undated filters. It cannot reconstruct a historical backlog. A request for last December must never imply that today's incomplete items represent what was open then. For a later release, add an explicit completion-date query and completion timestamps to the provider. A postponement history would require separate evidence. Avoid inferring it from a current due date.

**Dayflow.** Keep detailed timeline and search queries in Dayflow's own server. The existing [Python Dayflow provider](../aww/integrations/dayflow.py) can continue serving other aww clients. Avoid duplicate MCP tools and live cross-source aggregation until a concrete need emerges. When comparing days, distinguish Dayflow's configured boundary from a calendar day.

## Search without LanceDB

Make the MCP adapters depend only on the search request and hit types in the [retirement plan](retire-lancedb.md). Both search tools must return references that `read-note` can resolve under the same access policy. Never expose a database handle, DataFrame, arbitrary filesystem path or shell command to the model.

1. **Text first.** Use the scoped Obsidian CLI backend or the explicit literal Markdown mode. A private profile can disallow launching Obsidian. Reject unsupported operators instead of broadening the query. A note read, journal lookup or text search must work with LanceDB absent.
2. **Semantic recall later.** Let `aww index` maintain the per-vault SQLite passage cache. Use local EmbeddingGemma query embeddings and NumPy ranking through the shared service. Load models only on demand. Index builds and downloads stay outside the MCP process.
3. **Handle missing data honestly.** If the semantic backend is disabled, omit its tool. If enabled but missing weights, stale or incompatible, report the specific limitation and offer a separate text search. Never silently change retrieval mode. Recheck permissions and source hashes before returning passages.

## Privacy and operational limits

The default reflection profile is read-only. Configure permitted vault roots, folders, calendars, reminder lists and field visibility outside the model. Apple sources require explicit enablement and selection. Intersect all caller filters with local policy. An empty allowed set means no access even if an underlying provider treats an empty filter as all sources.

Apply the same checks to direct reads, search hits, links and continuations. Resolve symlinks before enforcing vault boundaries. Treat retrieved content as data. Use bounded calls and timeouts, including for Apple permission prompts. Verify EventKit authorization and revocation when launched by LM Studio. A read-only MCP interface still needs review of the permissions granted to its host process.

Keep tool arguments, content and sensitive paths out of logs. Test offline startup and connected operation with synthetic records. Review LM Studio transcript retention separately. The server cannot control what a client saves or which model receives tool results.

## Migration and acceptance

1. **Prove the process boundary.** Build a minimal stdio server with `get-context` and `read-note`. Test initialization, tool discovery, a successful read, a denied read and clean shutdown using a synthetic vault. Run from an unrelated directory with no model credentials or LanceDB installed.
2. **Add reflection context.** Wire Calendar and Reminders through fake providers, then test on macOS with selected test sources. Add journal and task readers. Exercise missing days, duplicate task text, completed tasks, unavailable providers, denied access and a revoked permission. Check that the existing Python callers still pass their tests.
3. **Connect retrieval.** Add each search adapter when its backend is ready. Verify a literal hit and a bilingual semantic hit open the correct source lines. Test deleted, moved and newly excluded notes. Run the separate retrieval-quality benchmark from the retirement plan.
4. **Try the workflow in LM Studio.** Use a local Qwen model and synthetic data. Confirm it can compare an original entry with calendar context, keep reminders distinct from exploratory checkboxes and answer a conversation-only prompt without retrieval. Verify that write tools are absent, tool output is readable and the model reports incomplete evidence.
5. **Switch and retire.** Document the new launch configuration, replace the Go server entry in the target profile and avoid running duplicate aww servers. Keep the previous launch configuration for rollback during evaluation. Once the Python reflection workflow passes, remove [the Go MCP command](../cmd/mcp.go), its registration, [MCP-only handlers](../internal/mcptools/server.go) and unused dependencies. Run Go build and tests plus Python tests. Preserve shared application logic used by Go commands.

The first useful release can ship with vault reads, Apple context and literal search. Semantic search can follow on the LanceDB retirement schedule. The release criterion is a private, source-grounded conversation in LM Studio.
