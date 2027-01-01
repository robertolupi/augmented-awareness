import { App, TFile, moment } from "obsidian";
import { AIProvidersModelAdapter } from "../src/adapters/Model";
import { retroTools, linkedPages } from "../src/core/tools/retro";
import { describe, expect, it } from "vitest";
import { ModelAdapter } from "../src/adapters/Model";
import { VaultStore } from "../src/adapters/VaultStore";
import { generateRetrospectives } from "../src/core/generate";
import { buildPlan } from "../src/core/plan";

class MemoryVaultStore implements VaultStore {
	files = new Map<string, string>();

	async exists(path: string): Promise<boolean> {
		return this.files.has(path);
	}

	async read(path: string): Promise<string> {
		const val = this.files.get(path);
		if (val === undefined) {
			throw new Error(`File not found: ${path}`);
		}
		return val;
	}

	async write(path: string, content: string): Promise<void> {
		this.files.set(path, content);
	}

	async rename(fromPath: string, toPath: string): Promise<void> {
		const val = await this.read(fromPath);
		this.files.delete(fromPath);
		this.files.set(toPath, val);
	}

	async ensureFolder(_dirPath: string): Promise<void> {}

	mtimes = new Map<string, number>();

	setMtime(path: string, time: number): void {
		this.mtimes.set(path, time);
	}

	async mtime(path: string): Promise<number> {
		return this.mtimes.get(path) ?? (this.files.has(path) ? 1000 : 0);
	}
}


class MockModelAdapter implements ModelAdapter {
	calls: { system: string; user: string }[] = [];

	async generate(
		system: string,
		user: string,
		signal?: AbortSignal
	): Promise<string> {
		if (signal?.aborted) {
			throw new DOMException("Generation cancelled", "AbortError");
		}
		this.calls.push({ system, user });
		return `Mock summary for:\n${user.slice(0, 100)}`;
	}
}

