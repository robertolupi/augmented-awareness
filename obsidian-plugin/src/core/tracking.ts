import { App, CachedMetadata, TFile, moment, normalizePath } from "obsidian";
import { dailyJournalPath } from "./paths";

export const BASE_INTERESTING_TAGS = [
	"#emotion",
	"#habit",
	"#work",
	"#health",
	"#family",
	"#friends",
];

export const DEFAULT_ACTIVITIES = [
	"meditation",
	"relax",
	"exercise",
	"career",
	"social",
	"creativity",
];

export interface DayTracking {
	/** ISO date YYYY-MM-DD */
	dateISO: string;
	date: moment.Moment;
	path: string;
	stress: number | null;
	moods: string[];
	/** Activity key -> list of recorded values for that day */
	activities: Record<string, string[]>;
	/** Filtered, deduplicated, sorted tags with leading '#' */
	tags: string[];
}

export interface TagCount {
	tag: string;
	count: number;
}

export interface ActivityCount {
	activity: string;
	days: number;
}

export interface TrackingSummary {
	days: DayTracking[];
	/** Arithmetic mean of non-null stress values, or null if none recorded. */
	avgStress: number | null;
	/** Unique filtered tags across the period, sorted by day count desc then name. */
	tags: TagCount[];
	/** Activities present in the period, sorted by day count desc then name. */
	activities: ActivityCount[];
}

export interface TrackingSummaryOptions {
	/** Last day of the rolling window (inclusive). */
	endDate: moment.Moment;
	/** Window size in days (1, 7, 30, ...). */
	days: number;
	journalDir: string;
	/** Optional areas folder scanned for category: area notes (default "2-areas"). */
	areasDir?: string;
	/** Optional canonical tag names from plugin settings (with or without '#'). */
	canonicalTags?: string[];
	/** Activity frontmatter keys to track (defaults to DEFAULT_ACTIVITIES). */
	activities?: string[];
}

/** Normalize a tag string to always start with '#'. Returns null if empty. */
export function normalizeTag(raw: unknown): string | null {
	if (typeof raw !== "string") {
		return null;
	}
	const trimmed = raw.trim();
	if (!trimmed) {
		return null;
	}
	return trimmed.startsWith("#") ? trimmed : `#${trimmed}`;
}

/** Flatten a frontmatter scalar or array value into non-empty strings. */
export function normalizeStringList(raw: unknown): string[] {
	if (raw == null) {
		return [];
	}
	if (Array.isArray(raw)) {
		const out: string[] = [];
		for (const item of raw) {
			if (item != null) {
				const s = String(item).trim();
				if (s) {
					out.push(s);
				}
			}
		}
		return out;
	}
	const s = String(raw).trim();
	return s ? [s] : [];
}

/** Parse a frontmatter numeric value into a finite number, or null. */
export function parseNumber(raw: unknown): number | null {
	if (typeof raw === "number" && Number.isFinite(raw)) {
		return raw;
	}
	if (typeof raw === "string" && raw.trim() !== "") {
		const n = Number(raw);
		if (Number.isFinite(n)) {
			return n;
		}
	}
	return null;
}

/** Extract all unique normalized '#tag' strings from a file's CachedMetadata. */
export function extractFileTags(cache: CachedMetadata | null | undefined): string[] {
	if (!cache) {
		return [];
	}
	const seen = new Set<string>();
	if (Array.isArray(cache.tags)) {
		for (const entry of cache.tags) {
			const t = normalizeTag(entry?.tag);
			if (t) {
				seen.add(t);
			}
		}
	}
	const fmTags = cache.frontmatter?.tags ?? cache.frontmatter?.tag;
	for (const raw of normalizeStringList(fmTags)) {
		const t = normalizeTag(raw);
		if (t) {
			seen.add(t);
		}
	}
	return [...seen].sort();
}

/**
 * Filter tags to those matching any prefix in `interestingTags`
 * (exact match or hierarchical child `prefix/...`).
 */
export function filterInterestingTags(
	tags: string[],
	interestingTags: string[]
): string[] {
	if (interestingTags.length === 0) {
		return [...tags];
	}
	return tags.filter((t) =>
		interestingTags.some((prefix) => t === prefix || t.startsWith(prefix + "/"))
	);
}

/** Collect interesting tag prefixes from base tags, canonical tags, and 2-areas notes. */
export function collectInterestingTags(
	app: App,
	areasDir = "2-areas",
	canonicalTags: string[] = []
): string[] {
	const set = new Set<string>(BASE_INTERESTING_TAGS);
	for (const raw of canonicalTags) {
		const t = normalizeTag(raw);
		if (t) {
			set.add(t);
		}
	}

	const prefix = areasDir ? `${areasDir.replace(/\/+$/, "")}/` : "";
	const files = app.vault.getMarkdownFiles?.() ?? [];
	for (const file of files) {
		if (prefix && !file.path.startsWith(prefix)) {
			continue;
		}
		const fm = app.metadataCache.getFileCache(file)?.frontmatter;
		if (fm?.category !== "area") {
			continue;
		}
		for (const raw of normalizeStringList(fm.tags)) {
			const t = normalizeTag(raw);
			if (t) {
				set.add(t);
			}
		}
	}

	return [...set];
}

