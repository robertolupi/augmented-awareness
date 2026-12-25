import { ItemView, TFile, WorkspaceLeaf, moment } from "obsidian";
import type AwwRetroPlugin from "../main";
import {
	BusyReport,
	TimeHistogram,
	buildBusyReport,
	formatDurationMin,
} from "../core/busy";
import { parseJournalOrRetroPath } from "../core/paths";
import {
	DayTracking,
	INDICATORS,
	IndicatorDay,
	TrackingSummary,
	buildIndicatorDays,
	buildTrackingSummary,
	contiguousRuns,
} from "../core/tracking";
import { parseCanonicalTags } from "../settings";

export const BUSY_VIEW_TYPE = "aww-busy-view";

const SVG_NS = "http://www.w3.org/2000/svg";
const SVG_WIDTH = 240;
const SVG_HEIGHT = 48;
const BAR_AREA_HEIGHT = 36;
const TICK_HOURS = [0, 6, 12, 18];
/** The indicator plot always covers a week, whatever window is selected. */
const INDICATOR_DAYS = 7;

const WINDOW_OPTIONS: { days: number; label: string }[] = [
	{ days: 1, label: "Last day" },
	{ days: 7, label: "Last 7 days" },
	{ days: 30, label: "Last 30 days" },
];

export class AwwBusyView extends ItemView {
	private plugin: AwwRetroPlugin;
	private days = 7;
	private hierarchical = true;
	private renderTimer: number | null = null;

	private bodyEl!: HTMLElement;
	private rangeEl!: HTMLElement;

	constructor(leaf: WorkspaceLeaf, plugin: AwwRetroPlugin) {
		super(leaf);
		this.plugin = plugin;
	}

	getViewType(): string {
		return BUSY_VIEW_TYPE;
	}

	getDisplayText(): string {
		return "Time tracking";
	}

	getIcon(): string {
		return "bar-chart-3";
	}

	async onOpen(): Promise<void> {
		const container = this.contentEl;
		container.empty();
		container.addClass("aww-busy-view-container");

		this.buildHeader(container);
		this.bodyEl = container.createDiv({ cls: "aww-busy-body" });

		this.registerEvent(
			this.app.workspace.on("file-open", () => {
				void this.render();
			})
		);
		this.registerEvent(
			this.app.vault.on("modify", (file) => {
				if (
					file instanceof TFile &&
					file.path.startsWith(
						this.plugin.settings.journalDir + "/"
					)
				) {
					this.scheduleRender();
				}
			})
		);
		this.registerEvent(
			this.app.metadataCache.on("changed", (file) => {
				if (
					file.path.startsWith(
						this.plugin.settings.journalDir + "/"
					) ||
					file.path.startsWith("2-areas/")
				) {
					this.scheduleRender();
				}
			})
		);

		await this.render();
	}

	async onClose(): Promise<void> {
		if (this.renderTimer !== null) {
			window.clearTimeout(this.renderTimer);
			this.renderTimer = null;
		}
	}

	private scheduleRender(): void {
		if (this.renderTimer !== null) {
			window.clearTimeout(this.renderTimer);
		}
		this.renderTimer = window.setTimeout(() => {
			this.renderTimer = null;
			void this.render();
		}, 500);
	}

	private buildHeader(container: HTMLElement): void {
		const header = container.createDiv({ cls: "aww-busy-header" });

		const controls = header.createDiv({ cls: "aww-busy-controls" });

		const windowSelect = controls.createEl("select", {
			cls: "dropdown aww-busy-window-select",
		});
		for (const opt of WINDOW_OPTIONS) {
			windowSelect.add(new Option(opt.label, String(opt.days)));
		}
		windowSelect.value = String(this.days);
		windowSelect.addEventListener("change", () => {
			this.days = Number(windowSelect.value);
			void this.render();
		});

		const hierarchyLabel = controls.createEl("label", {
			cls: "aww-busy-hierarchy-toggle",
		});
		const hierarchyToggle = hierarchyLabel.createEl("input", {
			attr: { type: "checkbox" },
		});
		hierarchyToggle.checked = this.hierarchical;
		hierarchyToggle.addEventListener("change", () => {
			this.hierarchical = hierarchyToggle.checked;
			void this.render();
		});
		hierarchyLabel.appendText(" Hierarchical tags");

		this.rangeEl = header.createDiv({ cls: "aww-busy-range" });
	}

