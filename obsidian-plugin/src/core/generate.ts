import { ModelAdapter } from "../adapters/Model";
import { VaultStore } from "../adapters/VaultStore";
import { journalBody, prepareInput } from "./input";
import sparseGuidance from "../prompts/sparse.md";
import { prepareOutput } from "./output";
import { progressiveBackupPath } from "./paths";
import { Plan, PlanNode } from "./plan";
import { renderRetroPrompt, renderTemplate } from "./prompts";
import { linkedPages, periodDays, RetroTools } from "./tools/retro";
import guidance from "../prompts/retro_context.md";

export interface GenerateOptions {
	createTools?: (node: PlanNode, links: string[]) => RetroTools;
	plan: Plan;
	model: ModelAdapter;
	vault: VaultStore;
	canonicalTags?: Record<string, string>;
	ignoredHeadings?: string[];
	metricTemplates?: [string, string][];
	concurrencyLimit?: number;
	modelName?: string;
	signal?: AbortSignal;
	alwaysRegenerateRoot?: boolean;
	onProgress?: (completed: number, total: number, message: string) => void;
}

export interface GenerateResult {
	rootNode: PlanNode;
	created: string[];
	reused: string[];
	skipped: string[];
	cancelled: boolean;
	targetPath: string;
	upToDate: boolean;
}

/**
 * Run a pool of async workers with a maximum concurrency limit.
 */
async function mapConcurrent<T, R>(
	items: T[],
	limit: number,
	fn: (item: T) => Promise<R>
): Promise<R[]> {
	if (items.length === 0) {
		return [];
	}
	const results: R[] = new Array(items.length);
	let nextIndex = 0;
	const workers = Array.from(
		{ length: Math.min(Math.max(1, limit), items.length) },
		async () => {
			while (nextIndex < items.length) {
				const index = nextIndex++;
				results[index] = await fn(items[index]);
			}
		}
	);
	await Promise.all(workers);
	return results;
}

/**
 * Find the next available backup path using the asynchronous VaultStore.
 */
async function getNextBackupPath(
	targetPath: string,
	vault: VaultStore
): Promise<string> {
	let i = 1;
	while (true) {
		const candidate = progressiveBackupPath(targetPath, i);
		if (!(await vault.exists(candidate))) {
			return candidate;
		}
		i++;
	}
}

/**
 * Format a retrospective note with frontmatter metadata and title.
 */
function formatNote(
	body: string,
	targetName: string,
	sourceItems: string[],
	modelName?: string,
	calls?: RetroTools["calls"]
): string {
	const content = prepareOutput(body, targetName);
	if (content.trim() === "# " + targetName) throw new Error("Empty retrospective received.");
	const fm: string[] = ["---"];
	if (modelName) {
		fm.push(`model_name: ${JSON.stringify(modelName)}`);
	}
	fm.push(`ctime: ${JSON.stringify(new Date().toISOString())}`);
	if (calls) fm.push("tool_calls: " + JSON.stringify(calls));
	if (sourceItems.length > 0) {
		fm.push("sources:");
		for (const src of sourceItems) {
			fm.push(`  - ${JSON.stringify(src)}`);
		}
	}
	fm.push("---", "");
	return fm.join("\n") + content;
}