/** Aggregate already-extracted DayTracking entries into a TrackingSummary. */
export function summarizeDays(days: DayTracking[]): TrackingSummary {
	const stressValues = days
		.map((d) => d.stress)
		.filter((s): s is number => s !== null);
	const avgStress =
		stressValues.length > 0
			? stressValues.reduce((a, b) => a + b, 0) / stressValues.length
			: null;

	const tagMap = new Map<string, number>();
	const activityMap = new Map<string, number>();

	for (const day of days) {
		for (const tag of day.tags) {
			tagMap.set(tag, (tagMap.get(tag) ?? 0) + 1);
		}
		for (const act of Object.keys(day.activities)) {
			activityMap.set(act, (activityMap.get(act) ?? 0) + 1);
		}
	}

	const tags: TagCount[] = [...tagMap.entries()]
		.map(([tag, count]) => ({ tag, count }))
		.sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));

	const activities: ActivityCount[] = [...activityMap.entries()]
		.map(([activity, daysCount]) => ({ activity, days: daysCount }))
		.sort((a, b) => b.days - a.days || a.activity.localeCompare(b.activity));

	return {
		days,
		avgStress,
		tags,
		activities,
	};
}

/**
 * Build a TrackingSummary over the rolling window
 * [endDate - (days - 1), endDate], reading frontmatter and tags from
 * Obsidian's metadataCache for each daily journal note.
 */
export function buildTrackingSummary(
	app: App,
	opts: TrackingSummaryOptions
): TrackingSummary {
	const interestingTags = collectInterestingTags(
		app,
		opts.areasDir ?? "2-areas",
		opts.canonicalTags ?? []
	);
	const activityKeys = opts.activities ?? DEFAULT_ACTIVITIES;
	const days: DayTracking[] = [];

	for (let i = opts.days - 1; i >= 0; i--) {
		const date = opts.endDate.clone().subtract(i, "days");
		const dateISO = date.format("YYYY-MM-DD");
		const path = normalizePath(dailyJournalPath(dateISO, opts.journalDir));
		const file = app.vault.getAbstractFileByPath(path);
		if (!(file instanceof TFile)) {
			continue;
		}
		const cache = app.metadataCache.getFileCache(file);
		const fm = cache?.frontmatter;

		const stress = parseNumber(fm?.stress);
		const moods = normalizeStringList(fm?.mood);
		const activities: Record<string, string[]> = {};
		for (const key of activityKeys) {
			const values = normalizeStringList(fm?.[key]);
			if (values.length > 0) {
				activities[key] = values;
			}
		}
		const allTags = extractFileTags(cache);
		const tags = filterInterestingTags(allTags, interestingTags);

		days.push({
			dateISO,
			date,
			path: file.path,
			stress,
			moods,
			activities,
			tags,
		});
	}

	return summarizeDays(days);
}

/** Daily 0-100 scores plotted in the time tracking view, in display order. */
export const INDICATORS = [
	{ key: "sleep_score", label: "Sleep" },
	{ key: "vitals_score", label: "Vitals" },
	{ key: "relax_score", label: "Relax" },
	{ key: "activity_score", label: "Activity" },
] as const;

export interface IndicatorDay {
	date: moment.Moment;
	/** Path of the daily note, or null when there is no note for the day. */
	path: string | null;
	/** One entry per INDICATORS item; null when not recorded. */
	values: (number | null)[];
}

/**
 * Read the indicator scores for [endDate - (days - 1), endDate]. Unlike
 * buildTrackingSummary, days without a note are kept so the time axis is even.
 */
export function buildIndicatorDays(
	app: App,
	opts: { endDate: moment.Moment; days: number; journalDir: string }
): IndicatorDay[] {
	const out: IndicatorDay[] = [];
	for (let i = opts.days - 1; i >= 0; i--) {
		const date = opts.endDate.clone().subtract(i, "days");
		const file = app.vault.getAbstractFileByPath(
			normalizePath(
				dailyJournalPath(date.format("YYYY-MM-DD"), opts.journalDir)
			)
		);
		const fm =
			file instanceof TFile
				? app.metadataCache.getFileCache(file)?.frontmatter
				: undefined;
		out.push({
			date,
			path: file instanceof TFile ? file.path : null,
			values: INDICATORS.map(({ key }) => parseNumber(fm?.[key])),
		});
	}
	return out;
}

/** Split a series into runs of consecutive recorded values, breaking at gaps. */
export function contiguousRuns(
	values: (number | null)[]
): { index: number; value: number }[][] {
	const runs: { index: number; value: number }[][] = [];
	let open = false;
	values.forEach((value, index) => {
		if (value === null) {
			open = false;
			return;
		}
		if (!open) {
			runs.push([]);
			open = true;
		}
		runs[runs.length - 1].push({ index, value });
	});
	return runs;
}