describe("generateRetrospectives", () => {
	it("asks for measurements only on a blank template, preserving explicit future embeds", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();
		const plan = buildPlan(moment("2026-12-16"), "daily");
		const template = "---\nsleep_score: 73\n---\n# 2026-12-16\n## Journal\n---\n![[2026-W51#Weekly Goals]]";
		for (const text of [template, template + "\n![[Y2027#Horizons of Focus]]"]) {
			await vault.write(plan.root.journalPath, text);
			await generateRetrospectives({ plan, model, vault, alwaysRegenerateRoot: true,
				metricTemplates: [["sleep_score", "Sleep {}"]] });
		}
		expect(model.calls[0].user).toContain("Sleep 73");
		expect(model.calls[0].user).toContain("Override the usual outline");
		expect(model.calls[1].user).not.toContain("Override the usual outline");
	});

	it("generates a single daily retrospective", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		// Add daily journal
		await vault.write(
			"journal/2025/01/2025-01-08.md",
			"# Today\nGood day."
		);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "daily");

		const result = await generateRetrospectives({
			plan,
			model,
			vault,
			modelName: "test-model",
		});

		expect(result.created).toEqual([
			"retrospectives/2025/01/r2025-01-08.md",
		]);
		expect(result.reused).toEqual([]);
		expect(result.skipped).toEqual([]);
		expect(model.calls).toHaveLength(1);

		const createdFile = await vault.read(
			"retrospectives/2025/01/r2025-01-08.md"
		);
		expect(createdFile).toContain('model_name: "test-model"');
		expect(createdFile).toContain("# r2025-01-08");
		expect(createdFile).toContain('- "[[2025-01-08]]"');
	});


	it("reuses existing daily retrospectives when generating weekly", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		// Put all 7 daily retros in vault
		const weekDays = [
			"2025-01-06",
			"2025-01-07",
			"2025-01-08",
			"2025-01-09",
			"2025-01-10",
			"2025-01-11",
			"2025-01-12",
		];
		for (const d of weekDays) {
			await vault.write(
				`retrospectives/2025/01/r${d}.md`,
				`# r${d}\nDaily retro content for ${d}`
			);
		}

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "weekly");

		const progressUpdates: string[] = [];
		const result = await generateRetrospectives({
			plan,
			model,
			vault,
			onProgress: (done, total, msg) => {
				progressUpdates.push(`[${done}/${total}] ${msg}`);
			},
		});

		// Exactly 1 model call for the weekly retro itself!
		expect(model.calls).toHaveLength(1);
		expect(result.created).toEqual([
			"retrospectives/2025/weeks/r2025-W02.md",
		]);
		expect(result.reused).toHaveLength(7);
		expect(result.skipped).toHaveLength(0);

		// Check weekly note content contains sources of daily retros
		const weeklyContent = await vault.read(
			"retrospectives/2025/weeks/r2025-W02.md"
		);
		expect(weeklyContent).toContain('# r2025-W02');
		expect(weeklyContent).toContain('sources:');
		expect(weeklyContent).toContain('- "[[r2025-01-08]]"');
	});

	it("skips missing daily journal files when generating weekly", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		// Only 2 daily journals exist in the week
		await vault.write(
			"journal/2025/01/2025-01-06.md",
			"Monday notes"
		);
		await vault.write(
			"journal/2025/01/2025-01-07.md",
			"Tuesday notes"
		);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "weekly");

		const result = await generateRetrospectives({
			plan,
			model,
			vault,
		});

		// 2 daily retros + 1 weekly retro = 3 calls
		expect(model.calls).toHaveLength(3);
		expect(result.created).toHaveLength(3);
		expect(result.skipped).toHaveLength(5); // 5 missing daily journals
	});

	it("aborts when AbortSignal is triggered", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		await vault.write(
			"journal/2025/01/2025-01-08.md",
			"Notes"
		);

		const abortController = new AbortController();
		abortController.abort(); // already aborted

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "daily");

		await expect(
			generateRetrospectives({
				plan,
				model,
				vault,
				signal: abortController.signal,
			})
		).rejects.toThrow("Generation cancelled");
	});

	it("archives existing retrospective before recreating", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		await vault.write(
			"journal/2025/01/2025-01-08.md",
			"Notes"
		);
		// Pre-existing retrospective
		await vault.write(
			"retrospectives/2025/01/r2025-01-08.md",
			"Old retrospective content"
		);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "daily");

		await generateRetrospectives({
			plan,
			model,
			vault,
			alwaysRegenerateRoot: true,
		});


		// Original path has new content
		expect(
			await vault.read("retrospectives/2025/01/r2025-01-08.md")
		).toContain("# r2025-01-08");

		// Old content archived to .1.md
		expect(
			await vault.read("retrospectives/2025/01/r2025-01-08.1.md")
		).toBe("Old retrospective content");
	});

	it("regenerates dependency when its daily journal file is newer than the retrospective", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		// Put all 7 daily retros in vault with mtime 1000
		const weekDays = [
			"2025-01-06",
			"2025-01-07",
			"2025-01-08",
			"2025-01-09",
			"2025-01-10",
			"2025-01-11",
			"2025-01-12",
		];
		for (const d of weekDays) {
			const retroP = `retrospectives/2025/01/r${d}.md`;
			await vault.write(retroP, `# r${d}\nOld retro`);
			vault.setMtime(retroP, 1000);
		}

		// Existing weekly retro with mtime 1000
		const weeklyP = "retrospectives/2025/weeks/r2025-W02.md";
		await vault.write(weeklyP, "# r2025-W02\nOld weekly retro");
		vault.setMtime(weeklyP, 1000);

		// Now update 2025-01-08 journal note with newer mtime 2000
		const changedJournal = "journal/2025/01/2025-01-08.md";
		await vault.write(changedJournal, "# 2025-01-08\nUpdated thoughts!");
		vault.setMtime(changedJournal, 2000);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "weekly");

		const result = await generateRetrospectives({
			plan,
			model,
			vault,
			alwaysRegenerateRoot: false,
		});

		// 1 daily retro (2025-01-08) + 1 weekly retro = 2 calls
		expect(model.calls).toHaveLength(2);
		expect(result.created).toContain("retrospectives/2025/01/r2025-01-08.md");
		expect(result.created).toContain("retrospectives/2025/weeks/r2025-W02.md");
		expect(result.reused).toHaveLength(6); // other 6 days reused
		expect(result.upToDate).toBe(false);
	});

	it("reuses all retrospectives when everything is up to date and alwaysRegenerateRoot is false", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		const weekDays = [
			"2025-01-06",
			"2025-01-07",
			"2025-01-08",
			"2025-01-09",
			"2025-01-10",
			"2025-01-11",
			"2025-01-12",
		];
		for (const d of weekDays) {
			const retroP = `retrospectives/2025/01/r${d}.md`;
			const journalP = `journal/2025/01/${d}.md`;
			await vault.write(retroP, `# r${d}`);
			await vault.write(journalP, `# ${d}`);
			vault.setMtime(retroP, 2000); // retro is newer
			vault.setMtime(journalP, 1000); // journal is older
		}

		const weeklyP = "retrospectives/2025/weeks/r2025-W02.md";
		await vault.write(weeklyP, "# r2025-W02");
		vault.setMtime(weeklyP, 3000);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "weekly");

		const result = await generateRetrospectives({
			plan,
			model,
			vault,
			alwaysRegenerateRoot: false,
		});

		// Zero model calls!
		expect(model.calls).toHaveLength(0);
		expect(result.created).toHaveLength(0);
		expect(result.upToDate).toBe(true);
		expect(result.reused).toHaveLength(8); // 7 daily + 1 weekly
	});

	it("forces root generation when alwaysRegenerateRoot is true even if up to date", async () => {
		const vault = new MemoryVaultStore();
		const model = new MockModelAdapter();

		const dailyRetro = "retrospectives/2025/01/r2025-01-08.md";
		const dailyJournal = "journal/2025/01/2025-01-08.md";
		await vault.write(dailyRetro, "# r2025-01-08");
		await vault.write(dailyJournal, "# 2025-01-08");
		vault.setMtime(dailyRetro, 2000);
		vault.setMtime(dailyJournal, 1000);

		const m = moment("2025-01-08", "YYYY-MM-DD", true);
		const plan = buildPlan(m, "daily");

		const result = await generateRetrospectives({
			plan,
			model,
			vault,
			alwaysRegenerateRoot: true,
		});

		// 1 model call because alwaysRegenerateRoot is true
		expect(model.calls).toHaveLength(1);
		expect(result.created).toEqual([dailyRetro]);
		expect(result.upToDate).toBe(false);
	});
});