	private resolveEndDate(): moment.Moment {
		const activeFile = this.app.workspace.getActiveFile();
		if (activeFile) {
			const parsed = parseJournalOrRetroPath(
				activeFile.path,
				this.plugin.settings.journalDir,
				this.plugin.settings.retroDir
			);
			if (parsed) {
				return parsed.date;
			}
		}
		return moment();
	}

	private async render(): Promise<void> {
		const endDate = this.resolveEndDate();
		const startDate = endDate.clone().subtract(this.days - 1, "days");
		this.rangeEl.setText(
			`${startDate.format("YYYY-MM-DD")} — ${endDate.format("YYYY-MM-DD")}`
		);

		const report = await buildBusyReport(this.app, {
			endDate,
			days: this.days,
			journalDir: this.plugin.settings.journalDir,
			journalSection: this.plugin.settings.journalSection,
		});
		if (this.hierarchical) {
			report.expandTags();
		}

		this.bodyEl.empty();
		this.renderIndicators(
			buildIndicatorDays(this.app, {
				endDate,
				days: INDICATOR_DAYS,
				journalDir: this.plugin.settings.journalDir,
			})
		);
		const busySection = this.bodyEl.createDiv({ cls: "aww-busy-section" });
		if (
			report.total.durationMin === 0 &&
			report.noTags.durationMin === 0
		) {
			busySection.createDiv({
				cls: "aww-busy-empty",
				text: "No time-tracked events in this range.",
			});
		} else {
			this.renderRow(
				busySection,
				"Total",
				report.total,
				100,
				"aww-busy-row-total"
			);
			this.renderRow(
				busySection,
				"No tags",
				report.noTags,
				report.total.durationMin === 0
					? 0
					: (report.noTags.durationMin / report.total.durationMin) *
							100,
				"aww-busy-row-notags"
			);
			for (const entry of report.sortedTags()) {
				this.renderRow(
					busySection,
					`#${entry.tag}`,
					entry.histogram,
					entry.percent
				);
			}
		}

		const canonicalTags = Object.keys(
			parseCanonicalTags(this.plugin.settings.canonicalTags)
		);
		const summary = buildTrackingSummary(this.app, {
			endDate,
			days: this.days,
			journalDir: this.plugin.settings.journalDir,
			canonicalTags,
		});
		this.renderTrackingSection(summary);
	}

	/** Small line plot of the daily 0-100 scores; hidden when none exist. */
	private renderIndicators(days: IndicatorDay[]): void {
		if (days.every((d) => d.values.every((v) => v === null))) {
			return;
		}
		const section = this.bodyEl.createDiv({ cls: "aww-indicators" });

		// Legend, with the most recent recorded value of each score
		const legend = section.createDiv({ cls: "aww-indicators-legend" });
		INDICATORS.forEach(({ label }, s) => {
			const latest = [...days].reverse().find((d) => d.values[s] !== null);
			const item = legend.createSpan({
				cls: "aww-indicators-legend-item",
				attr: {
					title: latest
						? `${label}, latest: ${latest.date.format("ddd D MMM")}`
						: `${label}: not recorded in these ${days.length} days`,
				},
			});
			item.createSpan({
				cls: `aww-indicators-swatch aww-indicator-${s + 1}`,
			});
			item.appendText(`${label} ${latest?.values[s] ?? "–"}`);
		});

		// Stretched to the pane width: non-scaling strokes keep lines and dots
		// undistorted, and the day columns below share the same x positions.
		const plot = section.createDiv({ cls: "aww-indicators-plot" });
		const svg = document.createElementNS(SVG_NS, "svg");
		svg.setAttribute("viewBox", `0 0 ${days.length} 100`);
		svg.setAttribute("preserveAspectRatio", "none");
		svg.setAttribute("aria-hidden", "true");
		plot.appendChild(svg);

		const addPath = (d: string, cls: string) => {
			const path = document.createElementNS(SVG_NS, "path");
			path.setAttribute("d", d);
			path.setAttribute("class", cls);
			svg.appendChild(path);
		};
		for (const y of [0, 50, 100]) {
			addPath(`M0 ${y}H${days.length}`, "aww-indicators-grid");
		}
		INDICATORS.forEach((_, s) => {
			const color = `aww-indicator-${s + 1}`;
			for (const run of contiguousRuns(days.map((d) => d.values[s]))) {
				const points = run.map(({ index, value }) => {
					const y = 100 - Math.max(0, Math.min(100, value));
					return `${index + 0.5} ${y}`;
				});
				addPath(`M${points.join("L")}`, `aww-indicators-line ${color}`);
				// Zero-length round-capped strokes draw as dots
				addPath(
					points.map((p) => `M${p}h0`).join(""),
					`aww-indicators-dot ${color}`
				);
			}
		});

		const columns = plot.createDiv({ cls: "aww-indicators-columns" });
		for (const day of days) {
			const scores = INDICATORS.map(
				({ label }, s) => `${label}: ${day.values[s] ?? "–"}`
			);
			const column = columns.createDiv({
				cls: "aww-indicators-column",
				text: day.date.format("dd"),
				attr: {
					title: [day.date.format("ddd D MMM"), ...scores].join("\n"),
				},
			});
			const path = day.path;
			if (path !== null) {
				column.addClass("aww-tracking-clickable");
				column.addEventListener("click", () => {
					void this.app.workspace.openLinkText(path, "", false);
				});
			}
		}
	}