export async function generateRetrospectives(
	options: GenerateOptions
): Promise<GenerateResult> {
	const {
		plan,
		model,
		vault,
		canonicalTags = {},
		ignoredHeadings = [],
		metricTemplates = [],
		concurrencyLimit = 5,
		modelName,
		signal,
		alwaysRegenerateRoot = false,
		onProgress,
	} = options;

	if (signal?.aborted) {
		throw new DOMException("Generation cancelled", "AbortError");
	}

	const results = new Map<string, string>();
	const created: string[] = [];
	const reused: string[] = [];
	const skipped: string[] = [];

	// Determine which nodes need generation using modification-time invalidation.
	// Plan.nodes is topologically sorted (dependencies before parents).
	const nodesNeedingGeneration = new Set<string>();
	const availableNodes = new Set<string>();

	for (const node of plan.nodes) {
		const targetExists = await vault.exists(node.targetPath);
		const journalExists = await vault.exists(node.journalPath);

		if (node.level === "daily" && !journalExists && !targetExists) {
			// Daily journal missing and no retro exists -> skip
			skipped.push(node.targetPath);
			continue;
		}

		if (!targetExists) {
			if (node.level !== "daily" && !journalExists) {
				const hasSources = node.sources.some((src) =>
					availableNodes.has(src.key)
				);
				if (!hasSources) {
					skipped.push(node.targetPath);
					continue;
				}
			}
			nodesNeedingGeneration.add(node.key);
			availableNodes.add(node.key);
			continue;
		}

		availableNodes.add(node.key);

		// Retrospective already exists on disk
		if (node.isRoot && alwaysRegenerateRoot) {
			// Forced root regeneration
			nodesNeedingGeneration.add(node.key);
			continue;
		}

		const targetMtime = await vault.mtime(node.targetPath);
		const journalMtime = journalExists
			? await vault.mtime(node.journalPath)
			: 0;

		// Check if same-level journal file is newer than retrospective
		if (journalMtime > targetMtime) {
			nodesNeedingGeneration.add(node.key);
			continue;
		}

		// Check if any source dependency needs generation or is newer than target
		let sourceChanged = false;
		for (const src of node.sources) {
			if (nodesNeedingGeneration.has(src.key)) {
				sourceChanged = true;
				break;
			}
			const srcMtime = await vault.mtime(src.targetPath);
			if (srcMtime > targetMtime) {
				sourceChanged = true;
				break;
			}
		}

		if (sourceChanged) {
			nodesNeedingGeneration.add(node.key);
		} else {
			reused.push(node.targetPath);
			const cached = await vault.read(node.targetPath);
			results.set(node.key, cached);
		}
	}

	// Group nodes by level: daily -> weekly -> monthly -> yearly
	const levels = ["daily", "weekly", "monthly", "yearly"] as const;
	const levelGroups = levels
		.map((lvl) => plan.nodes.filter((n) => n.level === lvl))
		.filter((group) => group.length > 0);

	const totalToGenerate = nodesNeedingGeneration.size;
	let completedCount = 0;

	if (totalToGenerate > 0) {
		onProgress?.(0, totalToGenerate, "Starting generation...");
	}

	for (const group of levelGroups) {
		if (signal?.aborted) {
			throw new DOMException("Generation cancelled", "AbortError");
		}

		// Only process nodes in this group that need generation
		const activeInGroup = group.filter((n) =>
			nodesNeedingGeneration.has(n.key)
		);

		await mapConcurrent(
			activeInGroup,
			concurrencyLimit,
			async (node: PlanNode) => {
				if (signal?.aborted) {
					throw new DOMException("Generation cancelled", "AbortError");
				}

				onProgress?.(
					completedCount,
					totalToGenerate,
					`Generating ${node.targetName}...`
				);

				const sourceContents: string[] = [];
				let sparse = false;
				const sourceItems: string[] = [];

				// Check same-level journal note
				if (await vault.exists(node.journalPath)) {
					const raw = await vault.read(node.journalPath);
					if (node.level === "daily") {
						sparse = journalBody(raw, ignoredHeadings).split("\n").every(line =>
							!line.trim() || /^(?:#+\s+.*|-{3,}|!\[\[\d{4}-W\d{2}#Weekly Goals\]\])$/.test(line.trim())
						);
					}
					const cleaned = prepareInput(node.journalName, raw, {
						ignoredHeaders: ignoredHeadings,
						metrics: metricTemplates,
					});
					sourceContents.push(cleaned);
					sourceItems.push(`[[${node.journalName}]]`);
				}

				// Collect completed child retrospective contents
				for (const src of node.sources) {
					const srcContent = results.get(src.key);
					if (srcContent) {
						// Child metadata (including tool traces) is not evidence or a link grant.
						sourceContents.push(srcContent.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, ""));
						sourceItems.push(`[[${src.targetName}]]`);
					}
				}

				if (sourceContents.length === 0) {
					// Nothing to generate from
					skipped.push(node.targetPath);
					return;
				}

				let userPrompt = sourceContents.join("\n\n");
				let systemPrompt = renderRetroPrompt(
					node.level,
					canonicalTags
				);

				let tools: RetroTools | undefined;
				if (options.createTools) {
					const links = linkedPages(userPrompt.replace(/^Page: \[\[.*?\]\]\r?\n/, ""));
					tools = options.createTools(node, links);
					const days = periodDays(node);
					systemPrompt += "\n\n" + renderTemplate(guidance, { follow_links: true, search_tools: true, period_tools: true });
					userPrompt += "\n\nReview period: " + days[0].format("YYYY-MM-DD")
						+ " to " + days[days.length - 1].format("YYYY-MM-DD");
					if (links.length) userPrompt += "\nUse read_pages for relevant links: " + links.join(", ");
				}
				if (sparse) userPrompt += "\n\n" + sparseGuidance;
				const generatedText = await model.generate(systemPrompt, userPrompt, signal, tools);

				if (signal?.aborted) {
					throw new DOMException("Generation cancelled", "AbortError");
				}

				const finalNote = formatNote(
					generatedText,
					node.targetName,
					sourceItems,
					modelName,
					tools?.calls
				);
				// Archive existing target file if present
				if (await vault.exists(node.targetPath)) {
					const backupPath = await getNextBackupPath(
						node.targetPath,
						vault
					);
					await vault.rename(node.targetPath, backupPath);
				}

				await vault.write(node.targetPath, finalNote);
				results.set(node.key, finalNote);
				created.push(node.targetPath);

				completedCount++;
				onProgress?.(
					completedCount,
					totalToGenerate,
					`Completed ${node.targetName}`
				);
			}
		);
	}

	return {
		rootNode: plan.root,
		created,
		reused,
		skipped,
		cancelled: false,
		targetPath: plan.root.targetPath,
		upToDate: created.length === 0,
	};
}
