/**
 * Pure planning for recording and stopping journal time events, ported from
 * the Go `journal record` / `journal stop` commands (cmd/record.go,
 * cmd/stop.go). The functions compute line edits; applying them to an
 * editor or file is left to the UI layer.
 */
import { findSection, findSectionEvents } from "./events";

/** Replace the whole line at `line` with `text`. */
export interface LineEdit {
	line: number;
	text: string;
}

export interface EditPlan {
	edits: LineEdit[];
	/** Insert `text` as a new line right after line `afterLine`. */
	insert?: { afterLine: number; text: string };
	/** Where to put the cursor once the plan is applied. */
	cursor?: { line: number; ch: number };
}

export interface PlanError {
	error: string;
}

export function isPlanError(p: EditPlan | PlanError): p is PlanError {
	return "error" in p;
}

/** Format a date as "HH:MM" (24h, local time). */
export function formatClock(d: Date): string {
	const hh = String(d.getHours()).padStart(2, "0");
	const mm = String(d.getMinutes()).padStart(2, "0");
	return `${hh}:${mm}`;
}

/**
 * Close an open event line: "09:00 foo" → "09:00 - 10:15 foo",
 * "09:00" → "09:00 - 10:15". Leading whitespace is preserved.
 */
export function closeEventLine(line: string, now: string): string {
	const m = /^(\s*)(\d{2}:\d{2})\s*(.*)$/.exec(line);
	if (!m) {
		return line;
	}
	const [, indent, start, rest] = m;
	const text = rest.trimEnd();
	return `${indent}${start} - ${now}${text ? " " + text : ""}`;
}

function minutesToClock(min: number): string {
	const hh = String(Math.floor(min / 60)).padStart(2, "0");
	const mm = String(min % 60).padStart(2, "0");
	return `${hh}:${mm}`;
}

function sectionMissing(section: string): PlanError {
	return { error: `Section "${section}" not found in today's journal page` };
}

/** Close the last open event of the section with the time `now` (HH:MM). */
export function planStop(
	content: string,
	section: string,
	now: string
): EditPlan | PlanError {
	if (!findSection(content, section)) {
		return sectionMissing(section);
	}
	const events = findSectionEvents(content, section);
	if (events.length === 0) {
		return { error: `No events found in section "${section}"` };
	}
	const last = events[events.length - 1];
	if (last.endMin !== null) {
		return {
			error: `Last event already ended at ${minutesToClock(last.endMin)}`,
		};
	}
	const lines = content.split("\n");
	return {
		edits: [{ line: last.line, text: closeEventLine(lines[last.line], now) }],
	};
}

/**
 * Close the last open event (if any) and append a new "HH:MM " event line
 * after the last non-blank line of the section, with the cursor after it.
 */
export function planRecord(
	content: string,
	section: string,
	now: string
): EditPlan | PlanError {
	const bounds = findSection(content, section);
	if (!bounds) {
		return sectionMissing(section);
	}
	const lines = content.split("\n");

	const edits: LineEdit[] = [];
	const events = findSectionEvents(content, section);
	const last = events[events.length - 1];
	if (last && last.endMin === null) {
		edits.push({ line: last.line, text: closeEventLine(lines[last.line], now) });
	}

	let afterLine = bounds.headingLine;
	for (let i = bounds.endLine - 1; i > bounds.headingLine; i--) {
		if (lines[i].trim() !== "") {
			afterLine = i;
			break;
		}
	}

	const text = `${now} `;
	return {
		edits,
		insert: { afterLine, text },
		cursor: { line: afterLine + 1, ch: text.length },
	};
}

/** Apply a plan to plain text content (used when no editor is open). */
export function applyPlanToContent(content: string, plan: EditPlan): string {
	const lines = content.split("\n");
	for (const edit of plan.edits) {
		lines[edit.line] = edit.text;
	}
	if (plan.insert) {
		lines.splice(plan.insert.afterLine + 1, 0, plan.insert.text);
	}
	return lines.join("\n");
}
