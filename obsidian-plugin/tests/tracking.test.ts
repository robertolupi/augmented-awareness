import { describe, it, expect } from "vitest";
import { TFile, moment } from "obsidian";
import {
	buildIndicatorDays,
	buildTrackingSummary,
	collectInterestingTags,
	contiguousRuns,
	extractFileTags,
	filterInterestingTags,
	normalizeStringList,
	normalizeTag,
	parseNumber,
	summarizeDays,
} from "../src/core/tracking";

function createMockFile(path: string, basename: string): TFile {
	const f = new (TFile as any)();
	f.path = path;
	f.basename = basename;
	return f;
}

describe("tracking helpers", () => {
	it("normalizes tags with leading #", () => {
		expect(normalizeTag("work")).toBe("#work");
		expect(normalizeTag("#health/run")).toBe("#health/run");
		expect(normalizeTag("  ")).toBeNull();
		expect(normalizeTag(null)).toBeNull();
	});

	it("normalizes scalar and array frontmatter values", () => {
		expect(normalizeStringList(undefined)).toEqual([]);
		expect(normalizeStringList("calm")).toEqual(["calm"]);
		expect(normalizeStringList(["run", " ", 42, null])).toEqual(["run", "42"]);
	});

	it("parses numeric and string values", () => {
		expect(parseNumber(5)).toBe(5);
		expect(parseNumber("7")).toBe(7);
		expect(parseNumber("")).toBeNull();
		expect(parseNumber("high")).toBeNull();
		expect(parseNumber(undefined)).toBeNull();
	});

	it("extracts and deduplicates inline and frontmatter tags", () => {
		const tags = extractFileTags({
			tags: [{ tag: "#work/code" }, { tag: "#health" }],
			frontmatter: { tags: ["health", "#family"] },
		} as any);
		expect(tags).toEqual(["#family", "#health", "#work/code"]);
	});

	it("filters tags by exact match or nested hierarchy only", () => {
		const filtered = filterInterestingTags(
			["#work", "#work/deep", "#workout", "#random", "#health/sleep"],
			["#work", "#health"]
		);
		expect(filtered).toEqual(["#work", "#work/deep", "#health/sleep"]);
	});
});

describe("collectInterestingTags", () => {
	it("combines base tags, canonical tags, and 2-areas category=area notes", () => {
		const areaFile = createMockFile("2-areas/Homelab.md", "Homelab");
		const nonAreaFile = createMockFile("2-areas/Notes.md", "Notes");
		const otherFile = createMockFile("1-projects/Foo.md", "Foo");

		const caches: Record<string, any> = {
			"2-areas/Homelab.md": {
				frontmatter: { category: "area", tags: ["homelab", "#infra"] },
			},
			"2-areas/Notes.md": {
				frontmatter: { category: "note", tags: ["ignored"] },
			},
			"1-projects/Foo.md": {
				frontmatter: { category: "area", tags: ["outside"] },
			},
		};

		const app: any = {
			vault: {
				getMarkdownFiles: () => [areaFile, nonAreaFile, otherFile],
			},
			metadataCache: {
				getFileCache: (f: TFile) => caches[f.path] ?? null,
			},
		};

		const tags = collectInterestingTags(app, "2-areas", ["career"]);
		expect(tags).toContain("#work");
		expect(tags).toContain("#career");
		expect(tags).toContain("#homelab");
		expect(tags).toContain("#infra");
		expect(tags).not.toContain("#ignored");
		expect(tags).not.toContain("#outside");
	});
});

