# Augmented Awareness

A tool to summarize insights from journal entries in an Obsidian vault.

See AGENTS.md for more information.

## Read-only MCP server

Launch `.venv/bin/aww-mcp --config /absolute/path/to/profile.toml --profile reflection` after `uv sync`. See the [sample policy and tool examples](doc/python-mcp-design.md#run-the-stdio-server) and [LM Studio profiles](doc/lm-studio/README.md). The Python server replaces `journal mcp`. The Go CLI and TUI remain available for interactive use.

## Retrospective context

With a tool-capable model, set `follow_links = true` in `aww.toml` for direct wikilinks and `retro_tools = true` for tasks, enclosing plans, the preceding review, logged minutes and numeric daily metrics. Both options default to off. Set `journal_section` to your time log heading if it differs from `Journal and events`. The [Obsidian plugin](obsidian-plugin/README.md) combines both options under **Retrospective tools**.

The model chooses which evidence to request. Each review allows eight model turns and twelve read-only calls, with results truncated after 8,000 characters per call. Retrieved text goes to the selected provider. Historical reviews read the current versions of notes. Regenerate cached reviews to pick up changes to linked notes or plans.

Direct links can include future dates. A link such as `[[Y2027#Horizons of Focus|Plans]]` grants access to that section and its subsections. Automatic goal lookups select planning headings such as Weekly Goals, Important Projects, Priorities, Intentions and Horizons of Focus. An unrecognized heading may leave a plan out. Missing time logs and checkboxes leave activity unknown.

With tools enabled, retrospective frontmatter includes `tool_calls` with tool names and source paths, plus linked targets or metric names where applicable. These records show what the tools consulted. They omit note text and do not establish which evidence the model used.

For demo, see:

- README.awareness.md for example results on my own journal, focused on self-awareness and philosophy;
- demo_vault for a demo based on von Goethe's book "The Sorrows of Young Werther";

Blog posts at https://rlupi.com/series/aww