describe("retrospective evidence", () => {
	const settings = { journalDir: "logs", retroDir: "reviews", journalSection: "Events" };

	it("scopes logged minutes, tasks, plans, metrics and comparisons to a historical ISO week", async () => {
		const vault = new MemoryVaultStore();
		const node = buildPlan(moment("2025-01-01"), "weekly", "logs", "reviews").root;
		await vault.write("logs/2024/12/2024-12-30.md",
			"---\nstress: 0\n---\n- [x] Done\n## Events\n23:45 - 00:15 late\n11:00 open\n## Hidden\n- [ ] Secret");
		await vault.write("logs/2025/01/2025-01-01.md", "---\nstress: 6\n---\n- [ ] Pending");
		await vault.write("logs/2025/01/2025-01-06.md", "---\nstress: 9\n---\n- [x] Future");
		await vault.write("logs/2024/months/2024-12.md", "## Goals\nDecember plan\n## Retrospective\nLater outcome");
		await vault.write("logs/2025/months/2025-01.md", "## Monthly Goals\nJanuary plan");
		await vault.write("reviews/2024/weeks/r2024-W52.md", "previous");
		const tools = retroTools({} as App, vault, node, [], settings, ["Hidden"]);
		const tasks = await tools.execute("read_tasks", {});
		expect(tasks).toContain("1/2 checked");
		expect(tasks).not.toMatch(/Secret|Future/);
		expect(await tools.execute("get_busy_summary", {})).toContain("1 closed events, 30 logged minutes");
		expect(await tools.execute("aggregate_metrics", { metric: "stress" })).toContain("2/7 days, mean 3.00");
		expect(await tools.execute("get_previous_retro", {})).toContain("previous");
		const plans = await tools.execute("get_goals", {});
		expect(plans).toContain("December plan");
		expect(plans).toContain("January plan");
		expect(plans).not.toContain("Later outcome");
		expect(await tools.execute("search_vault", {})).toContain("Unknown");
	});

	it("round trips a linked note through the provider with only the six allowed tools", async () => {
		const vault = new MemoryVaultStore();
		const plan = buildPlan(moment("2025-01-01"), "daily", "logs", "reviews");
		await vault.write(plan.root.journalPath, "[[Alpha#Goal|A]] and [[2026-01-01#Event]]");
		await vault.write("Alpha.md", "## Goal\nBackground\n## Unrelated\nSecret");
		expect(linkedPages(await vault.read(plan.root.journalPath))).toEqual(["Alpha#Goal", "2026-01-01#Event"]);
		let calls = 0;
		const app = {
			metadataCache: { getFirstLinkpathDest: (name: string) => {
				expect(name).toBe("Alpha");
				return Object.assign(new TFile(), { path: "Alpha.md", basename: "Alpha" });
			} },
			aiProviders: {
				checkCompatibility() {},
				providers: [{ id: "test", model: "test" }],
				async toolsExecute({ tools, messages }: any) {
					expect(tools.map((t: any) => t.function.name)).toEqual([
						"read_pages", "search_pages", "read_tasks", "get_goals", "get_previous_retro", "get_busy_summary", "aggregate_metrics",
					]);
					expect(messages[0].content).toContain("wiki links");
					expect(messages[1].content).toContain("2025-01-01 to 2025-01-01");
					if (++calls === 1) return { tool_calls: [{ id: "a", function: {
						name: "read_pages", arguments: JSON.stringify({ pages: ["Alpha", "Unlinked"] }),
					} }] };
					expect(messages.at(-1).content).toContain("Background");
					expect(messages.at(-1).content).not.toContain("Secret");
					return { content: "Enriched summary" };
				},
			},
		} as unknown as App;
		await generateRetrospectives({
			plan, vault, model: new AIProvidersModelAdapter(app, "test", ""),
			createTools: (node, links) => retroTools(app, vault, node, links, settings, ["Hidden"]),
		});
		expect(calls).toBe(2);
		expect(await vault.read(plan.root.targetPath)).toContain("Enriched summary");
		expect(await vault.read(plan.root.targetPath)).toContain('"sources":["Alpha.md#Goal"]');
	});

	it("allows an explicit future planning section without widening the request", async () => {
		const vault = new MemoryVaultStore();
		const node = buildPlan(moment("2025-01-01"), "daily", "logs", "reviews").root;
		const path = "logs/2027/Y2027.md";
		await vault.write(path, "## Horizons of Focus\n### Priorities\nMusic\n## Review\nSecret");
		const app = { metadataCache: { getFirstLinkpathDest(name: string) {
			expect(name).toBe("Y2027");
			return Object.assign(new TFile(), { path, basename: name });
		} } } as unknown as App;
		const links = linkedPages("[[Y2027#Horizons of Focus|Plans]]");
		const tools = retroTools(app, vault, node, links, settings, []);
		expect(await tools.execute("get_goals", {})).not.toContain("Music");
		const result = await tools.execute("read_pages", { pages: ["Y2027", "2027-01-01", "Y2027#Review"] });
		expect(result).toContain("Music");
		expect(result).not.toContain("Secret");
		expect(tools.calls[1].sources).toEqual([path + "#Horizons of Focus"]);
	});

	it.each([["", "No time logs"], ["10:00 Open", "Only open"], ["10:00 - 10:00 Done", "0 logged minutes"]])(
		"distinguishes missing data and measured zero for %s", async (event, expected) => {
			const vault = new MemoryVaultStore();
			const node = buildPlan(moment("2025-01-01"), "daily", "logs", "reviews").root;
			await vault.write(node.journalPath, "## Events\n" + event);
			const tools = retroTools({} as App, vault, node, [], settings, []);
			expect(await tools.execute("read_tasks", {})).toContain("unknown");
			expect(await tools.execute("get_busy_summary", {})).toContain(expected);
		}
	);

	it("searches existing wiki pages and allows reading discovered pages", async () => {
		const vault = new MemoryVaultStore();
		const node = buildPlan(moment("2025-01-01"), "daily", "logs", "reviews").root;
		await vault.write("3-resources/Photography Gear.md", "# Photography Gear\nFujifilm X-T5\n## Hidden\nSecret");
		await vault.write("1-projects/Unsearched.md", "Unsearched secret");
		await vault.write(".obsidian/Photography.md", "Hidden config");
		await vault.write("logs/2025/01/2025-01-01.md", "Photography in journal");
		await vault.write("reviews/2025/01/r2025-01-01.md", "Photography in retro");
		const files = [...vault.files.keys()].map((path) =>
			Object.assign(new TFile(), {
				path,
				basename: path.split("/").pop()!.replace(/\.md$/, ""),
				extension: "md",
			})
		);
		const app = {
			vault: { getMarkdownFiles: () => files },
			metadataCache: { getFirstLinkpathDest: () => null },
		} as unknown as App;
		const tools = retroTools(app, vault, node, ["Missing Project"], settings, ["Hidden"]);

		const searchResult = await tools.execute("search_pages", { query: "Photography" });
		expect(searchResult).toContain("[[Photography Gear]] (3-resources/Photography Gear.md)");
		expect(searchResult).toContain("Fujifilm X-T5");
		expect(searchResult).not.toContain("Secret");
		expect(searchResult).not.toContain("Hidden config");
		expect(searchResult).not.toContain("in journal");
		expect(searchResult).not.toContain("in retro");

		const readResult = await tools.execute("read_pages", {
			pages: ["Photography Gear", "Unsearched", "Missing Project"],
		});
		expect(readResult).toContain("Fujifilm X-T5");
		expect(readResult).not.toContain("Secret");
		expect(readResult).not.toContain("Unsearched secret");
		expect(readResult).toContain("Page does not exist.");

		expect(await tools.execute("search_pages", { query: "Nonexistent Topic" })).toBe(
			"No existing wiki pages found matching 'Nonexistent Topic'."
		);
	});

	it("preserves the prior review on empty output", async () => {
		const vault = new MemoryVaultStore();
		const plan = buildPlan(moment("2025-01-01"), "daily");
		await vault.write(plan.root.journalPath, "Today");
		await vault.write(plan.root.targetPath, "Original");
		await expect(generateRetrospectives({
			vault, plan, alwaysRegenerateRoot: true, model: { generate: async () => "<think>thinking</think>" },
		})).rejects.toThrow("Empty retrospective");
		expect(await vault.read(plan.root.targetPath)).toBe("Original");
	});
});