	private renderRow(
		parent: HTMLElement,
		label: string,
		histogram: TimeHistogram,
		percent: number,
		extraCls?: string
	): void {
		const row = parent.createDiv({
			cls: extraCls ? `aww-busy-row ${extraCls}` : "aww-busy-row",
		});
		const rowHeader = row.createDiv({ cls: "aww-busy-row-header" });
		rowHeader.createSpan({ cls: "aww-busy-tag", text: label });
		rowHeader.createSpan({
			cls: "aww-busy-duration",
			text: `${formatDurationMin(histogram.durationMin)} · ${percent.toFixed(1)}%`,
		});
		row.appendChild(this.buildHistogramSvg(histogram));
	}

	private buildHistogramSvg(histogram: TimeHistogram): SVGSVGElement {
		const svg = document.createElementNS(SVG_NS, "svg");
		svg.setAttribute("viewBox", `0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`);
		svg.setAttribute("preserveAspectRatio", "none");
		svg.addClass("aww-busy-histogram");

		const buckets = histogram.buckets;
		const max = histogram.maxBucket();
		const barWidth = SVG_WIDTH / buckets.length;

		for (let i = 0; i < buckets.length; i++) {
			if (buckets[i] === 0) {
				continue;
			}
			const barHeight = Math.max(
				1,
				(buckets[i] / max) * BAR_AREA_HEIGHT
			);
			const rect = document.createElementNS(SVG_NS, "rect");
			rect.setAttribute("x", String(i * barWidth));
			rect.setAttribute("y", String(BAR_AREA_HEIGHT - barHeight));
			rect.setAttribute("width", String(Math.max(barWidth - 0.5, 0.5)));
			rect.setAttribute("height", String(barHeight));
			rect.addClass("aww-busy-bar");
			svg.appendChild(rect);
		}

		const axis = document.createElementNS(SVG_NS, "line");
		axis.setAttribute("x1", "0");
		axis.setAttribute("y1", String(BAR_AREA_HEIGHT + 0.5));
		axis.setAttribute("x2", String(SVG_WIDTH));
		axis.setAttribute("y2", String(BAR_AREA_HEIGHT + 0.5));
		axis.addClass("aww-busy-axis");
		svg.appendChild(axis);

		for (const hour of TICK_HOURS) {
			const label = document.createElementNS(SVG_NS, "text");
			label.setAttribute("x", String((hour / 24) * SVG_WIDTH));
			label.setAttribute("y", String(SVG_HEIGHT - 2));
			label.addClass("aww-busy-tick");
			label.textContent = String(hour).padStart(2, "0");
			svg.appendChild(label);
		}

		return svg;
	}

