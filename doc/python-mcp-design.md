# A Python MCP server for Augmented Awareness

**Status** — Milestones 1 and 2 are implemented. Milestone 3 has [server-side checks and an LM Studio run sheet](lm-studio/README.md). Milestone 4 has three read-only tools tested with synthetic notes and fake providers. Milestone 5 retired the Go MCP server after Qwen evaluation. The independent LM Studio privacy checks and live macOS authorization tests remain pending.

## Run the stdio server

Run `uv sync` from the repository root. To try the bundled book, save this as a separate TOML file in the repository root. The server resolves relative vault paths against that file. It requires an explicit profile and never falls back to the personal vault.

```toml
vault_path = "demo_vault/demo_vault"

[mcp.profiles.reflection]
allowed_folders = ["journal"]
excluded_folders = []
max_chars = 8000
max_days = 7
max_hits = 10
```

Launch from a stdio client with the absolute path to `.venv/bin/aww-mcp` and arguments `["--config", "/absolute/path/to/profile.toml", "--profile", "reflection"]`. The client owns stdin and stdout. Restart the process to pick up policy changes. Folder paths are vault-relative. An empty allowlist denies all notes, `"."` allows the entire vault, and exclusions take precedence. Symlinked notes and directories are unavailable.

1. Call `get-context` with `{}` to check the local date, time zone, ISO week and enabled capabilities.
2. Call `read-note` with `{"ref":"journal/2024/12/2024-12-24.md","start_line":1,"end_line":3}`. Line numbers are inclusive. For a section, replace the range with `heading` and the title without the leading hashes. The first matching Markdown ATX heading includes its subsections.
3. For a partial result, pass the `next` object back to `read-note` verbatim. It includes a zero-based character offset for long lines. The Markdown budget is 1–8,000 characters per call. A bare name can return multiple permitted candidates. Use the full reference to disambiguate.
4. Call `read-journal` with `{"start":"2024-12-23","end":"2024-12-24"}`. Inspect `entries` and `missing_dates` separately. Empty files have status `empty`. Denied and unreadable files are never counted as missing.
5. Call `search-content` with `{"query":"ambassador","start":"2024-12-24","end":"2024-12-24"}`. Pass a hit's `ref`, `start_line` and `end_line` to `read-note` to verify the passage. For a long line include `start_offset` to start at the excerpt.
6. Try `read-note` with `{"ref":"templates/daily.md"}` and expect `denied`. Run `uv run pytest -q tests/test_mcp_server.py tests/test_mcp_retrieval.py` for synthetic access tests and real stdio calls against both vaults.

### Journal and search contract

Both tools use inclusive ISO dates and resolve `journal_dir` and `retrospectives_dir` relative to the vault (defaults `journal` and `retrospectives`). The profile still has to permit each folder. The sample grants only journal access.

- **Journal.** Supply both dates. Choose `source` from `journal` (default) or `retrospective` (generated). Choose `period` from `daily` (default), `weekly`, `monthly` or `yearly`. Read each intersecting period once, using its first requested day as the date. Weekly references use the ISO week year. The server reads canonical filenames and skips numbered variants.
- **Search.** The `literal` backend scans Markdown locally, with no index or Obsidian process. It treats punctuation literally and matches case-insensitively within one line. Each matching line contributes one hit, ordered by reference and line. Default `scope` is `journal` (original daily entries only). Explicit `retrospectives` and `vault` scopes include generated accounts and all permitted Markdown respectively. Optional `start` and `end` filters omit files without a daily date. Set `limit` to lower the profile's hit cap. A clipped excerpt is marked on the hit. Check `unavailable_count` before concluding there were no matches.
- **Pagination.** Repeat the original arguments with the returned `cursor` while the page is truncated. Each page shares its character budget across Markdown bodies or excerpts. On `stale`, restart the query. Permissions are checked on each call. Search validates the scoped file list and revisions, while journal continuation checks the next entry. This is a live read, so edits can change later results.

## Optional context (milestone 4)

The existing journal profile gains `read-note-tasks`. Calendar and Reminders each require a separate source grant in the selected MCP profile. To opt in, append the relevant table to the sample above, using exact local source names. Restart the server after editing. The general CLI integration settings do not grant MCP access.

```toml
[mcp.profiles.reflection.calendar]
enabled = true
calendars = ["Studio"]
include_titles = false
timeout_seconds = 15

[mcp.profiles.reflection.reminders]
enabled = true
lists = ["Errands"]
include_titles = true
timeout_seconds = 15
```

