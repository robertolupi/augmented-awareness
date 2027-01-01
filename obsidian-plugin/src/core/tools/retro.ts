import { App } from "obsidian";
import type { VaultStore } from "../../adapters/VaultStore";
import type { AwwRetroSettings } from "../../settings";
import type { PlanNode } from "../plan";
import type { Level } from "../calendar";
import { findSectionEvents } from "../events";
import { frontmatterOf, stripCodeBlocks, stripFrontmatter, stripSections } from "../input";
import { journalPath, retroPath } from "../paths";
import { resolveVaultPage } from "./pages";
import type { OpenAIToolDefinition } from "./registry";

function tool(name: string, description: string, properties = {}): OpenAIToolDefinition {
	return {
		type: "function",
		function: { name, description, parameters: {
			type: "object", properties, required: Object.keys(properties),
		} },
	};
}

const definitions = [
	tool("read_pages", "Read up to five directly linked notes, Note#Heading sections, or pages found via search_pages.", {
		pages: { type: "array", items: { type: "string" }, maxItems: 5 },
	}),
	tool("search_pages", "Search existing Obsidian wiki pages by title, path, or content (excluding journal and retrospectives).", {
		query: { type: "string" },
	}),
	tool("read_tasks", "Get dated journal checkboxes and counts for this period."),
	tool("get_goals", "Read enclosing plans or the year's own intentions."),
	tool("get_previous_retro", "Read the immediately preceding review at this level."),
	tool("get_busy_summary", "Sum closed events by start date. Overlaps count separately."),
	tool("aggregate_metrics", "Summarize one numeric daily field such as sleep_score or stress.", {
		metric: { type: "string" },
	}),
];

function target(name: string): string {
	const raw = name.trim().replace(/^\[\[|\]\]$/g, "").split("|")[0];
	const [page, ...rest] = raw.split("#");
	const heading = rest.join("#").trim();
	return page.trim().replace(/\.md$/, "") + (heading ? "#" + heading : "");
}

export function linkedPages(input: string): string[] {
	const links = new Set<string>();
	for (const match of input.matchAll(/\[\[([^\[\]]+)\]\]/g)) {
		const name = target(match[1]);
		if (name && !name.startsWith("#")) {
			links.add(name);
		}
	}
	return [...links];
}

const PLAN_HEADING = /^(?:(?:weekly|monthly|annual|yearly) )?(?:goals(?: and objectives)?|priorities|plans?|intentions|important projects|projects and priorities|horizons of focus)$/i;

