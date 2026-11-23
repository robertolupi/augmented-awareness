/**
 * Bulk-cancel open tasks: "- [ ] foo" → "- [-] foo ❌ YYYY-MM-DD", matching
 * what the Tasks plugin writes when a task is cancelled with
 * "set cancelled date" enabled. Pure text logic, no Obsidian imports.
 */

/** List marker ("-", "*", "+" or "1." / "1)"), then an open checkbox. */
const OPEN_TASK_RE = /^(\s*(?:[-*+]|\d+[.)])\s+)\[ \](\s|$)/;
const FENCE_RE = /^\s*(```|~~~)/;
/** Trailing Obsidian block id ("^abc-1"), kept at the very end of the line. */
const BLOCK_ID_RE = /(\s+\^[A-Za-z0-9-]+)\s*$/;

export interface CancelResult {
	content: string;
	/** Number of tasks cancelled. */
	count: number;
}

/** Cancel one task line, or return null if it is not an open task. */
export function cancelTaskLine(line: string, dateISO: string): string | null {
	const m = OPEN_TASK_RE.exec(line);
	if (!m) {
		return null;
	}
	const cancelled = line.replace(OPEN_TASK_RE, `$1[-]$2`);
	const stamp = `❌ ${dateISO}`;
	const blockId = BLOCK_ID_RE.exec(cancelled);
	if (blockId) {
		const body = cancelled.slice(0, blockId.index).trimEnd();
		return `${body} ${stamp}${blockId[1]}`;
	}
	return `${cancelled.trimEnd()} ${stamp}`;
}

/**
 * Cancel every open task in a markdown document, skipping the frontmatter
 * and fenced code blocks (e.g. Tasks query blocks).
 */
export function cancelOpenTasks(content: string, dateISO: string): CancelResult {
	const lines = content.split("\n");
	let count = 0;
	let i = 0;

	if (lines[0]?.trim() === "---") {
		for (let j = 1; j < lines.length; j++) {
			if (lines[j].trim() === "---") {
				i = j + 1;
				break;
			}
		}
	}

	let fence: string | null = null;
	for (; i < lines.length; i++) {
		const line = lines[i];
		const f = FENCE_RE.exec(line);
		if (f) {
			if (fence === null) {
				fence = f[1];
			} else if (f[1] === fence) {
				fence = null;
			}
			continue;
		}
		if (fence !== null) {
			continue;
		}
		const cancelled = cancelTaskLine(line, dateISO);
		if (cancelled !== null) {
			lines[i] = cancelled;
			count++;
		}
	}
	return { content: count > 0 ? lines.join("\n") : content, count };
}