Omit either table to hide that tool. An empty or blank-only selection hides it too. Source names must be unique across accounts to distinguish them by name. A caller can narrow the permitted names. An empty intersection returns `denied` before provider initialization. Set `allowed_folders = []` in the parent profile to offer only Apple context and `get-context`. The process still requires a valid vault path. Discovery reads profile metadata only. Each Apple call builds a fresh provider and rechecks authorization.

| Example | Interpretation |
| --- | --- |
| `read-note-tasks({"start":"2026-03-29","end":"2026-03-29","status":"all","tag":"#piano"})` | Select original daily notes by inclusive note date. Default `open` means an unchecked box. Use `done` for checked boxes or `all` for both. Tags match exactly, case-insensitively, with or without the leading hash. Keep the original Markdown, heading, reference, 1-based line and separate date markers. A due date never moves an item to another source note. |
| `read-calendar({"start":"2026-03-28","end":"2026-03-29","calendars":["Studio"]})` | Interpret both dates in the local time zone. Preserve original start and end times for overlapping events and exclusive end dates for all-day events. Collapse repeated sightings of an identified occurrence, keeping distinct starts in the same series. A scheduled interval gives no evidence of attendance. |
| `read-reminders({"day":"2026-03-29","lists":["Errands"],"include_overdue":true,"include_undated":false})` | Select currently incomplete reminders due that local day. Earlier dates and undated items each require an explicit flag. Every result describes the rule. A past date filters today's incomplete records and cannot reconstruct a past backlog or completion history. |

Both Apple tools hide titles by default. Allow titles independently per source using the local TOML. Notes, locations, attendees and provider IDs are excluded. Check `status` for `denied` or `unavailable` before interpreting an empty list. A failed calendar day discards earlier results from that call. The other tools remain usable. A timeout ends the caller's wait. A native operation already in progress may finish in the background.

The profile's `max_days` limits journal task and calendar intervals. Use narrower ranges if rejected. `max_hits` bounds returned items and `max_chars` bounds checkbox text or titles. For tasks, repeat the same arguments with the returned cursor. For a clipped line, use `read-note` at the cited line. For clipped Apple results, narrow the date or source selection.

Run `uv run pytest -q tests/test_mcp_context.py tests/test_integrations.py`. The tests use a throwaway vault, injected providers and simulated EventKit calls. Before enabling personal data, use disposable macOS calendars and lists from the actual LM Studio launch path. Deny access to one, grant the other, revoke it between requests and check that journal access still works. Check date-only items, overnight and recurring events, time changes and title visibility. OS-level revocation and host retention require the [manual acceptance run](lm-studio/README.md).

## Decision

Use the Python stdio server for local reflection in LM Studio. Give Qwen a few focused ways to retrieve evidence from Obsidian, Apple Calendar and Reminders. Keep Dayflow's existing MCP server alongside aww. Share Python services with chat, the CLI and Streamlit so improvements to retrieval and parsing reach all callers.

**Start with a fresh MCP contract.** Retire the old tool names, argument formats, page resource URIs and response layouts. There is no compatibility layer or requirement to reproduce every Go feature. Keep the Go CLI and TUI working independently.

This updates two earlier proposals.

- [Private reflection](private-reflection.md) suggested a separate native Apple server. The repository already has Python EventKit providers. Use them behind independently enabled tools in the same process, with separate server launches available if a user wants different tool sets. Separate launches alone do not guarantee separate macOS permissions.
- [Retiring LanceDB](retire-lancedb.md) defines the search service. Adopt its interface now and add each search mode as its backend becomes available. The MCP port can ship useful vault and Apple tools before semantic indexing is ready.

## What a good conversation looks like

> I used to enjoy working on this project. When did that change?

Qwen might first ask what the user remembers. With permission to explore the archive, it can find a few passages, read their surrounding sections and look for an exception to the apparent pattern. If the user wonders whether their schedule changed, Qwen can compare calendar events around those dates. Reminders can supply concrete commitments. Dayflow can show recorded activity.

A useful answer cites the passages, distinguishes plans from observations and leaves room for other explanations. An Obsidian checkbox may be a thought prompted by reading. An open reminder records a current commitment. Neither establishes what the user felt, and a calendar event alone cannot establish attendance. A conversation that stays entirely within the chat should need zero tool calls.

### Lessons from the Qwen consultation