function sections(body: string, heading?: string): string {
	const selected = [];
	let depth = 0;
	for (const line of body.split("\n")) {
		const match = /^(#+)\s+(.*)/.exec(line);
		if (match) {
			const level = match[1].length, title = match[2].trim();
			if (depth && level <= depth) {
				if (heading) break;
				depth = 0;
			}
			if (!depth && (heading ? title.toLowerCase() === heading.toLowerCase() : PLAN_HEADING.test(title))) {
				depth = level;
			}
		}
		if (depth) selected.push(line);
	}
	return selected.join("\n").trim();
}

export interface RetroCall {
	tool: string;
	sources: string[];
	requested?: string[];
	query?: string;
	metric?: string;
}

export interface RetroTools {
	calls: RetroCall[];
	definitions: OpenAIToolDefinition[];
	execute(name: string, args: Record<string, unknown>): Promise<string>;
}

export function retroTools(
	app: App, vault: VaultStore, node: PlanNode, links: string[],
	settings: Pick<AwwRetroSettings, "journalDir" | "retroDir" | "journalSection">,
	ignored: string[]
): RetroTools {
	const { journalDir, retroDir, journalSection } = settings;
	const dates = periodDays(node);
	const foundPages = new Set<string>();
	const excludedPrefixes = [journalDir, retroDir]
		.map((dir) => dir.replace(/^\/+|\/+$/g, ""))
		.filter(Boolean)
		.map((dir) => dir + "/");
	const clean = (raw: string) => stripSections(stripCodeBlocks(stripFrontmatter(raw)), ignored);
	function snippetFor(body: string, qLower: string, terms: string[], radius = 80): string {
		const flat = body.replace(/\s+/g, " ").trim();
		if (!flat) return "";
		const lower = flat.toLowerCase();
		let idx = lower.indexOf(qLower);
		if (idx < 0) {
			for (const term of terms) {
				idx = lower.indexOf(term);
				if (idx >= 0) break;
			}
		}
		if (idx < 0) return flat.length > radius * 2 ? flat.slice(0, radius * 2) + "..." : flat;
		const start = Math.max(0, idx - radius);
		const end = Math.min(flat.length, idx + qLower.length + radius);
		let excerpt = flat.slice(start, end).trim();
		if (start > 0) excerpt = "..." + excerpt;
		if (end < flat.length) excerpt += "...";
		return excerpt;
	}
	async function notes(paths: Set<string>, call: RetroCall) {
		const rows = [];
		for (const ref of paths) {
			const [path, ...rest] = ref.split("#");
			if (!(await vault.exists(path))) continue;
			const body = clean(await vault.read(path));
			const text = rest.length || call.tool === "get_goals" ? sections(body, rest.join("#")) : body;
			if (text) {
				call.sources.push(ref);
				rows.push("# " + path + "\n" + text);
			}
		}
		return rows.join("\n");
	}

	async function readDays() {
		const days = [];
		for (const d of dates) {
			const path = journalPath(d, "daily", journalDir);
			if (!(await vault.exists(path))) continue;
			const raw = await vault.read(path);
			days.push({ path, date: d.format("YYYY-MM-DD"), body: clean(raw), fields: frontmatterOf(raw) });
		}
		return days;
	}
	let days: ReturnType<typeof readDays> | undefined;
	async function dispatch(call: RetroCall, args: Record<string, unknown>): Promise<string> {
		async function period() {
			const records = await (days ??= readDays());
			call.sources = records.map(day => day.path);
			return records;
		}
		switch (call.tool) {
			case "read_pages": {
				const paths = new Set<string>();
				const missing: string[] = [];
				if (!Array.isArray(args.pages)) return "Expected pages.";
				const requested = new Set<string>();
				const sortedFound = [...foundPages].sort();
				for (const page of args.pages.slice(0, 5)) {
					if (typeof page !== "string") continue;
					const name = target(page);
					if (links.includes(name)) requested.add(name);
					else if (!name.includes("#") && links.some((link) => link.startsWith(name + "#"))) {
						for (const link of links) if (link.startsWith(name + "#")) requested.add(link);
					} else if (sortedFound.length) {
						const [base, ...rest] = name.split("#");
						const suffix = rest.length ? "#" + rest.join("#") : "";
						if (foundPages.has(base)) {
							requested.add(base + suffix);
						} else {
							for (const relNoExt of sortedFound) {
								const basename = relNoExt.split("/").pop();
								if (basename === base) requested.add(relNoExt + suffix);
							}
						}
					}
				}
				call.requested = [...requested].slice(0, 5);
				for (const ref of call.requested) {
					const name = ref.split("#")[0];
					const suffix = ref.slice(name.length);
					const directPath = name + ".md";
					if (await vault.exists(directPath)) {
						paths.add(directPath + suffix);
						continue;
					}
					const file = resolveVaultPage(app, name);
					if (file?.extension === "md") {
						paths.add(file.path + suffix);
					} else {
						missing.push(`# ${ref}\nPage does not exist.`);
					}
				}
				const found = await notes(paths, call);
				return [found, ...missing].filter(Boolean).join("\n");
			}
			case "search_pages": {
				const cleanQuery = typeof args.query === "string" ? args.query.trim() : "";
				call.query = cleanQuery;
				if (!cleanQuery) return "Expected a non-empty search query.";
				const qLower = cleanQuery.toLowerCase();
				const terms = qLower.split(/\s+/).filter(Boolean);
				const files = app.vault?.getMarkdownFiles?.() ?? [];
				const matches: { score: number; path: string; name: string; snippet: string }[] = [];
				for (const file of files) {
					if (file.path.split("/").some((part) => part.startsWith("."))) continue;
					if (excludedPrefixes.some((prefix) => file.path.startsWith(prefix))) continue;
					const relNoExt = file.path.replace(/\.md$/, "");
					const nameLower = file.basename.toLowerCase();
					const pathLower = relNoExt.toLowerCase();
					let body = "";
					try {
						body = clean(await vault.read(file.path));
					} catch {
						continue;
					}
					const bodyLower = body.toLowerCase();
					let score = 0;
					if (nameLower === qLower || pathLower === qLower) score += 100;
					else if (nameLower.includes(qLower)) score += 50;
					else if (pathLower.includes(qLower)) score += 30;
					if (terms.length > 1 && terms.every((t) => pathLower.includes(t))) score += 25;
					if (bodyLower.includes(qLower)) score += 15;
					else if (terms.length && terms.every((t) => pathLower.includes(t) || bodyLower.includes(t))) score += 10;
					if (!score) continue;
					matches.push({ score, path: file.path, name: file.basename, snippet: snippetFor(body, qLower, terms) });
				}
				matches.sort((a, b) => b.score - a.score || a.path.localeCompare(b.path));
				const top = matches.slice(0, 10);
				if (!top.length) return `No existing wiki pages found matching '${cleanQuery}'.`;
				const lines: string[] = [];
				for (const item of top) {
					call.sources.push(item.path);
					foundPages.add(item.path.replace(/\.md$/, ""));
					lines.push(`- [[${item.name}]] (${item.path})` + (item.snippet ? `: ${item.snippet}` : ""));
				}
				return lines.join("\n");
			}
			case "get_goals": {
				const levels: Level[] = ["yearly"];
				if (node.level === "daily" || node.level === "weekly") levels.unshift("monthly");
				if (node.level === "daily") levels.unshift("weekly");
				return notes(new Set(levels.flatMap(level => dates.map(d => journalPath(d, level, journalDir)))), call);
			}
			case "get_previous_retro": {
				const units = { daily: "day", weekly: "week", monthly: "month", yearly: "year" } as const;
				const prev = node.date.clone().subtract(1, units[node.level]);
				return notes(new Set([retroPath(prev, node.level, retroDir)]), call);
			}
			case "read_tasks": {
				const rows = [];
				let done = 0;
				for (const day of await period()) {
					for (const line of day.body.split("\n")) {
						const task = /^\s*- \[(.)\] /.exec(line);
						if (!task) continue;
						if (task[1].toLowerCase() === "x") done++;
						rows.push(day.date + " " + line.trim());
					}
				}
				if (!rows.length) return "No checkbox data. Task completion is unknown.";
				return [done + "/" + rows.length + " checked", ...rows].join("\n");
			}
			case "get_busy_summary": {
				const rows = [];
				let count = 0, total = 0, longest = 0;
				let hasOpen = false;
				for (const day of await period()) {
					let minutes = 0;
					for (const event of findSectionEvents(day.body, journalSection)) {
						if (event.endMin === null) {
							hasOpen = true;
							continue;
						}
						count++;
						longest = Math.max(longest, event.durationMin);
						minutes += event.durationMin;
					}
					if (minutes) rows.push(day.date + " " + minutes);
					total += minutes;
				}
				if (!count) return hasOpen ? "Only open events. Duration unknown." : "No time logs. Duration unknown.";
				return [count + " closed events, " + total + " logged minutes, longest " + longest + " min", ...rows].join("\n");
			}
			case "aggregate_metrics": {
				const values = [];
				if (typeof args.metric !== "string") return "Expected a metric name.";
				call.metric = args.metric;
				for (const day of await period()) {
					const value = day.fields[args.metric];
					if (typeof value === "number" && Number.isFinite(value)) values.push({ date: day.date, value });
				}
				if (!values.length) return "No numeric observations.";
				const numbers = values.map(v => v.value);
				const mean = numbers.reduce((a, b) => a + b) / numbers.length;
				const first = values[0], last = values[values.length - 1];
				return args.metric + ": " + values.length + "/" + dates.length + " days, mean " + mean.toFixed(2)
					+ ", min " + Math.min(...numbers) + ", max " + Math.max(...numbers)
					+ ", first " + first.date + " " + first.value + ", last " + last.date + " " + last.value;
			}
			default: return "Unknown retrospective tool.";
		}
	}
	const calls: RetroCall[] = [];
	return {
		definitions, calls,
		async execute(name, args) {
			if (calls.length >= 12) throw new Error("Retrospective tool limit exceeded.");
			const call = { tool: name, sources: [] };
			calls.push(call);
			const text = await dispatch(call, args ?? {});
			return text.length > 8000 ? text.slice(0, 8000) + "\n[truncated]" : text || "No records available.";
		},
	};
}

// Boundary weeks can be clipped by the parent month or year.
export function periodDays(node: PlanNode) {
	return node.level === "daily" ? [node.date] :
		node.sources.filter(s => s.level === "daily").map(s => s.date);
}