describe("buildTrackingSummary", () => {
	const files: Record<string, TFile> = {
		"2-areas/Photography.md": createMockFile(
			"2-areas/Photography.md",
			"Photography"
		),
		"journal/2026/10/2026-10-01.md": createMockFile(
			"journal/2026/10/2026-10-01.md",
			"2026-10-01"
		),
		"journal/2026/10/2026-10-03.md": createMockFile(
			"journal/2026/10/2026-10-03.md",
			"2026-10-03"
		),
	};

	const caches: Record<string, any> = {
		"2-areas/Photography.md": {
			frontmatter: { category: "area", tags: ["photography"] },
		},
		"journal/2026/10/2026-10-01.md": {
			frontmatter: {
				stress: 4,
				mood: ["calm", "focused"],
				exercise: "running 5k",
				meditation: ["10m"],
				tags: ["work", "noise"],
			},
			tags: [{ tag: "#photography/film" }],
		},
		"journal/2026/10/2026-10-03.md": {
			frontmatter: {
				stress: 8,
				mood: "tired",
				exercise: ["pushups"],
			},
			tags: [{ tag: "#work" }, { tag: "#health" }],
		},
	};

	const mockApp: any = {
		vault: {
			getMarkdownFiles: () => Object.values(files),
			getAbstractFileByPath: (p: string) => files[p] ?? null,
		},
		metadataCache: {
			getFileCache: (f: TFile) => caches[f.path] ?? null,
		},
	};

	it("aggregates stress, activities, moods, and filtered tags over the window", () => {
		const summary = buildTrackingSummary(mockApp, {
			endDate: moment("2026-10-03", "YYYY-MM-DD"),
			days: 3,
			journalDir: "journal",
		});

		expect(summary.days).toHaveLength(2);
		expect(summary.days.map((d) => d.dateISO)).toEqual([
			"2026-10-01",
			"2026-10-03",
		]);
		expect(summary.avgStress).toBe(6);

		expect(summary.days[0].tags).toEqual(["#photography/film", "#work"]);
		expect(summary.days[0].moods).toEqual(["calm", "focused"]);
		expect(summary.days[0].activities).toEqual({
			exercise: ["running 5k"],
			meditation: ["10m"],
		});

		expect(summary.tags).toEqual([
			{ tag: "#work", count: 2 },
			{ tag: "#health", count: 1 },
			{ tag: "#photography/film", count: 1 },
		]);
		expect(summary.activities).toEqual([
			{ activity: "exercise", days: 2 },
			{ activity: "meditation", days: 1 },
		]);
	});

	it("returns null avgStress when no days record stress", () => {
		const summary = summarizeDays([
			{
				dateISO: "2026-10-01",
				date: moment("2026-10-01", "YYYY-MM-DD"),
				path: "journal/2026/10/2026-10-01.md",
				stress: null,
				moods: [],
				activities: {},
				tags: [],
			},
		]);
		expect(summary.avgStress).toBeNull();
	});
});

describe("indicators", () => {
	it("keeps every day in the window, with null for missing notes and scores", () => {
		const path = "journal/2026/10/2026-10-02.md";
		const file = createMockFile(path, "2026-10-02");
		const app: any = {
			vault: {
				getAbstractFileByPath: (p: string) => (p === path ? file : null),
			},
			metadataCache: {
				getFileCache: () => ({
					frontmatter: {
						sleep_score: 0,
						vitals_score: "92",
						relax_score: 88,
						activity_score: null,
					},
				}),
			},
		};
		const days = buildIndicatorDays(app, {
			endDate: moment("2026-10-03", "YYYY-MM-DD"),
			days: 3,
			journalDir: "journal",
		});
		expect(days.map((d) => d.date.format("YYYY-MM-DD"))).toEqual([
			"2026-10-01",
			"2026-10-02",
			"2026-10-03",
		]);
		expect(days.map((d) => d.path)).toEqual([null, path, null]);
		expect(days[0].values).toEqual([null, null, null, null]);
		expect(days[1].values).toEqual([0, 92, 88, null]);
	});

	it("breaks a series at gaps", () => {
		expect(contiguousRuns([null, 1, 0, null, 3])).toEqual([
			[
				{ index: 1, value: 1 },
				{ index: 2, value: 0 },
			],
			[{ index: 4, value: 3 }],
		]);
		expect(contiguousRuns([null, null])).toEqual([]);
	});
});