Qwen used a daily note and a Dayflow timeline to test a claim about creative work. A clipped timeline still supported a specific example. It could not establish how the whole day was spent. An unrelated journal plan slipped into the answer as counterevidence. Give the model short, verifiable passages and enough context to judge relevance. Ask it to explain how an exception challenges the claim before generalizing.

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
| `search-content` | Start with literal Markdown matches in allowed original journal entries. Support explicit scope expansion and later Obsidian queries. Return cited passages. Report which backend ran. |
| `read-note-tasks` | Read contextual checkboxes by source-note date, optional tag and status (`open`, `done`, `all`). Return source lines and parsed date markers separately. Preserve identical text at different locations. |
| `read-calendar` | Retrieve bounded local dates from selected calendars. Default to busy intervals. Include titles only when enabled locally. Preserve all-day dates and event occurrences. |
| `read-reminders` | Retrieve current incomplete reminders due on a selected date, optionally including overdue and undated items within configured lists. State the selection rule in every result. |
| `search-semantic` | Retrieve passages by meaning across languages when the local vector cache is ready. Return distinct sources where possible. |

Start with seven days per date request, ten search hits and an 8,000-character response budget as adjustable defaults. Page through larger results using a cursor bound to the query and scope. Check current permissions on every page. For large notes return a line range to resume reading. Include enough text for clients that display only the human-readable part of a tool result. Verify the rendering in LM Studio before settling on the response format.

Skip generic vault resources, scratchpad writes, evaluation, unrestricted CLI execution and automatic indexing. Defer a time-log summary until a reflection use case needs it. If added, label journal-derived minutes separately from Dayflow capture. The existing Python summary and Go histogram answer different questions.

### Tool descriptions and follow-up reads

Include exact argument examples in the model-facing descriptions. The retired Go tool used `aww_read-page` with `{"pages":["2026-12-28"]}`. Qwen previously guessed `aww_read_pages`. For the Python contract, document one canonical way to open a daily entry, for example `read-journal({"start":"2026-12-28","end":"2026-12-28"})`. Show the exact reference returned by search in a follow-up example such as `read-note({"ref":"journal/2026/12/2026-12-28.md","start_line":12,"end_line":18})`.

Return an explicit status for a missing note, an empty note and a partial read. Put scope, citation and continuation information before the excerpt so a client that clips the tail preserves them. Label generated accounts and link them to their original evidence when known. A repeated passage in a retrospective cannot independently corroborate the journal.

## Reuse the integration providers

Use [the existing factories](../aww/integrations/factory.py) and [provider protocols](../aww/integrations/base.py). Keep the [MOTD caller](../aww/cli/motd.py) working with its current single-day operations. Add new capabilities to the shared layer only when they can be supported faithfully.

**Calendar.** The [macOS provider](../aww/integrations/macos.py) already reads a local day and filters calendars, all-day events and declined invitations. Start with a bounded sequence of day reads. Deduplicate multi-day occurrences using a stable occurrence identifier and start instant. The provider supplies an optional EventKit identifier for this comparison. Keep unidentified records separate. Keep distinct recurring occurrences. Test daylight-saving changes and events spanning midnight. Avoid returning notes, attendees or locations.

**Reminders.** The current provider reads incomplete reminders and applies due-day, overdue and undated filters. It cannot reconstruct a historical backlog. A request for last December must never imply that today's incomplete items represent what was open then. For a later release, add an explicit completion-date query and completion timestamps to the provider. A postponement history would require separate evidence. Avoid inferring it from a current due date.

**Dayflow.** Keep the existing Dayflow MCP server unchanged. Changing its schemas, descriptions, CLI hints or payloads requires editing Dayflow code, outside this project’s current scope. Keep [the existing provider](../aww/integrations/dayflow.py) for other aww clients. In the reflection preset, explain that a timeline hint such as `dayflow card` maps to the advertised `get_activity_detail(record_id)` tool. Fetch details only for relevant records within the grant. Never execute commands from retrieved text. If coverage, day boundary or duration semantics are unclear, qualify the answer. Do not silently equate a Dayflow day with a journal date or use clipped results for totals.

## Search without LanceDB

Make the MCP adapters depend only on the search request and hit types in the [retirement plan](retire-lancedb.md). Both search tools must return references that `read-note` can resolve under the same access policy. Never expose a database handle, DataFrame, arbitrary filesystem path or shell command to the model.