	private renderTrackingSection(summary: TrackingSummary): void {
		const section = this.bodyEl.createDiv({ cls: "aww-tracking-section" });
		section.createDiv({
			cls: "aww-tracking-heading",
			text: "Journal summary",
		});

		if (summary.days.length === 0) {
			section.createDiv({
				cls: "aww-busy-empty",
				text: "No journal entries in this range.",
			});
			return;
		}

		// Stress strip + average
		const stressRow = section.createDiv({ cls: "aww-tracking-stress-row" });
		stressRow.createSpan({
			cls: "aww-tracking-label",
			text: "Stress",
		});
		const stressStrip = stressRow.createDiv({
			cls: "aww-tracking-stress-strip",
		});
		for (const day of summary.days) {
			const badge = this.createStressBadge(day.stress);
			badge.setAttribute("title", `${day.dateISO}: ${day.stress ?? "∅"}`);
			badge.addClass("aww-tracking-clickable");
			badge.addEventListener("click", () => {
				void this.app.workspace.openLinkText(day.path, "", false);
			});
			stressStrip.appendChild(badge);
		}
		if (summary.avgStress !== null) {
			stressStrip.createSpan({
				cls: "aww-tracking-stress-eq",
				text: "=",
			});
			const rounded = Math.round(summary.avgStress);
			const avgBadge = this.createStressBadge(
				rounded,
				Number.isInteger(summary.avgStress)
					? String(summary.avgStress)
					: summary.avgStress.toFixed(1)
			);
			avgBadge.setAttribute("title", "Average stress");
			stressStrip.appendChild(avgBadge);
			stressStrip.createSpan({
				cls: "aww-tracking-stress-avg-label",
				text: "avg",
			});
		}

		// Aggregated activities
		if (summary.activities.length > 0) {
			const actRow = section.createDiv({ cls: "aww-tracking-chips-row" });
			actRow.createSpan({
				cls: "aww-tracking-label",
				text: "Activities",
			});
			const chips = actRow.createDiv({ cls: "aww-tracking-chips" });
			for (const entry of summary.activities) {
				chips.createSpan({
					cls: "aww-tracking-chip aww-tracking-chip-activity",
					text:
						summary.days.length > 1
							? `${entry.activity} (${entry.days}d)`
							: entry.activity,
				});
			}
		}

		// Aggregated tags
		if (summary.tags.length > 0) {
			const tagRow = section.createDiv({ cls: "aww-tracking-chips-row" });
			tagRow.createSpan({
				cls: "aww-tracking-label",
				text: "Tags",
			});
			const chips = tagRow.createDiv({ cls: "aww-tracking-chips" });
			for (const entry of summary.tags) {
				chips.createSpan({
					cls: "aww-tracking-chip aww-tracking-chip-tag",
					text:
						summary.days.length > 1 && entry.count > 1
							? `${entry.tag} ×${entry.count}`
							: entry.tag,
				});
			}
		}

		// Daily breakdown table
		const table = section.createEl("table", { cls: "aww-tracking-table" });
		const thead = table.createEl("thead");
		const headRow = thead.createEl("tr");
		headRow.createEl("th", { text: "Day" });
		headRow.createEl("th", {
			text: "Stress",
			cls: "aww-tracking-stress-cell",
		});
		headRow.createEl("th", { text: "Details" });

		const tbody = table.createEl("tbody");
		for (const day of summary.days) {
			this.renderTrackingDayRow(tbody, day);
		}
	}

	private renderTrackingDayRow(
		tbody: HTMLElement,
		day: DayTracking
	): void {
		const tr = tbody.createEl("tr");

		const dayTd = tr.createEl("td", { cls: "aww-tracking-day-cell" });
		const link = dayTd.createEl("a", {
			cls: "aww-tracking-day-link",
			text: day.date.format("ddd D"),
			attr: { title: day.dateISO },
		});
		link.addEventListener("click", (evt) => {
			evt.preventDefault();
			void this.app.workspace.openLinkText(day.path, "", false);
		});

		const stressTd = tr.createEl("td", { cls: "aww-tracking-stress-cell" });
		stressTd.appendChild(this.createStressBadge(day.stress));

		const detailsTd = tr.createEl("td", { cls: "aww-tracking-details-cell" });
		const activityValues = Object.values(day.activities).flat();
		if (activityValues.length > 0) {
			detailsTd.createDiv({
				cls: "aww-tracking-detail-activities",
				text: activityValues.join(", "),
			});
		}
		if (day.moods.length > 0) {
			detailsTd.createDiv({
				cls: "aww-tracking-detail-moods",
				text: day.moods.join(", "),
			});
		}
		if (day.tags.length > 0) {
			const tagWrap = detailsTd.createDiv({
				cls: "aww-tracking-detail-tags",
			});
			for (const tag of day.tags) {
				tagWrap.createSpan({
					cls: "aww-tracking-inline-tag",
					text: tag,
				});
			}
		}
		if (
			activityValues.length === 0 &&
			day.moods.length === 0 &&
			day.tags.length === 0
		) {
			detailsTd.createSpan({
				cls: "aww-tracking-empty-cell",
				text: "—",
			});
		}
	}

	private createStressBadge(
		level: number | null,
		label?: string
	): HTMLSpanElement {
		const span = document.createElement("span");
		if (level === null) {
			span.addClass("aww-stress-badge", "aww-stress-empty");
			span.setText("∅");
			return span;
		}
		const clamped = Math.max(1, Math.min(10, Math.round(level)));
		span.addClass("aww-stress-badge", `aww-stress-${clamped}`);
		span.setText(label ?? String(level));
		return span;
	}
}
