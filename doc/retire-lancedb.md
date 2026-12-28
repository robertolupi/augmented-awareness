# Retiring LanceDB from Augmented Awareness

**Status** — Proposed. This document guides a future implementation. The current index and dependencies remain unchanged.

## Decision

Replace LanceDB with Obsidian CLI for text search and a local SQLite cache of EmbeddingGemma passage vectors for semantic search. Rank vectors with an exact NumPy scan. Keep Markdown as the source of truth. Give Python chat, the CLI, Streamlit and future MCP tools one search interface.

The goal is to support two distinct questions in a [private reflection session](private-reflection.md).

| Question | First retrieval step | What Qwen should receive |
| --- | --- | --- |
| “Where did I write ‘creative routine’?” | Search for the phrase in Obsidian. | Matching lines with locations. |
| “When did planning start getting in the way of creating?” | Compare the question with journal passages, including passages written in Italian. | A few relevant excerpts from different dates with links back to the original notes. |

EmbeddingGemma generates vectors. SQLite stores them. Neither requires Obsidian to be running. Only the Obsidian text search path depends on the desktop application. Keep the Python MCP server and the Apple integrations independent of this migration.

## What changes

[The current index](../aww/rag.py) stores a row per page. Its default search retrieves full-text candidates, then applies a local cross-encoder. The [chat tool](../aww/tools.py) uses that default despite describing semantic recall. [CLI search](../aww/cli/search.py) requests vector retrieval with `--rag`. Both paths rerank candidates. [Incremental indexing](../aww/cli/index.py) uses the newest stored modification time as a global cutoff, which can miss restored files and does not reconcile deletions.

The new design changes the retrieval unit, the model and the ranking method. Measure each search mode against its existing counterpart before removing the old code. In particular, Obsidian's result order may be less useful than the current reranker.

## One Python search interface

Define a small search service independent of Click, Pydantic AI, Streamlit and MCP. Accept a query, explicit mode, optional date range, allowed folders, tags and result limit. Return a list of hits plus the mode used, coverage, truncation and any availability warning. A hit includes a vault-relative path, heading, line range, source kind, optional journal date and a bounded excerpt. Include a score only where meaningful.

Keep the selected vault and maximum access scope in trusted configuration. A request can narrow that scope. Apply it before ranking and again before reading a hit. Distinguish an unavailable backend, a stale index and zero matches. Do not mix lexical and cosine scores or silently change modes.

| Caller | Proposed behavior |
| --- | --- |
| `aww search` | Keep text search as the default. Group hits by path for the existing page listing. Pass excerpts to `--ask` and preserve output options. Document the change from whole pages. |
| `aww search --rag` | Use semantic search. Explain how to build the cache if it is missing. |
| `aww index` | Keep incremental refresh as the default and preserve `--incr` and `--clean`. Report added, changed, removed, unchanged and failed counts. |
| Python chat and Streamlit | Inject the service through [ChatDeps](../aww/deps.py). Keep the existing search tool callable, describe its actual mode and expose semantic search explicitly. Avoid starting a model or opening a database at chat startup. |
| Python MCP | Keep literal `search-content` and add `search-semantic` when ready. Later, `related-entries` can reuse a passage vector and exclude its source note. |

### Text search