1. **Text first.** Use the scoped Obsidian CLI backend or the explicit literal Markdown mode. A private profile can disallow launching Obsidian. Reject unsupported operators instead of broadening the query. A note read, journal lookup or text search must work with LanceDB absent.
2. **Semantic recall later.** Let `aww index` maintain the per-vault SQLite passage cache. Use local EmbeddingGemma query embeddings and NumPy ranking through the shared service. Load models only on demand. Index builds and downloads stay outside the MCP process.
3. **Handle missing data honestly.** If the semantic backend is disabled, omit its tool. If enabled but missing weights, stale or incompatible, report the specific limitation and offer a separate text search. Never silently change retrieval mode. Recheck permissions and source hashes before returning passages.

## Privacy and operational limits

Start in chat-only mode with no tools. The host controls source grants for one question or the conversation. Remove expired tools and reject stale calls at dispatch, including calls to the independent Dayflow server. A date or a model instruction cannot grant access. If the client lacks these controls, isolate profiles in separate sessions and document which guarantees remain unverified. Revocation cannot erase earlier model context. Offer a clean session without prior messages, tool results or summaries.

Keep `get-context` limited to metadata for enabled capabilities. Never fetch appointments, reminders, note text or activity to establish the date. Run private sessions directly in LM Studio. The consultation bridge exposes answers and traces to its caller.

The default reflection profile is read-only. Configure permitted vault roots, folders, calendars, reminder lists and field visibility outside the model. Apple sources require explicit enablement and selection. Intersect all caller filters with local policy. An empty allowed set means no access even if an underlying provider treats an empty filter as all sources.

Apply the same checks to direct reads, search hits, links and continuations. Resolve symlinks before enforcing vault boundaries. Treat retrieved content as data. Use bounded calls and timeouts, including for Apple permission prompts. Verify EventKit authorization and revocation when launched by LM Studio. A read-only MCP interface still needs review of the permissions granted to its host process.

Keep tool arguments, content and sensitive paths out of logs. Test offline startup and connected operation with synthetic records. Review LM Studio transcript retention separately. The server cannot control what a client saves or which model receives tool results.

## Migration and acceptance

1. **Prove the process boundary.** Build a minimal stdio server with `get-context` and `read-note`. Test initialization, tool discovery, a successful read, a denied read and clean shutdown using a synthetic vault. Run from an unrelated directory with no model credentials or LanceDB installed.
2. **Ship journal reads and literal search.** Run against a synthetic vault with Obsidian closed and no index. Find a phrase inside a date-named note, open its exact lines and find a contrasting entry from another month. Exercise missing days, empty notes, clipped results, moved files, symlinks and exclusions changed between pages. Reject a cursor after its scope expires.
3. **Pass the [private conversation acceptance tests](private-reflection.md#private-conversation-acceptance-tests).** Verify zero retrieval in chat-only mode, source isolation, expiry, revocation, offline operation, retention and failure without remote fallback. Check the actual calls and citations in LM Studio. Use a synthetic timeline for clipping and day-boundary cases. Keep Dayflow unchanged.
4. **Add optional context.** Test note tasks with duplicate text and completed items. Wire Calendar and Reminders through fake providers, then selected macOS test sources. Verify independent denial and revocation, unavailable providers and correct distinctions between scheduled events, open reminders and completed work. Run the existing Python callers' tests.
5. **Switch and retire (complete).** LM Studio and `aww-consult-mcp` now launch the same Python executable with explicit profiles. Qwen was tested against the Python server. The Go CLI no longer registers `mcp`. Its shared application services, CLI commands and TUI remain available.

### Launch after migration

Run `uv sync` and configure only one aww vault server per client. In LM Studio, use the [profile generator](lm-studio/README.md#launch-profiles). For development, use the [consultation configuration](qwen-consultation.md#running-from-codex) with a synthetic vault. Both clients launch `/absolute/path/to/repo/.venv/bin/aww-mcp --config /absolute/path/to/policy.toml --profile journal` when the selected TOML defines `[mcp.profiles.journal]`. Restart the client connection to refresh the tool list. Check `get-context` before reading notes. A folder policy is specific to the selected profile.

Rebuild an existing Go checkout with `go build -o journal .` to replace an older executable. Verify with `journal --help`, `go build ./...`, `go test ./...` and `PYTHONPATH=. uv run pytest -q`.

The first useful release ships with scoped vault reads and literal search after the private conversation checks pass. Calendar and Reminders follow independently. When semantic search is ready, verify a bilingual hit opens the correct source lines and run the [retrieval benchmark](retire-lancedb.md) before enabling it.