Use [Obsidian CLI](https://obsidian.md/help/cli) with an explicit vault, `search:context`, JSON output and bounded results. Invoke it with an argument list, a fixed command and a timeout. Test actual JSON output and [search operators](https://obsidian.md/help/plugins/search) on the supported installation. The CLI limits files, so also cap matches per file and total excerpt length. Resolve returned paths against the configured vault before opening them.

The CLI can launch Obsidian. For headless use or when launching it is undesirable, provide a simple literal Markdown scan over permitted paths. Label this mode and reject unsupported Obsidian operators. Never broaden a failed scoped query. Text search must work without embeddings or an existing index.

### Passage extraction and embeddings

Start with original journal entries and explicitly selected notes. Keep generated retrospectives separately identifiable and exclude them by default in reflection. Split on Markdown headings, group adjacent paragraphs and split oversized blocks at sentence boundaries. Start around 300 tokens with a small overlap only for split blocks. Keep headings and line offsets for citation. Tune passage length against real retrieval errors.

Use [EmbeddingGemma 300M](https://huggingface.co/google/embeddinggemma-300m) as the initial multilingual baseline. Apply its retrieval formats exactly once, accounting for any automatic formatting in the runtime.

- Query input uses `task: search result | query: {question}`.
- Passage input uses `title: {note title and heading} | text: {passage}`.

Start with the existing local Sentence Transformers loading path in [aww/huggingface.py](../aww/huggingface.py). Require pre-provisioned weights and local-only loading for private use. Evaluate LM Studio as an optional embedding provider after verifying model support, prompt handling, offline operation and coexistence with Qwen. Never fall back to a hosted endpoint.

Begin with normalized 768-dimensional float32 vectors. At 50,000 passages the raw matrix occupies about 146 MiB. A normalized query needs one matrix-vector product and a top-k selection. Filter candidates by authorized scope and metadata first, collapse overlapping hits and limit repeats from one note. Use stable path and line ordering to break ties. Measure peak memory including copies. Try batched scans or reduced dimensions with renormalization before adding another database.

### SQLite cache and refresh

Use a separate per-vault database under `data_path/search/`. Keep the old `data_path/index/` untouched. Store only what is needed to retrieve the current source text.

| Record | Contents |
| --- | --- |
| Index generation | Vault identity, schema version, model revision, provider, dimensions, normalization, prompt and chunking versions, scope fingerprint |
| File | Vault-relative path, content hash, source kind, journal date and permitted filter metadata |
| Passage | File reference, ordinal, heading or heading offset, line range, embedding-input hash and vector BLOB |

Enumerate permitted Markdown files on refresh. Compare per-file hashes, reuse vectors for unchanged embedding inputs and update citations when lines move. Reconcile deleted, renamed and newly excluded files after a successful scan. An inaccessible vault or interrupted traversal must never be treated as an empty vault. Commit replacements transactionally. Build a clean or incompatible generation alongside the active one and switch only after validation. Invalidate in-memory matrices on generation changes.

At query time, reject incompatible vectors and recheck the current file hash and permissions before returning an excerpt. Skip stale hits, report incomplete coverage and suggest refresh. Never serve a cached excerpt for a deleted note. Keep the cache outside synced vault folders, restrict local access and treat vectors and metadata as private. Avoid logging queries or content. Document how to remove the cache and any sidecar files.

## Migration and rollback

1. **Capture a baseline.** Create a synthetic bilingual vault with known relevant passages. Record current full-text and vector results, including the reranker, before changing dependencies. Keep private evaluation material out of Git.
2. **Separate callers from LanceDB.** Introduce the shared service and a temporary adapter for the existing index. Move table opening and DataFrame handling out of [tools](../aww/tools.py), [CLI chat](../aww/cli/chat.py), [Streamlit chat](../pages/chat.py) and the search and index commands.
3. **Ship text search first.** Verify Obsidian and literal modes with no local model installed. Then build the SQLite cache directly from Markdown. Rebuild all embeddings because page vectors from the previous model cannot answer passage queries in the new space.
4. **Compare and switch.** During evaluation, allow explicit selection of the old backend. Preserve existing settings until migration is selected. Map local-only and cache settings from [RagConfig](../aww/config.py), document the new model choice and reject unsupported provider settings clearly. Roll back by selecting the old backend or using the prior release with its lockfile and preserved index.
5. **Remove LanceDB.** Delete the temporary adapter, Lance-specific indexing, reranker and test scaffolding. Update [pyproject.toml](../pyproject.toml) and regenerate the lockfile. Declare NumPy directly. Remove direct PyArrow and development PyLance dependencies if no other direct use remains. Allow unrelated transitive dependencies. Preserve the embedding loader used by [tag analysis](../pages/tags_analysis.py). Document opt-in cleanup of the legacy index after the rollback window. No automatic deletion.

## Release criteria

Use the same fixtures, scopes and queries for both implementations. The following are proposed gates, not measured results.

- **Recall.** Label at least 20 queries covering exact phrases, names, Italian and English paraphrases, unrelated topics on one page, and counterexamples from older entries. Compare top-five relevant-source hit rates separately for text and semantic search. Require no regression in either set and inspect every lost match. Check that the returned passage itself supports the answer.
- **Correctness.** Test duplicate filenames, changed headings, backdated files, deletion, rename, exclusions, interrupted refresh and model changes. Every returned citation must resolve to the current permitted passage. Repeat refreshes without changes must perform zero document embeddings.
- **Privacy and failure handling.** Exercise offline indexing and search, missing weights, unavailable Obsidian, incorrect vault, timeouts and denied folders. Verify no remote requests, no excluded excerpts and no raw text in logs. Keep private `--ask` and chat sessions on a verified local model.
- **Performance.** Record cold startup, warm query latency, peak memory, index size and single-note refresh cost on the target Mac. Time query embedding separately from scanning. Compare with the baseline before deciding whether to retain a reranker.
- **Dependency removal.** Run the CLI, chat and Streamlit smoke tests plus the Python suite in a fresh environment without LanceDB. Replace [index tests](../aww/test_rag.py), [model-loading tests](../aww/test_huggingface.py) and [tool mocks](../aww/test_tools.py) with deterministic provider fixtures. Keep one opt-in local test for real bilingual embeddings.

The first coding session can stop after capturing the baseline and introducing the search interface. That gives the next session a way to compare backends before committing to a model or deleting any code.
